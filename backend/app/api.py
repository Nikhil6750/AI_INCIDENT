import hmac
import os
from contextlib import asynccontextmanager
from hashlib import sha256
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import PlainTextResponse
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .dependency_analysis import build, serialize
from .llm import ask, leading, markdown
from .models import (
    Answer, BackendHealth, Candidate, Evidence, Graph, Health, Incident, Job,
    ProviderStatus, ProviderTestResult, Question, ReviewRequest, Scenario,
    ScenarioRequest, Snapshot, Step, TestbedStatus,
)
from .pipeline import BusyError, Pipeline


def create_app(directory: Path, base_port: int, credential: str) -> FastAPI:
    state_key = sha256(os.path.normcase(str(directory.resolve())).encode()).hexdigest()
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        app.state.pipeline = Pipeline(directory, base_port)
        try:
            yield
        finally:
            app.state.pipeline.close()

    app = FastAPI(title="AI Incident Commander", lifespan=lifespan)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost"])

    def pipeline(request: Request) -> Pipeline:
        return request.app.state.pipeline

    def authorize(x_incident_session: Annotated[str | None, Header()] = None):
        if not x_incident_session or not hmac.compare_digest(
            x_incident_session.encode(), credential.encode()
        ):
            raise HTTPException(403, "Invalid local session credential.")

    Local = Depends(authorize)
    Engine = Depends(pipeline)

    def incident_or_404(engine: Pipeline, incident_id: str) -> Incident:
        incident = engine.storage.incident(incident_id)
        if not incident:
            raise HTTPException(404, "Incident not found.")
        return incident

    def snapshot_or_404(engine: Pipeline, incident_id: str | None) -> Snapshot:
        window = incident_or_404(engine, incident_id).window if incident_id else None
        snapshot = engine.storage.snapshot(window) if window else engine.live_snapshot()
        if not snapshot:
            raise HTTPException(404, "No telemetry window is available.")
        return snapshot

    def submit(engine: Pipeline, action, *args):
        try:
            return engine.submit(action, *args)
        except BusyError as error:
            raise HTTPException(409, str(error)) from error

    @app.get("/health")
    def health(engine: Pipeline = Engine) -> BackendHealth:
        status = engine.provider_status
        if status.provider == "offline":
            label = "offline"
        elif status.state == "connected":
            label = f"{status.provider} enabled"
        elif status.state == "configured":
            label = f"{status.provider} configured"
        elif status.state == "not_configured":
            label = f"{status.provider} not configured"
        else:
            label = f"{status.provider} unavailable"
        return BackendHealth(reasoning=label, state_key=state_key, provider_status=status)

    @app.get("/provider")
    def provider_info(engine: Pipeline = Engine) -> ProviderStatus:
        return engine.provider_status

    @app.post("/provider/test", dependencies=[Local])
    def provider_test(engine: Pipeline = Engine) -> ProviderTestResult:
        return engine.test_provider()

    @app.get("/testbed")
    def status(engine: Pipeline = Engine) -> TestbedStatus:
        return engine.status()

    @app.get("/services")
    def services(engine: Pipeline = Engine) -> list[Health]:
        return engine.status().states

    @app.post("/testbed/start", status_code=202, dependencies=[Local])
    def start(engine: Pipeline = Engine) -> Job:
        return submit(engine, engine.start)

    @app.post("/testbed/stop", status_code=202, dependencies=[Local])
    def stop(engine: Pipeline = Engine) -> Job:
        return submit(engine, engine.stop)

    @app.post("/testbed/scenarios", status_code=202, dependencies=[Local])
    def scenario(body: ScenarioRequest, engine: Pipeline = Engine) -> Job:
        return submit(engine, engine.run_scenario, body.scenario)

    @app.post("/testbed/restore", status_code=202, dependencies=[Local])
    def restore(engine: Pipeline = Engine) -> Job:
        return submit(engine, engine.run_scenario, Scenario.NORMAL)

    @app.get("/jobs/latest")
    def latest(engine: Pipeline = Engine) -> Job | None:
        return engine.job()

    @app.get("/jobs/{job_id}")
    def progress(job_id: str, engine: Pipeline = Engine) -> Job:
        job = engine.job(job_id)
        if not job:
            raise HTTPException(404, "Job not found.")
        return job

    @app.get("/telemetry")
    def telemetry(incident_id: str | None = None, engine: Pipeline = Engine) -> Snapshot:
        return snapshot_or_404(engine, incident_id)

    @app.get("/telemetry/changes")
    def changes(engine: Pipeline = Engine) -> list[Evidence]:
        return engine.storage.recent_changes()

    @app.get("/graph")
    def graph(incident_id: str | None = None, engine: Pipeline = Engine) -> Graph:
        if not incident_id and not engine.testbed.running:
            return Graph(nodes=engine.status().states, edges=[])
        if incident_id:
            incident = incident_or_404(engine, incident_id)
            result = serialize(build(snapshot_or_404(engine, incident_id)))
            hypothesis = leading(incident)
            result.suspected_service = hypothesis.service if hypothesis else None
            result.affected_services = sorted(set(incident.services) | set(hypothesis.affected_services if hypothesis else []))
            return result
        snapshot = engine.live_snapshot()
        return serialize(build(snapshot)) if snapshot else Graph(nodes=engine.status().states, edges=[])

    @app.get("/evidence/{evidence_id}")
    def evidence(evidence_id: str, engine: Pipeline = Engine) -> Evidence:
        row = engine.storage.evidence(evidence_id)
        if not row:
            raise HTTPException(404, "Evidence not found.")
        return row

    @app.get("/incidents")
    def incidents(engine: Pipeline = Engine) -> list[Incident]:
        return engine.storage.incidents()

    @app.get("/incidents/{incident_id}")
    def detail(incident_id: str, engine: Pipeline = Engine) -> Incident:
        return incident_or_404(engine, incident_id)

    @app.post("/incidents/{incident_id}/investigate", status_code=202, dependencies=[Local])
    def investigate(incident_id: str, engine: Pipeline = Engine) -> Job:
        incident_or_404(engine, incident_id)
        return submit(engine, engine.investigate, incident_id)

    @app.get("/incidents/{incident_id}/progress")
    def incident_progress(incident_id: str, engine: Pipeline = Engine) -> list[Step]:
        return incident_or_404(engine, incident_id).stages

    @app.patch("/incidents/{incident_id}", dependencies=[Local])
    def review(incident_id: str, body: ReviewRequest, engine: Pipeline = Engine) -> Incident:
        with engine.lock:
            current = engine.jobs.get(engine.active_job)
            if current and current.state == "running":
                raise HTTPException(409, "Wait for the current operation to finish.")
            incident = incident_or_404(engine, incident_id)
            allowed = {"findings ready": {"reviewed", "closed"}, "reviewed": {"closed"},
                       "investigation failed": {"closed"}, "detected": {"closed"}}
            if body.status not in allowed.get(incident.status, set()):
                raise HTTPException(409, "This incident status transition is unavailable.")
            incident.status = body.status
            engine.storage.save_incident(incident)
        return incident

    @app.get("/incidents/{incident_id}/candidates")
    def candidates(incident_id: str, engine: Pipeline = Engine) -> list[Candidate]:
        return incident_or_404(engine, incident_id).candidates

    @app.post("/incidents/{incident_id}/ask", dependencies=[Local])
    def question(incident_id: str, body: Question, engine: Pipeline = Engine) -> Answer:
        return ask(incident_or_404(engine, incident_id), body.question, engine.provider,
                   live=engine.live_snapshot(), status=engine.provider_status)

    @app.get("/incidents/{incident_id}/report", response_class=PlainTextResponse)
    def export(incident_id: str, engine: Pipeline = Engine):
        incident = incident_or_404(engine, incident_id)
        if not incident.report:
            raise HTTPException(409, "Investigation report is not ready.")
        return PlainTextResponse(markdown(incident), media_type="text/markdown",
                                 headers={"Content-Disposition": f'attachment; filename="incident-{incident.id}.md"'})

    return app
