import math

import networkx as nx

from .models import Candidate, Claim, Snapshot, Verification
from .preprocessing import aggregate, request_local_time


def verify(claim: Claim, snapshot: Snapshot, graph: nx.DiGraph) -> Verification:
    indexed = {item.id: item for item in snapshot.records}
    records = [indexed.get(i) for i in claim.evidence_ids]
    reason = ""

    if not records or any(row is None for row in records):
        reason = "Evidence identifier is missing or unknown."
    elif len(set(claim.evidence_ids)) != len(records):
        reason = "Duplicate evidence identifiers are not valid support."
    elif any(not snapshot.window.contains(row.timestamp) for row in records):
        reason = "Evidence is outside the investigation window."
    elif any(row.service != claim.service for row in records):
        reason = "Evidence service does not match the claim."
    elif claim.kind == "metric":
        valid_fields = {"count", "failures", "request_rate", "error_rate", "p95_ms"}
        metrics = aggregate(snapshot.records, snapshot.window)
        matching = next((item for item in metrics if item.service == claim.service), None)
        if (claim.field not in valid_fields or not matching or isinstance(claim.value, str)
            or set(matching.evidence_ids) != set(claim.evidence_ids)
            or not math.isclose(getattr(matching, claim.field), claim.value, rel_tol=1e-9, abs_tol=1e-9)):
            reason = "Metric value or its complete source population does not match the recomputed metric."
    elif claim.kind == "dependency":
        if (claim.field != "calls" or not graph.has_edge(claim.service, claim.value)
            or any(row.kind != "span" or row.peer != claim.value for row in records)):
            reason = "Referenced spans do not establish the claimed graph edge."
    elif claim.kind == "span" and claim.field == "local_ms":
        if records[0].kind != "span" or records[0].peer or isinstance(claim.value, str):
            reason = "A local duration requires an inbound request span and a numeric value."
        else:
            local_ms, ids = request_local_time(records[0], snapshot.records)
            if set(ids) != set(claim.evidence_ids) or not math.isclose(local_ms, claim.value, abs_tol=1e-9):
                reason = "Local span duration does not match the observed downstream calls."
    else:
        fields = {"log": {"message", "code"}, "span": {"outcome", "status", "duration_ms"},
                  "change": {"message", "code"}, "health": {"outcome", "status"}}
        if (claim.field not in fields.get(claim.kind, set())
            or any(row.kind != claim.kind or getattr(row, claim.field, None) != claim.value for row in records)):
            reason = "Record type, field or observed value does not match the claim."
    return Verification(claim=claim, status="rejected" if reason else "verified",
                        reason=reason or "Matched the cited telemetry in the investigation window.")


def verify_candidates(candidates: list[Candidate], snapshot: Snapshot, graph: nx.DiGraph):
    for candidate in candidates:
        candidate.verification = [verify(claim, snapshot, graph) for claim in candidate.claims]
