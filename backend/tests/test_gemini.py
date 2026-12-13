import json
from datetime import timedelta
from unittest.mock import patch

import httpx
from fastapi.testclient import TestClient

from backend.app.api import create_app
from backend.app.env import load_local_env
from backend.app.investigation import Context, InvestigationManager
from backend.app.llm import (
    GeminiProvider, ProviderError, ask, configured_provider_state, explain,
    markdown, redact_secrets,
)
from backend.app.models import Evidence, Snapshot, Window, now, uid
from backend.app.rca import rank
from backend.app.evidence_verification import verify_candidates
from backend.tests.test_analysis import use_case


def _investigated_incident():
    snapshot, graph, incident = use_case()
    incident.candidates = rank(incident, InvestigationManager().investigate(Context(incident, snapshot, graph)))
    verify_candidates(incident.candidates, snapshot, graph)
    incident.last_seen = snapshot.window.end
    return snapshot, incident


def _gemini_response(payload: dict, *, usage: dict | None = None) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}, "finishReason": "STOP"}],
            "usageMetadata": usage or {"promptTokenCount": 42, "candidatesTokenCount": 12, "totalTokenCount": 54},
        },
    )


def test_env_loading_and_provider_configuration(tmp_path, monkeypatch):
    for var in ("AIC_REASONING", "GEMINI_API_KEY", "AIC_GEMINI_MODEL", "OPENAI_API_KEY", "AIC_OPENAI_MODEL"):
        monkeypatch.delenv(var, raising=False)
    provider, status = configured_provider_state()
    assert provider is None and status.provider == "offline" and status.state == "offline"

    monkeypatch.setenv("AIC_REASONING", "gemini")
    provider, status = configured_provider_state()
    assert provider is None and status.provider == "gemini" and status.state == "not_configured"
    assert not status.key_configured

    env_file = tmp_path / ".env"
    env_file.write_text('AIC_GEMINI_MODEL="gemini-3.8-flash"\nGEMINI_API_KEY=AIzaFakeSecretKey1234567890\n', encoding="utf-8")
    load_local_env(env_file)
    provider, status = configured_provider_state()
    assert isinstance(provider, GeminiProvider)
    assert status.state == "configured" and status.model == "gemini-3.8-flash" and status.key_configured

    # Explicit environment overrides .env
    monkeypatch.setenv("AIC_GEMINI_MODEL", "gemini-3.6-flash")
    load_local_env(env_file)
    provider, status = configured_provider_state()
    assert status.model == "gemini-3.6-flash"


def test_gemini_request_construction_and_credential_redaction():
    captured = {}
    secret = "AIzaFakeSecretValue1234567890"

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["headers"] = dict(request.headers)
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return _gemini_response({"selected_ids": ["1", "0"], "cited_services": ["database"]})

    provider = GeminiProvider(secret, "gemini-3.8-flash", transport=httpx.MockTransport(handler))
    picked = provider.select("Order observations", {"0": "obs 0", "1": "obs 1"}, known_services={"database", "payment"})
    assert picked == ["1", "0"]
    assert secret not in captured["url"]
    assert captured["headers"]["x-goog-api-key"] == secret
    assert captured["body"]["generationConfig"]["responseMimeType"] == "application/json"
    assert "responseSchema" in captured["body"]["generationConfig"]
    assert "untrusted data" in captured["body"]["systemInstruction"]["parts"][0]["text"].lower()
    assert provider.last_usage == {"promptTokenCount": 42, "candidatesTokenCount": 12, "totalTokenCount": 54}
    assert secret not in redact_secrets(f"https://example.test?key={secret} failed with {secret}", secret)


