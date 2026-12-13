from datetime import timedelta
from unittest.mock import patch

import pytest
from pydantic import ValidationError

from backend.app.anomaly_detection import Detector
from backend.app.dependency_analysis import build, downstream, upstream
from backend.app.evidence_verification import verify, verify_candidates
from backend.app.incident_detection import identify
from backend.app.investigation import Context, InvestigationManager, TOOLS, Tool
from backend.app.llm import ask, explain, markdown
from backend.app.models import Anomaly, Claim, Evidence, Stage, Step, Window, now, uid
from backend.app.preprocessing import prepare
from backend.app.rca import rank


def sample(latency=15.0, fail=False):
    start = now()
    window = Window(start=start, end=start + timedelta(seconds=3))
    rows = []
    for index in range(4):
        trace = uid()
        span = uid()
        peer_span = uid()
        offset = start + timedelta(milliseconds=20 + index * 500)

        def add(service, duration, span_id, parent=None, peer=None):
            rows.append(Evidence(kind="span", service=service, operation="request",
                                 timestamp=offset + timedelta(milliseconds=duration),
                                 started_at=offset, trace_id=trace, span_id=span_id,
                                 parent_span_id=parent, peer=peer, status=503 if fail else 200,
                                 outcome="error" if fail else "ok", duration_ms=duration))
        add("database", latency, uid(), peer_span)
        add("payment", latency + 3, peer_span, span, "database")
        add("payment", latency + 6, span)
        if fail:
            rows.append(Evidence(kind="log", service="database", operation="request",
                                 timestamp=offset + timedelta(milliseconds=1), trace_id=trace,
                                 code="database.open_failed", message="SQLite connection failed.",
                                 level="error"))
    return [row.model_dump(mode="json") for row in rows], window


def use_case():
    raw, window = sample(fail=True)
    snapshot = prepare(raw, window, ("database", "payment"))
    graph = build(snapshot)
    anomalies = Detector().detect(snapshot)
    incidents = identify(anomalies, snapshot, graph, [], [Step(stage=stage) for stage in Stage])
    return snapshot, graph, incidents[0]


def test_schema_and_preprocessing():
    rows, window = sample()
    rows[0]["timestamp"] = rows[0]["timestamp"].replace("Z", "+00:00")
    malformed = {**rows[0], "duration_ms": None}
    mislabeled = {**rows[0], "scenario": "unexpected"}
    with pytest.raises(ValidationError):
        Evidence.model_validate(malformed)
    snapshot = prepare([*rows, rows[0], malformed, mislabeled], window, ("database", "payment", "inventory"))
    assert len(snapshot.records) == len(rows)
    assert len(snapshot.traces) == 4
    assert len(snapshot.series) > len(snapshot.metrics)
    assert len([issue for issue in snapshot.issues if "Malformed" in issue]) == 2
    assert any("Duplicate" in issue for issue in snapshot.issues)
    assert any(node.service == "inventory" and node.state == "unknown" for node in snapshot.health)
    assert all(row.service != "inventory" for row in snapshot.metrics)
    assert snapshot.records[0].timestamp.utcoffset() == timedelta(0)


def test_statistical_and_isolation_forest():
    detector = Detector()
    detector.train([prepare(*sample(latency=value)) for value in (13, 14, 15, 15, 16, 16, 17, 18)])
    assert detector.models.keys() == {"database", "payment"}
    for _ in range(3):
        assert detector.detect(prepare(*sample(latency=16))) == []
    rows, window = sample(latency=16)
    spike = next(row for row in rows if row["service"] == "payment" and row["peer"] is None)
    spike["duration_ms"] = 450
    assert detector.detect(prepare(rows, window)) == []
    anomalies = detector.detect(prepare(*sample(latency=340)))
    assert any(row.type == "p95 latency" and row.method == "threshold" for row in anomalies)
    assert any(row.method == "isolation_forest" for row in anomalies)
    assert any(row.method == "trace_rule" and row.type == "slow request spans" for row in anomalies)


