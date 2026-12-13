from collections import defaultdict
from datetime import timedelta
from statistics import quantiles

from pydantic import ValidationError

from .models import Evidence, Health, Metric, Snapshot, Window


def aggregate(records: list[Evidence], window: Window) -> list[Metric]:
    grouped = defaultdict(list)
    for row in records:
        if row.kind == "span" and row.peer is None:
            grouped[row.service].append(row)
    metrics = []
    elapsed = max((window.end - window.start).total_seconds(), 0.001)
    for service, spans in sorted(grouped.items()):
        values = [span.duration_ms for span in spans]
        p95 = quantiles(values, n=20, method="inclusive")[-1] if len(values) > 1 else values[0]
        failures = sum(span.outcome != "ok" for span in spans)
        metrics.append(Metric(
            service=service, window=window, count=len(spans), failures=failures,
            request_rate=len(spans) / elapsed, error_rate=failures / len(spans),
            p95_ms=p95, evidence_ids=[span.id for span in spans],
        ))
    return metrics


def request_local_time(request: Evidence, records: list[Evidence]) -> tuple[float, list[str]]:
    calls = [row for row in records if row.kind == "span" and row.peer
             and row.service == request.service and row.trace_id == request.trace_id
             and row.parent_span_id == request.span_id]
    intervals = sorted((max(row.started_at, request.started_at), min(row.timestamp, request.timestamp))
                       for row in calls)
    occupied_ms = 0.0
    cursor = request.started_at
    for start, end in intervals:
        if end > max(start, cursor):
            occupied_ms += (end - max(start, cursor)).total_seconds() * 1000
            cursor = end
    return max(0.0, request.duration_ms - occupied_ms), [request.id, *(row.id for row in calls)]


def prepare(raw: list[dict], window: Window, expected: tuple[str, ...] = ()) -> Snapshot:
    records, issues, seen = [], [], set()
    for index, payload in enumerate(raw):
        try:
            record = Evidence.model_validate(payload)
        except ValidationError as error:
            field = ".".join(str(part) for part in error.errors()[0]["loc"]) or "record"
            issues.append(f"Malformed telemetry at row {index + 1} ({field}).")
            continue
        if record.id in seen:
            issues.append(f"Duplicate evidence {record.id} discarded.")
            continue
        if not window.contains(record.timestamp):
            issues.append(f"Evidence {record.id} lies outside the window.")
            continue
        seen.add(record.id)
        records.append(record)
    records.sort(key=lambda record: (record.timestamp, record.id))
    metrics = aggregate(records, window)
    by_service = {row.service: row for row in metrics}
    probes = {row.service: row for row in records if row.kind == "health"}
    states = []
    names = sorted(set(expected) | set(by_service) | set(probes))
    for service in names:
        probe, metric = probes.get(service), by_service.get(service)
        if probe and probe.outcome != "ok":
            state = "critical"
        elif metric and metric.error_rate >= 0.5:
            state = "critical"
        elif metric and metric.error_rate:
            state = "degraded"
        elif probe or metric:
            state = "healthy"
        else:
            state = "unknown"
        if not metric:
            issues.append(f"No request spans observed for {service}.")
        if not probe:
            issues.append(f"No availability probe observed for {service}.")
        states.append(Health(service=service, state=state, probe=probe))

    traces, buckets = defaultdict(list), defaultdict(list)
    known_spans = {row.span_id for row in records if row.kind == "span"}
    missing_parents = 0
    for row in records:
        if row.trace_id:
            traces[row.trace_id].append(row.id)
        if row.kind == "span":
            if row.parent_span_id and row.parent_span_id not in known_spans:
                missing_parents += 1
            buckets[int((row.timestamp - window.start).total_seconds())].append(row)
    if missing_parents:
        issues.append(f"{missing_parents} span(s) have missing parent evidence.")
    series = []
    for offset, rows in sorted(buckets.items()):
        start = window.start + timedelta(seconds=offset)
        if start < window.end:
            series.extend(aggregate(rows, Window(start=start, end=min(start + timedelta(seconds=1), window.end))))
    return Snapshot(window=window, records=records, metrics=metrics, series=series,
                    health=states, issues=issues, traces=dict(traces))
