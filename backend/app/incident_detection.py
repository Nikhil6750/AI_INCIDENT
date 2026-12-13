from datetime import timedelta

import networkx as nx

from .models import Anomaly, Incident, Snapshot, Step


def signature(anomalies: list[Anomaly]) -> set[tuple[str, str]]:
    local_errors = {
        (row.service, row.type) for row in anomalies
        if row.method == "log_rule"
        and not row.type.rsplit(" · ", 1)[-1].startswith(("dependency.", "load."))
    }
    if local_errors:
        return local_errors
    for kind in ("availability", "dependency timeout", "failed spans", "p95 latency"):
        anchors = {(row.service, row.type) for row in anomalies if row.type == kind}
        if anchors:
            return anchors
    return set()


def identify(anomalies: list[Anomaly], snapshot: Snapshot, graph: nx.DiGraph,
             prior: list[Incident], stages: list[Step]) -> list[Incident]:
    by_id = {record.id: record for record in snapshot.records}
    groups = nx.Graph()
    for anomaly in anomalies:
        groups.add_node(anomaly.id, anomaly=anomaly)
    for index, anomaly in enumerate(anomalies):
        traces = {by_id[i].trace_id for i in anomaly.evidence_ids} - {None}
        for other in anomalies[index + 1:]:
            if (anomaly.service == other.service
                or traces.intersection(by_id[i].trace_id for i in other.evidence_ids)
                or graph.has_edge(anomaly.service, other.service)
                or graph.has_edge(other.service, anomaly.service)):
                groups.add_edge(anomaly.id, other.id)
    incidents = []
    for component in nx.connected_components(groups):
        members = [item for item in anomalies if item.id in component]
        # A learned outlier can strengthen a measured incident, but alone it has no interpretable trigger.
        if all(item.method == "isolation_forest" for item in members):
            continue
        names = sorted({item.service for item in members})
        severity = "critical" if any(item.severity == "critical" for item in members) else "warning"
        anchors = signature(members)
        previous = next((item for item in prior if item.status != "closed"
                         and (item.last_seen or item.window.end) + timedelta(seconds=60) >= snapshot.window.start
                         and anchors and signature(item.anomalies) == anchors), None)
        if previous:
            previous.last_seen = snapshot.window.end
            previous.occurrences += 1
            incidents.append(previous)
        else:
            incidents.append(Incident(
                window=snapshot.window, last_seen=snapshot.window.end,
                services=names, severity=severity, anomalies=members,
                evidence_ids=sorted({i for item in members for i in item.evidence_ids}),
                stages=[step.model_copy(deep=True) for step in stages],
            ))
    return incidents