def test_gemini_validation_rejects_unknown_ids_unknown_services_and_empty_responses():
    # Unknown option ID
    bad_id = GeminiProvider(
        "AIzaTestKey1234567890", "gemini-3.8-flash",
        transport=httpx.MockTransport(lambda _: _gemini_response({"selected_ids": ["999"]})),
    )
    try:
        bad_id.select("task", {"0": "valid"})
        assert False, "expected ProviderError"
    except ProviderError as exc:
        assert exc.code == "invalid_output"

    # Unknown service
    bad_svc = GeminiProvider(
        "AIzaTestKey1234567890", "gemini-3.8-flash",
        transport=httpx.MockTransport(lambda _: _gemini_response({"selected_ids": ["0"], "cited_services": ["redis"]})),
    )
    try:
        bad_svc.select("task", {"0": "valid"}, known_services={"database", "payment"})
        assert False, "expected ProviderError"
    except ProviderError as exc:
        assert exc.code == "invalid_output"

    # Empty / safety blocked
    blocked = GeminiProvider(
        "AIzaTestKey1234567890", "gemini-3.8-flash",
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"candidates": [{"finishReason": "SAFETY"}]})),
    )
    try:
        blocked.select("task", {"0": "valid"})
        assert False, "expected ProviderError"
    except ProviderError as exc:
        assert exc.code == "empty_response"


def test_gemini_error_handling_retries_and_offline_fallback():
    secret = "AIzaRevokedKey1234567890"
    calls = {"invalid": 0, "transient": 0, "timeout": 0}

    def invalid_handler(_: httpx.Request) -> httpx.Response:
        calls["invalid"] += 1
        return httpx.Response(400, json={"error": {"message": f"API key not valid: {secret}"}})

    invalid_provider = GeminiProvider(secret, "gemini-3.8-flash", max_retries=1,
                                      transport=httpx.MockTransport(invalid_handler))
    _, incident = _investigated_incident()
    _, status = configured_provider_state()
    status.provider, status.state, status.model, status.key_configured = "gemini", "configured", "gemini-3.8-flash", True
    report = explain(incident, invalid_provider, status=status)
    assert calls["invalid"] == 1  # invalid key must not retry
    assert report.mode == "offline" and report.fallback_from == "gemini"
    assert secret not in (report.fallback_reason or "")
    assert status.state == "unavailable" and secret not in status.detail
    incident.report = report
    assert "fallback from gemini" in markdown(incident).lower()
    assert secret not in markdown(incident)

    # Rate limit transient retry -> succeeds on second attempt
    def rate_then_ok(_: httpx.Request) -> httpx.Response:
        calls["transient"] += 1
        if calls["transient"] == 1:
            return httpx.Response(429, json={"error": {"message": "Rate limit exceeded, try again."}})
        return _gemini_response({"selected_ids": ["cause"]})

    with patch("backend.app.llm.sleep", return_value=None):
        retry_provider = GeminiProvider(secret, "gemini-3.8-flash", max_retries=1,
                                        transport=httpx.MockTransport(rate_then_ok))
        ans = ask(incident, "What caused this incident?", retry_provider, status=status)
    assert calls["transient"] == 2
    assert ans.mode == "gemini" and ans.model == "gemini-3.8-flash" and status.state == "connected"

    # Timeout -> retries once then falls back to offline
    def always_timeout(_: httpx.Request) -> httpx.Response:
        calls["timeout"] += 1
        raise httpx.ReadTimeout("timed out")

    with patch("backend.app.llm.sleep", return_value=None):
        timeout_provider = GeminiProvider(secret, "gemini-3.8-flash", max_retries=1,
                                          transport=httpx.MockTransport(always_timeout))
        fallback_ans = ask(incident, "Why did Payment Service fail?", timeout_provider, status=status)
    assert calls["timeout"] == 2
    assert fallback_ans.mode == "offline" and fallback_ans.fallback_from == "gemini"
    assert "payment's request to database failed" in fallback_ans.answer
    assert status.state == "unavailable" and "timed out" in status.detail.lower()


