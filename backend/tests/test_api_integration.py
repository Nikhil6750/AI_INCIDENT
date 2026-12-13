import socket
from contextlib import ExitStack
from time import monotonic, sleep

import pytest
from fastapi.testclient import TestClient

from backend.app.api import create_app
from backend.app.models import Scenario
from testbed.supervisor import TestbedError as LocalTestbedError


def free_block():
    for base in range(19600, 22000, 5):
        with ExitStack() as stack:
            try:
                for port in range(base, base + 5):
                    sock = stack.enter_context(socket.socket())
                    sock.bind(("127.0.0.1", port))
                return base
            except OSError:
                continue
    raise RuntimeError("No free testbed port block.")


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("AIC_REASONING", "offline")
    token = "in-process-test-session"
    with TestClient(create_app(tmp_path, free_block(), token), base_url="http://127.0.0.1") as client:
        yield client, {"X-Incident-Session": token}


def await_job(client, response, timeout=60):
    assert response.status_code == 202, response.text
    job_id = response.json()["id"]
    deadline = monotonic() + timeout
    while monotonic() < deadline:
        job = client.get(f"/jobs/{job_id}").json()
        if job["state"] != "running":
            assert job["state"] == "completed", job
            return job
        sleep(0.08)
    pytest.fail(f"Job {job_id} timed out")


def test_validation_and_local_restrictions(client):
    api, headers = client
    assert api.get("/health").json()["reasoning"] == "offline"
    assert api.get("/health", headers={"Host": "external.example"}).status_code == 400
    assert api.post("/testbed/start").status_code == 403
    assert api.post("/testbed/start", headers={"X-Incident-Session": "invalid"}).status_code == 403
    assert api.post("/testbed/scenarios", headers=headers, json={"scenario": "../../custom"}).status_code == 422
    assert api.post("/testbed/scenarios", headers=headers,
                    json={"scenario": "normal", "command": "extra"}).status_code == 422
    assert api.get("/evidence/missing").status_code == 404
    assert api.get("/telemetry").status_code == 404
    assert not api.app.state.pipeline.testbed.children


def test_conflicting_port_is_preserved(client):
    api, _ = client
    supervisor = api.app.state.pipeline.testbed
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", min(supervisor.ports.values())))
        sock.listen()
        with pytest.raises(LocalTestbedError, match="in use"):
            supervisor.start()
        assert sock.getsockname()[1] == min(supervisor.ports.values())
        assert len(supervisor.children) == 0


