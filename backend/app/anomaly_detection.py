from collections import defaultdict
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import numpy as np
    from sklearn.ensemble import IsolationForest

from .models import Anomaly, Metric, Snapshot


def features(row: Metric) -> list[float]:
    return [row.p95_ms, row.error_rate, row.request_rate]


class Detector:
    def __init__(self):
        self.baselines: dict[str, np.ndarray] = {}
        self.models: dict[str, IsolationForest] = {}
        self.windows = 0

    def train(self, normal: list[Snapshot]):
        import numpy as np
        from sklearn.ensemble import IsolationForest

        observations = defaultdict(list)
        for batch in normal:
            for metric in batch.metrics:
                observations[metric.service].append(features(metric))
        baselines, models = {}, {}
        for service, rows in observations.items():
            samples = np.asarray(rows)
            baselines[service] = np.median(samples, axis=0)
            if len(samples) >= 4:
                model = IsolationForest(n_estimators=64, contamination=0.15, random_state=42)
                models[service] = model.fit(samples)
        self.baselines, self.models, self.windows = baselines, models, len(normal)

    def detect(self, snapshot: Snapshot) -> list[Anomaly]:
        anomalies = []
        records = {row.id: row for row in snapshot.records}

        def add(service, kind, value, baseline, severity, method, ids):
            if ids:
                anomalies.append(Anomaly(
                    service=service, timestamp=min(records[i].timestamp for i in ids),
                    window=snapshot.window, type=kind, observed=float(value),
                    baseline=float(baseline) if baseline is not None else None,
                    severity=severity, method=method, evidence_ids=ids,
                ))

        groups = defaultdict(list)
        for row in snapshot.records:
            if row.kind == "log" and row.level == "error":
                groups[row.service, row.code].append(row.id)
            if row.kind == "health" and row.outcome != "ok":
                add(row.service, "availability", 0, 1, "critical", "threshold", [row.id])
        for (service, code), ids in groups.items():
            add(service, f"error log · {code}", len(ids), 0, "warning", "log_rule", ids)
        for service in {row.service for row in snapshot.records}:
            rows = [row for row in snapshot.records if row.kind == "span" and row.service == service]
            failed = [row.id for row in rows if row.outcome != "ok"]
            timeouts = [row.id for row in rows if row.outcome == "timeout"]
            add(service, "failed spans", len(failed), 0, "warning", "trace_rule", failed)
            add(service, "dependency timeout", len(timeouts), 0, "critical", "trace_rule", timeouts)

        for metric in snapshot.metrics:
            baseline = self.baselines.get(metric.service)
            median_ms, median_errors, _ = baseline if baseline is not None else (0, 0, 0)
            latency_limit = max(median_ms * 2.5, median_ms + 140)
            error_limit = max(median_errors + 0.10, 0.15)
            ids = metric.evidence_ids
            durations = {evidence_id: records[evidence_id].duration_ms for evidence_id in ids}
            min_latency_support = min(2, metric.count)
            slow = [evidence_id for evidence_id, duration in durations.items() if duration >= latency_limit]
            if metric.p95_ms >= latency_limit and len(slow) >= min_latency_support:
                add(metric.service, "p95 latency", metric.p95_ms, latency_limit, "warning", "threshold", ids)
                add(metric.service, "slow request spans", len(slow), 0, "warning", "trace_rule", slow)
            if metric.error_rate >= error_limit:
                level = "critical" if metric.error_rate >= 0.5 else "warning"
                add(metric.service, "error rate", metric.error_rate, error_limit, level, "threshold", ids)

            model = self.models.get(metric.service)
            # Short local windows vary with scheduling. Require a material change as well as an ML outlier.
            sustained_shift = sum(duration >= median_ms + 110 for duration in durations.values()) >= min_latency_support
            shifted = sustained_shift or metric.error_rate >= error_limit
            if model and shifted and model.predict([features(metric)])[0] < 0:
                score = model.decision_function([features(metric)])[0]
                add(metric.service, "feature vector outlier", score, 0, "warning", "isolation_forest", ids)
        return sorted(anomalies, key=lambda item: (item.timestamp, item.service, item.type))
