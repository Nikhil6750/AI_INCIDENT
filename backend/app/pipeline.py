import logging
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock
from time import perf_counter

from testbed.fault_injection import SERVICES
from testbed.supervisor import Supervisor, TestbedError

from .anomaly_detection import Detector
from .dependency_analysis import build
from .evidence_verification import verify_candidates
from .incident_detection import identify
from .investigation import Context, InvestigationManager
from .llm import (
    GeminiProvider, OpenAIProvider, ProviderError, configured_provider_state,
    explain, redact_secrets,
)
from .models import (
    Health, Incident, Job, ProviderTestResult, Scenario, Snapshot, Stage,
    TestbedStatus, ToolStep, now,
)
from .preprocessing import prepare
from .rca import rank
from .storage import Storage

LOGGER = logging.getLogger(__name__)


class BusyError(RuntimeError):
    pass


class Pipeline:
    def __init__(self, directory: Path, base_port: int):
        self.storage = Storage(directory)
        self.testbed = Supervisor(self.storage, base_port)
        self.detector = Detector()
        self.provider, self.provider_status = configured_provider_state()
        self.manager = InvestigationManager()
        self.executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="investigation")
        self.lock = Lock()
        self.jobs: dict[str, Job] = {}
        self.active_job = None
        self.episode: set[str] = set()

    def close(self):
        self.executor.shutdown(wait=True)
        self.testbed.stop()
        self.testbed.client.close()

    def status(self) -> TestbedStatus:
        running = self.testbed.running
        snapshot = self.live_snapshot()
        return TestbedStatus(
            running=running, scenario=self.testbed.scenario, ports=self.testbed.ports,
            starting=self.testbed.starting,
            baseline_windows=self.detector.windows,
            states=snapshot.health if snapshot else [Health(service=s, state="unknown") for s in SERVICES],
            issue="A service exited unexpectedly. Start or stop the testbed to reset it."
            if self.testbed.children and len(self.testbed.children) == len(SERVICES)
            and not running and not self.testbed.starting else None,
        )

    def live_snapshot(self) -> Snapshot | None:
        if not self.testbed.running:
            return None
        snapshot = self.storage.snapshot()
        started_at = self.testbed.started_at
        return snapshot if snapshot and started_at and snapshot.window.start >= started_at else None

    def job(self, job_id: str | None = None) -> Job | None:
        with self.lock:
            active = self.jobs.get(job_id or self.active_job)
            return active.model_copy(deep=True) if active else None

    def submit(self, action: Callable, *args) -> Job:
        with self.lock:
            current = self.jobs.get(self.active_job)
            if current and current.state == "running":
                raise BusyError("A testbed or investigation operation is already running.")
            job = Job()
            self.active_job = job.id
            self.jobs[job.id] = job
            while len(self.jobs) > 50:
                del self.jobs[next(iter(self.jobs))]
            self.executor.submit(self._run, action, job, args)
            return job.model_copy(deep=True)

    def _run(self, action: Callable, job: Job, args: tuple):
        try:
            action(job, *args)
        except Exception as error:
            LOGGER.exception("Operation failed")
            with self.lock:
                job.state = "failed"
                job.detail = str(error) if isinstance(error, TestbedError) else "Operation failed. See the backend log."
                for step in job.stages:
                    if step.state == "running":
                        step.state, step.detail, step.timestamp = "failed", job.detail, now()
        else:
            with self.lock:
                job.state = "completed"

    def stage(self, job: Job, stage: Stage, state: str, detail: str = ""):
        with self.lock:
            step = next(item for item in job.stages if item.stage == stage)
            step.state, step.detail, step.timestamp = state, detail, now()

    def mark_unavailable(self, job: Job, stages: list[Stage], message: str):
        for stage in stages:
            self.stage(job, stage, "unavailable", message)

    def start(self, job: Job):
        self.stage(job, Stage.COLLECTION, "running", "Starting five local services and collecting baseline batches.")
        self.testbed.start()
        if not self.detector.windows:
            self.stage(job, Stage.COLLECTION, "running", "All five workers are ready. Collecting the normal baseline.")
            self.testbed.exercise(3, Scenario.NORMAL)
            batches = []
            for _ in range(12):
                window, _ = self.testbed.exercise(4)
                snapshot = prepare(self.storage.raw(window), window, SERVICES)
                if (len(snapshot.metrics) == len(SERVICES)
                    and all(row.count == 4 and row.failures == 0 for row in snapshot.metrics)
                    and all(row.probe and row.probe.outcome == "ok" for row in snapshot.health)):
                    batches.append(snapshot)
                    self.stage(job, Stage.COLLECTION, "running", f"Collected {len(batches)} of 8 clean baseline batches.")
                if len(batches) == 8:
                    break
            if len(batches) < 8:
                self.testbed.stop()
                raise TestbedError(f"Only {len(batches)} of 8 clean baseline batches collected. Check the worker logs and retry.")
            self.stage(job, Stage.COLLECTION, "running", "Training the anomaly models from eight normal batches.")
            self.detector.train(batches)
        self.run_scenario(job, self.testbed.scenario or Scenario.NORMAL)

    def stop(self, job: Job):
        self.testbed.stop()
        self.episode.clear()
        self.mark_unavailable(job, list(Stage), "Testbed stopped.")
        job.detail = "All project service processes stopped."

    def collect_window(self, job: Job, scenario: Scenario | None, count=6) -> Snapshot:
        self.stage(job, Stage.COLLECTION, "running", "Sending real checkout requests and probing availability.")
        window, _ = self.testbed.exercise(count, scenario)
        with self.lock:
            job.window = window
        raw = self.storage.raw(window)
        self.stage(job, Stage.COLLECTION, "completed", f"{len(raw)} raw telemetry records.")
        self.stage(job, Stage.PREPROCESSING, "running")
        snapshot = prepare(raw, window, SERVICES)
        self.stage(job, Stage.PREPROCESSING, "completed" if snapshot.records else "unavailable",
                   f"{len(snapshot.metrics)} service aggregates. {len(snapshot.issues)} data quality notices.")
        return snapshot

    def detect_window(self, snapshot: Snapshot, job: Job) -> list[Incident]:
        self.stage(job, Stage.ANOMALY, "running")
        anomalies = self.detector.detect(snapshot)
        slow = {item.service for item in anomalies if item.type == "p95 latency"}
        for health in snapshot.health:
            if health.state == "healthy" and health.service in slow:
                health.state = "degraded"
        self.storage.save_snapshot(snapshot)
        self.stage(job, Stage.ANOMALY, "completed" if snapshot.records else "unavailable",
                   f"{len(anomalies)} anomalies. {len(self.detector.models)} trained service models.")
        self.stage(job, Stage.INCIDENT, "running")
        graph = build(snapshot)
        prior = [item for item in self.storage.incidents() if item.id in self.episode]
        incidents = identify(anomalies, snapshot, graph, prior, job.stages)
        self.stage(job, Stage.INCIDENT, "completed", f"{len(incidents)} correlated incidents.")
        for incident in incidents:
            if incident.id not in self.episode:
                incident.stages = [step.model_copy(deep=True) for step in job.stages]
                self.episode.add(incident.id)
            self.storage.save_incident(incident)
        with self.lock:
            job.incident_ids = [item.id for item in incidents]
        if not incidents:
            self.episode.clear()
        return incidents

    def run_scenario(self, job: Job, scenario: Scenario, *, auto: bool = True):
        if not self.detector.windows:
            raise TestbedError("Start the testbed and finish baseline training first.")
        if scenario == Scenario.NORMAL:
            self.episode.clear()
        snapshot = self.collect_window(job, scenario)
        incidents = self.detect_window(snapshot, job)
        if incidents and auto:
            for incident in incidents:
                if incident.status in {"detected", "investigation failed"}:
                    self.investigate(job, incident.id)
                else:
                    for step in incident.stages[4:]:
                        self.stage(job, step.stage, step.state, f"Existing correlated incident. {step.detail}")
        else:
            self.mark_unavailable(job, list(Stage)[4:], "No investigation requested." if incidents else "No incident detected.")
        job.detail = f"{len(incidents)} correlated incident(s)." if incidents else "No incident detected in this window."

    def investigate(self, job: Job, incident_id: str):
        incident = self.storage.incident(incident_id)
        if not incident:
            raise TestbedError("Incident not found.")
        if incident.status in {"reviewed", "closed"}:
            raise TestbedError("Reviewed or closed incidents retain their saved findings.")
        snapshot = self.storage.snapshot(incident.window)
        if not snapshot:
            raise TestbedError("The original incident telemetry window is unavailable.")
        with self.lock:
            job.window = incident.window
            if incident_id not in job.incident_ids:
                job.incident_ids.append(incident_id)
            job.stages[:4] = [step.model_copy(deep=True) for step in incident.stages[:4]]
        started = perf_counter()

        def update(stage: Stage, state: str, detail: str = ""):
            self.stage(job, stage, state, detail)
            incident.stages = [step.model_copy(deep=True) for step in job.stages]
            self.storage.save_incident(incident)

        incident.status = "investigating"
        try:
            update(Stage.INVESTIGATION, "running")
            graph = build(snapshot)
            findings = self.manager.investigate(Context(incident, snapshot, graph))
            incident.findings, incident.missing = findings.history, findings.missing
            update(Stage.INVESTIGATION, "completed", f"{len(incident.findings)} bounded tool attempts.")
            update(Stage.RCA, "running")
            incident.candidates = rank(incident, findings)
            incident.findings.append(ToolStep(tool="Hypothesis generation", state="completed",
                                              detail=f"{len(incident.candidates)} ranked hypotheses."))
            update(Stage.RCA, "completed", f"{len(incident.candidates)} ranked hypotheses.")
            update(Stage.VERIFICATION, "running")
            verify_candidates(incident.candidates, snapshot, graph)
            checks = [item for candidate in incident.candidates for item in candidate.verification]
            checked = sum(item.status == "verified" for item in checks)
            incident.findings.append(ToolStep(tool="Hypothesis verification", state="completed" if checks else "unavailable",
                                              detail=f"{checked} of {len(checks)} observations verified."))
            update(Stage.VERIFICATION, "completed" if checks else "unavailable",
                   f"{checked} of {len(checks)} observations verified.")
            update(Stage.REPORT, "running")
            incident.report = explain(incident, self.provider, status=self.provider_status)
            incident.status = "findings ready"
            incident.investigated_at = now()
            incident.investigation_ms = (perf_counter() - started) * 1000
            report_detail = (
                f"Reasoning mode offline (fallback from {incident.report.fallback_from})."
                if incident.report.fallback_from else f"Reasoning mode {incident.report.mode}."
            )
            update(Stage.REPORT, "completed", report_detail)
        except Exception:
            incident.status = "investigation failed"
            incident.missing.append("Investigation interrupted. See the backend log.")
            running = next((step.stage for step in job.stages if step.state == "running"), None)
            if running:
                update(running, "failed", "Investigation interrupted.")
            else:
                self.storage.save_incident(incident)
            raise

    def test_provider(self) -> ProviderTestResult:
        with self.lock:
            status = self.provider_status.model_copy(deep=True)
            provider = self.provider
        if status.provider == "offline" or provider is None:
            return ProviderTestResult(ok=False, provider_status=status)
        key = getattr(provider, "key", "")
        try:
            if isinstance(provider, GeminiProvider):
                models, latency_ms, usage = provider.test_connection()
                flash_first = sorted(models, key=lambda name: ("flash" not in name.lower(), name))
                with self.lock:
                    self.provider_status.state = "connected"
                    self.provider_status.model = provider.model
                    self.provider_status.detail = f"Gemini connected ({provider.model})."
                    self.provider_status.last_checked_at = now()
                    self.provider_status.last_latency_ms = latency_ms
                    self.provider_status.last_usage = usage
                    self.provider_status.available_models = flash_first[:25]
                    updated = self.provider_status.model_copy(deep=True)
                return ProviderTestResult(
                    ok=True, provider_status=updated, available_models=flash_first[:25],
                    latency_ms=latency_ms, usage=usage,
                )
            if isinstance(provider, OpenAIProvider):
                started = perf_counter()
                picked = provider.select("Verify connectivity", {"ok": "Confirm OpenAI structured output connectivity."})
                latency_ms = round((perf_counter() - started) * 1000, 1)
                if picked != ["ok"]:
                    raise ProviderError("invalid_output", "OpenAI connectivity check returned unexpected output.")
                with self.lock:
                    self.provider_status.state = "connected"
                    self.provider_status.detail = f"OpenAI connected ({provider.model})."
                    self.provider_status.last_checked_at = now()
                    self.provider_status.last_latency_ms = latency_ms
                    updated = self.provider_status.model_copy(deep=True)
                return ProviderTestResult(ok=True, provider_status=updated, latency_ms=latency_ms)
        except ProviderError as exc:
            detail = redact_secrets(exc.detail, key)
        except Exception as exc:
            detail = redact_secrets(f"Provider test failed ({type(exc).__name__}).", key)
        with self.lock:
            self.provider_status.state = "unavailable"
            self.provider_status.detail = detail
            self.provider_status.last_checked_at = now()
            self.provider_status.last_latency_ms = None
            updated = self.provider_status.model_copy(deep=True)
        return ProviderTestResult(ok=False, provider_status=updated)