def test_live_workflow_and_recovery(client):
    api, headers = client
    started = api.post("/testbed/start", headers=headers)
    assert api.post("/testbed/stop", headers=headers).status_code == 409
    assert await_job(api, started)["incident_ids"] == []
    testbed = api.get("/testbed").json()
    assert testbed["running"] and testbed["baseline_windows"] == 8
    assert len(api.app.state.pipeline.testbed.children) == 5
    assert all(row["state"] == "healthy" for row in api.get("/services").json())
    changes = api.get("/telemetry/changes").json()
    assert len(changes) == 5 and all(record["code"] == "deployment.started" for record in changes)
    assert api.app.state.pipeline.detector.models.keys() == testbed["ports"].keys()

    expected = {
        Scenario.NORMAL: None, Scenario.PAYMENT_LATENCY: "payment", Scenario.DATABASE: "database",
        Scenario.INVENTORY: "inventory", Scenario.CASCADE: "payment", Scenario.REGRESSION: "order",
    }
    for scenario, cause in expected.items():
        result = await_job(api, api.post("/testbed/scenarios", headers=headers, json={"scenario": scenario.value}))
        telemetry = api.get("/telemetry").json()
        assert "ground_truth" not in telemetry
        assert all("scenario" not in record and "expected_cause" not in record for record in telemetry["records"])
        if not cause:
            assert result["incident_ids"] == []
            continue
        assert len(result["incident_ids"]) == 1
        incident_id = result["incident_ids"][0]
        incident = api.get(f"/incidents/{incident_id}").json()
        assert "scenario" not in incident
        assert incident["status"] == "findings ready"
        assert [stage["state"] for stage in incident["stages"]] == ["completed"] * 8
        top = api.get(f"/incidents/{incident_id}/candidates").json()[0]
        assert top["service"] == cause
        assert incident["report"]["explanation"].startswith(f"Leading hypothesis for {cause}.")
        assert top["verification"] and all(item["status"] == "verified" for item in top["verification"])
        graph = api.get(f"/graph?incident_id={incident_id}").json()
        assert graph["suspected_service"] == cause
        assert cause in graph["affected_services"]
        observed = api.post(f"/incidents/{incident_id}/ask", headers=headers,
                            json={"question": "What happened to the system?"}).json()
        assert observed["mode"] == "offline" and cause in observed["answer"]
        assert "Probable cause" in observed["answer"] and observed["evidence_ids"]
        search = api.post(f"/incidents/{incident_id}/ask", headers=headers,
                          json={"question": "Which service caused the incident?"}).json()
        assert search["topic"] == "cause" and cause in search["answer"]
        export = api.get(f"/incidents/{incident_id}/report")
        assert export.status_code == 200 and "Verified observations" in export.text
        active = api.post(f"/incidents/{incident_id}/ask", headers=headers,
                          json={"question": "Has the system recovered?"}).json()
        assert active["topic"] == "recovery" and "unverified" in active["answer"]
        if scenario == Scenario.DATABASE:
            assert "gateway" in top["affected_services"]
            assert any(row["source"] == "payment" and row["target"] == "database" and row["failures"]
                       for row in api.get(f"/graph?incident_id={incident_id}").json()["edges"])
            query = api.post(f"/incidents/{incident_id}/ask", headers=headers,
                             json={"question": "What caused the incident?"}).json()
            assert "database" in query["answer"] and query["mode"] == "offline"
            assert api.get(f"/evidence/{query['evidence_ids'][0]}").status_code == 200
            why_payment = api.post(f"/incidents/{incident_id}/ask", headers=headers,
                                   json={"question": "Why did Payment Service fail?"}).json()
            assert "payment's request to database failed" in why_payment["answer"]
            cited = api.get(f"/evidence/{why_payment['evidence_ids'][0]}").json()
            assert (cited["service"], cited["peer"], cited["outcome"]) == ("payment", "database", "error")
            report = api.get(f"/incidents/{incident_id}/report")
            assert report.status_code == 200 and "SQLite dependency" in report.text
            repeated = await_job(api, api.post("/testbed/scenarios", headers=headers,
                                                json={"scenario": scenario.value}))
            assert repeated["incident_ids"] == [incident_id]
            assert api.patch(f"/incidents/{incident_id}", headers=headers,
                             json={"status": "reviewed"}).json()["status"] == "reviewed"
            assert api.patch(f"/incidents/{incident_id}", headers=headers,
                             json={"status": "closed"}).json()["status"] == "closed"
        recovered = await_job(api, api.post("/testbed/restore", headers=headers))
        assert recovered["incident_ids"] == []
        assert all(row["state"] == "healthy" for row in api.get("/services").json())
        assert api.get(f"/incidents/{incident_id}").status_code == 200
        recovery = api.post(f"/incidents/{incident_id}/ask", headers=headers,
                            json={"question": "Has the system recovered?"}).json()
        assert "Recovery observed" in recovery["answer"]
        assert "6 checkout requests" in recovery["answer"]
        assert all(api.get(f"/evidence/{record}").status_code == 200 for record in recovery["evidence_ids"])
        assert api.get("/graph").json()["suspected_service"] is None

    assert len(api.get("/incidents").json()) == 5
    await_job(api, api.post("/testbed/stop", headers=headers))
    assert not api.get("/testbed").json()["running"]
    assert not api.app.state.pipeline.testbed.children