def test_grouping_dependency_propagation_and_ranking():
    snapshot, graph, incident = use_case()
    assert incident.services == ["database", "payment"]
    assert upstream(graph, "database") == {"payment"}
    assert downstream(graph, "payment") == {"database"}
    payment = next(item for item in incident.anomalies if item.service == "payment")
    isolated = payment.model_copy(update={"method": "isolation_forest", "type": "feature vector outlier"})
    assert identify([isolated], snapshot, graph, [], incident.stages) == []
    noisy_timeout = payment.model_copy(update={"id": uid(), "type": "dependency timeout"})
    grouped = identify([*incident.anomalies, noisy_timeout], snapshot, graph, [incident], incident.stages)
    assert len(grouped) == 1 and grouped[0].id == incident.id
    findings = InvestigationManager().investigate(Context(incident, snapshot, graph))
    candidates = rank(incident, findings)
    assert candidates[0].service == "database"
    assert candidates[0].affected_services == ["database", "payment"]
    assert candidates[1].cause == "Propagated dependency failure"
    assert any(item.tool == "Dependency analysis" for item in findings.history)


def test_evidence_checks_subject_values_window_and_graph():
    snapshot, graph, incident = use_case()
    findings = InvestigationManager().investigate(Context(incident, snapshot, graph))
    candidates = rank(incident, findings)
    verify_candidates(candidates, snapshot, graph)
    assert all(item.status == "verified" for candidate in candidates for item in candidate.verification)
    claim = next(item for item in candidates[0].claims if item.kind == "log")
    assert verify(claim.model_copy(update={"value": "different message"}), snapshot, graph).status == "rejected"
    assert verify(claim.model_copy(update={"service": "payment"}), snapshot, graph).status == "rejected"
    assert verify(claim.model_copy(update={"evidence_ids": [uid()]}), snapshot, graph).status == "rejected"
    metric = next(item for item in candidates[0].claims if item.kind == "metric")
    assert verify(metric.model_copy(update={"value": 0.5}), snapshot, graph).status == "rejected"
    assert verify(metric.model_copy(update={"evidence_ids": metric.evidence_ids[:1]}), snapshot, graph).status == "rejected"
    dependency = next(item for item in candidates[0].claims if item.kind == "dependency")
    assert verify(dependency.model_copy(update={"value": "payment"}), snapshot, graph).status == "rejected"
    shifted = Window(start=snapshot.window.end, end=snapshot.window.end + timedelta(seconds=5))
    assert verify(claim, snapshot.model_copy(update={"window": shifted}), graph).status == "rejected"


def test_manager_adapts_and_recovers_from_partial_data():
    snapshot, graph, incident = use_case()

    def fail(_):
        raise RuntimeError("test tool failure")

    replacement = Tool("Log analysis", "logs", fail)
    with patch.dict(TOOLS, {"Log analysis": replacement}):
        result = InvestigationManager().investigate(Context(incident, snapshot, graph))
    assert any(item.tool == "Log analysis" and item.state == "failed" for item in result.history)
    assert any(item.tool == "Availability analysis" and item.state == "unavailable" for item in result.history)
    assert any(item.tool == "Trace analysis" and item.state == "completed" for item in result.history)
    assert len(result.history) <= len(TOOLS)


def test_offline_reporting_chat_and_untrusted_provider_output():
    snapshot, graph, incident = use_case()
    incident.candidates = rank(incident, InvestigationManager().investigate(Context(incident, snapshot, graph)))
    verify_candidates(incident.candidates, snapshot, graph)
    incident.report = explain(incident)
    assert incident.report.mode == "offline"
    assert "database" in incident.report.explanation
    assert "verified" in markdown(incident).lower()
    for question in ("caused?", "which services are affected?", "why did payment fail?",
                     "what evidence supports it?", "what should I investigate next?",
                     "which was first?", "how did it propagate?"):
        answer = ask(incident, question)
        assert answer.mode == "offline" and answer.answer and answer.evidence_ids

    class FakeProvider:
        def select(self, _task, options):
            assert "SQLite connection failed." not in repr(options)
            return ["invented claim"]

    assert explain(incident, FakeProvider()).mode == "offline"

    class ValidProvider:
        def select(self, _task, options):
            return [next(iter(options))]

    assert explain(incident, ValidProvider()).mode == "openai"
    assert ask(incident, "Could you summarize?", ValidProvider()).mode == "openai"
    incident.candidates[0].verification = []
    assert "Insufficient" in explain(incident).explanation
