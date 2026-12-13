import networkx as nx

from .dependency_analysis import upstream
from .investigation import Findings
from .models import Candidate, Claim, Incident
from .preprocessing import request_local_time


def rank(incident: Incident, data: Findings) -> list[Candidate]:
    candidates = []
    observed = set(incident.services)
    for name in sorted(observed):
        reasons, claims, gaps = [], [], []
        score = 0

        def points(value, explanation):
            nonlocal score
            score += value
            reasons.append(f"{value:+d} {explanation}")

        local = [row for row in data.spans if row.service == name and not row.peer]
        outgoing = [row for row in data.spans if row.service == name and row.peer and row.outcome != "ok"]
        inbound = [row for row in data.spans if row.peer == name and row.outcome != "ok"]
        errors = [row for row in data.logs if row.service == name and not row.code.startswith("dependency.")
                  and row.code != "load.request_failed"]
        probes = [row for row in data.health if row.service == name and row.outcome != "ok"]
        metrics = next((row for row in data.metrics if row.service == name), None)
        changes = [row for row in data.changes if row.service == name]
        local_failed = [row for row in local if row.outcome != "ok"]
        failing_traces = {row.trace_id for row in outgoing}
        originating = [row for row in local_failed if row.trace_id not in failing_traces]
        slow = any(item.service == name and item.type == "p95 latency" for item in incident.anomalies)
        candidate_cause = "Anomalous behavior with uncertain origin"

        if any(item.service == name and item.severity == "critical" for item in incident.anomalies):
            points(2, "critical anomaly")
        if originating:
            row = originating[0]
            points(5, "local request failed without an observed failed downstream call in the same trace")
            claims.append(Claim(kind="span", service=name, field="outcome", value=row.outcome, evidence_ids=[row.id]))
            if row.started_at < incident.detected_at:
                # Evidence of ordering comes from completed spans sharing this trace.
                later = [item for item in inbound if item.trace_id == row.trace_id and row.timestamp <= item.timestamp]
                if later:
                    points(2, "local failure completed before its caller recorded the failed dependency call")
            candidate_cause = "Local request failure"
        if errors:
            row = errors[0]
            points(7, "service logged a specific local error")
            claims.append(Claim(kind="log", service=name, field="message", value=row.message, evidence_ids=[row.id]))
            candidate_cause = {
                "database.open_failed": "SQLite dependency could not open its database",
                "configuration.invalid": "Checkout configuration failed validation",
                "inventory.unavailable": "Inventory reservations became unavailable",
            }.get(row.code, "Internal service error")
        else:
            gaps.append("No specific local error log was available.")
        if probes:
            points(5, "independent health probe failed")
            claims.append(Claim(kind="health", service=name, field="outcome", value="error", evidence_ids=[probes[0].id]))
            if not errors:
                candidate_cause = "Service availability failure"
        if slow and metrics:
            points(4, "measured p95 request latency exceeded the baseline threshold")
            claims.append(Claim(kind="metric", service=name, field="p95_ms", value=metrics.p95_ms,
                                evidence_ids=metrics.evidence_ids))
            local_times = [request_local_time(row, data.spans) for row in local]
            if local_times:
                local_ms, ids = max(local_times, key=lambda item: item[0])
                if local_ms >= 130:
                    points(5, "at least one slow request spent 130 ms or more outside observed downstream calls")
                    claims.append(Claim(kind="span", service=name, field="local_ms",
                                        value=local_ms, evidence_ids=ids))
            if not errors and not probes:
                candidate_cause = "Elevated local request latency"
        if local_failed and metrics:
            claims.append(Claim(kind="metric", service=name, field="error_rate", value=metrics.error_rate,
                                evidence_ids=metrics.evidence_ids))
        if inbound:
            row = inbound[0]
            points(3, "an observed caller recorded a failed dependency call to this service")
            claims.append(Claim(kind="dependency", service=row.service, field="calls", value=name, evidence_ids=[row.id]))
            if any(row.outcome == "timeout" for row in inbound) and slow:
                points(4, "upstream timed out while this service showed elevated local latency")
        if outgoing:
            outgoing_peers = sorted({row.peer for row in outgoing})
            points(-8, f"failed downstream calls to {', '.join(outgoing_peers)} explain upstream symptoms")
            row = outgoing[0]
            claims.append(Claim(kind="dependency", service=name, field="calls", value=row.peer, evidence_ids=[row.id]))
            claims.append(Claim(kind="span", service=name, field="outcome", value=row.outcome, evidence_ids=[row.id]))
            gaps.append("An observed downstream failure is a competing explanation.")
            if not originating and not errors:
                candidate_cause = "Propagated dependency failure"
        if changes:
            row = changes[-1]
            prior_to_failure = any(row.timestamp <= span.started_at for span in originating)
            if prior_to_failure:
                points(4, "an observed change preceded a local failure")
            claims.append(Claim(kind="change", service=name, field="message", value=row.message, evidence_ids=[row.id]))
        if not local and not probes:
            gaps.append("No local request span or failed health probe was available.")
        traces = {row.trace_id for row in [*local_failed, *inbound]} - {None}
        if slow:
            traces.update(row.trace_id for row in local if row.duration_ms >= 140)
        impacted = {name}
        for member in upstream(data.graph, name) & observed:
            path_exists = nx.has_path(data.graph, member, name)
            if path_exists and any(row.trace_id in traces and row.service == member for row in data.spans):
                impacted.add(member)
        if claims:
            candidates.append(Candidate(
                service=name, cause=candidate_cause, score=score, reasons=reasons, claims=claims,
                gaps=gaps, affected_services=sorted(impacted), affected_traces=len(traces),
                next_checks=[f"Inspect {name} health and request spans in the incident window.",
                             (f"Check the local error at {name} and correlate it with its caller spans." if errors
                              else f"Compare {name} request timings with its dependencies.")],
            ))
    return sorted(candidates, key=lambda item: (-item.score, item.service))