def test_gemini_report_chatbot_recovery_and_insufficient_evidence():
    snapshot, incident = _investigated_incident()
    secret = "AIzaMockGemini1234567890"

    def smart_handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        user_payload = json.loads(body["contents"][0]["parts"][0]["text"])
        opts = user_payload["options"]
        task = user_payload["task"]
        if "Order the most relevant" in task:
            keys = list(opts.keys())
            return _gemini_response({"selected_ids": list(reversed(keys))})
        if "Payment Service" in task and "service_payment" in opts:
            return _gemini_response({"selected_ids": ["service_payment"]})
        if "Redis" in task and "insufficient" in opts:
            return _gemini_response({"selected_ids": ["insufficient"]})
        if "Recovery check" in task:
            return _gemini_response({"selected_ids": ["verdict", *(k for k in ("probes",) if k in opts)]})
        return _gemini_response({"selected_ids": [next(iter(opts))]})

    provider = GeminiProvider(secret, "gemini-3.8-flash", transport=httpx.MockTransport(smart_handler))
    incident.report = explain(incident, provider)
    assert incident.report.mode == "gemini" and incident.report.model == "gemini-3.8-flash"
    assert incident.candidates[0].service == "database"  # Deterministic ranking untouched

    why_payment = ask(incident, "Why did Payment Service fail?", provider)
    assert why_payment.mode == "gemini"
    assert "payment's request to database failed" in why_payment.answer
    assert why_payment.evidence_ids

    insufficient = ask(incident, "Why did Redis fail?", provider)
    assert insufficient.mode == "gemini"
    assert "insufficient verified evidence" in insufficient.answer.lower()

    # Recovery requires newer measured snapshot
    not_recovered = ask(incident, "Has the system recovered?", provider, live=snapshot)
    assert not_recovered.mode == "gemini" and "unverified" in not_recovered.answer.lower()

    later = snapshot.window.end + timedelta(seconds=5)
    live_ok = Snapshot(
        window=Window(start=later, end=later + timedelta(seconds=2)),
        records=[],
        metrics=[snapshot.metrics[0].model_copy(update={
            "service": "gateway", "window": Window(start=later, end=later + timedelta(seconds=2)),
            "count": 6, "failures": 0, "error_rate": 0.0,
        })],
        series=[],
        health=[row.model_copy(update={
            "state": "healthy",
            "probe": Evidence(kind="health", service=row.service, operation="health",
                              timestamp=later + timedelta(seconds=1), outcome="ok", status=200),
        }) for row in snapshot.health],
        issues=[],
        traces={},
    )
    recovered = ask(incident, "Has the system recovered?", provider, live=live_ok)
    assert recovered.mode == "gemini" and "Recovery observed" in recovered.answer


def test_backend_provider_test_endpoint_and_health_status(tmp_path, monkeypatch):
    monkeypatch.setenv("AIC_REASONING", "gemini")
    monkeypatch.setenv("AIC_GEMINI_MODEL", "gemini-3.8-flash")
    monkeypatch.setenv("GEMINI_API_KEY", "AIzaEndpointTest1234567890")
    token = "provider-test-session"

    def transport_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={
                "models": [
                    {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
                    {"name": "models/embedding-001", "supportedGenerationMethods": ["embedContent"]},
                ]
            })
        return _gemini_response({"selected_ids": ["ok"], "cited_services": ["database"]})

    with TestClient(create_app(tmp_path, 19550, token), base_url="http://127.0.0.1") as api:
        api.app.state.pipeline.provider = GeminiProvider(
            "AIzaEndpointTest1234567890", "gemini-3.8-flash",
            transport=httpx.MockTransport(transport_handler),
        )
        health_before = api.get("/health").json()
        assert health_before["reasoning"] == "gemini configured"
        assert health_before["provider_status"]["state"] == "configured"
        assert "AIzaEndpointTest" not in api.get("/health").text

        assert api.post("/provider/test").status_code == 403
        res = api.post("/provider/test", headers={"X-Incident-Session": token})
        assert res.status_code == 200
        body = res.json()
        assert body["ok"] is True
        assert body["provider_status"]["state"] == "connected"
        assert body["available_models"] == ["gemini-3.8-flash"]
        assert api.get("/health").json()["reasoning"] == "gemini enabled"
