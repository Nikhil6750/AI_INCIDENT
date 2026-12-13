import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from backend.app.llm import leading
from backend.app.models import Job, Scenario
from backend.app.pipeline import Pipeline
from backend.app.preprocessing import prepare
from testbed.fault_injection import SERVICES

ROOT = Path(__file__).resolve().parents[1]
GROUND_TRUTH = ROOT / "data" / "ground_truth" / "scenarios.json"


def ratio(numerator, denominator):
    return numerator / denominator if denominator else 0.0


def evaluate(base_port: int, repeats: int, work_dir: Path):
    labels = json.loads(GROUND_TRUTH.read_text(encoding="utf-8"))
    results = []
    for trial in range(1, repeats + 1):
        with TemporaryDirectory(prefix="trial-", dir=work_dir, ignore_cleanup_errors=True) as folder:
            pipeline = Pipeline(Path(folder), base_port)
            pipeline.provider = None
            try:
                pipeline.testbed.start()
                pipeline.testbed.exercise(3, Scenario.NORMAL)
                windows = [pipeline.testbed.exercise(4)[0] for _ in range(8)]
                pipeline.detector.train([
                    prepare(pipeline.storage.raw(window), window, SERVICES) for window in windows
                ])
                for scenario_name, expected in labels.items():
                    pipeline.episode.clear()
                    pipeline.testbed.exercise(2, Scenario.NORMAL)
                    job = Job()
                    window, onset = pipeline.testbed.exercise(6, Scenario(scenario_name))
                    snapshot = prepare(pipeline.storage.raw(window), window, SERVICES)
                    pipeline.storage.save_snapshot(snapshot)
                    incidents = pipeline.detect_window(snapshot, job)
                    ranked, times, delays = [], [], []
                    verified = rejected = 0
                    for incident in incidents:
                        delays.append((incident.detected_at - onset).total_seconds() * 1000)
                        start = perf_counter()
                        pipeline.investigate(job, incident.id)
                        times.append((perf_counter() - start) * 1000)
                        saved = pipeline.storage.incident(incident.id)
                        ranked.extend(saved.candidates)
                        for candidate in saved.candidates:
                            verified += sum(item.status == "verified" for item in candidate.verification)
                            rejected += sum(item.status == "rejected" for item in candidate.verification)
                    ranked.sort(key=lambda item: (-item.score, item.service))
                    order = list(dict.fromkeys(item.service for item in ranked))
                    primary = pipeline.storage.incident(incidents[0].id) if incidents else None
                    result = {
                        "trial": trial, "scenario": scenario_name, "expected": expected,
                        "detected": bool(incidents), "ranked_services": order,
                        "leading_hypothesis": leading(primary).service if primary and leading(primary) else None,
                        "detection_delay_ms": round(min(delays), 2) if delays else None,
                        "investigation_ms": round(sum(times), 2) if times else None,
                        "verified": verified, "rejected": rejected,
                        "observed_requests": sum(row.count for row in snapshot.metrics),
                    }
                    print(result, flush=True)
                    results.append(result)
            finally:
                pipeline.close()
    tp = sum(bool(row["expected"]) and row["detected"] for row in results)
    fp = sum(not row["expected"] and row["detected"] for row in results)
    fn = sum(bool(row["expected"]) and not row["detected"] for row in results)
    tn = len(results) - tp - fp - fn
    positive = [row for row in results if row["expected"]]
    precision, recall = ratio(tp, tp + fp), ratio(tp, tp + fn)
    metrics = {
        "true_positives": tp, "false_positives": fp, "false_negatives": fn, "true_negatives": tn,
        "precision": precision, "recall": recall, "f1": ratio(2 * precision * recall, precision + recall),
        "top_1": ratio(sum(row["ranked_services"][:1] == [row["expected"]] for row in positive), len(positive)),
        "top_3": ratio(sum(row["expected"] in row["ranked_services"][:3] for row in positive), len(positive)),
        "verified": sum(row["verified"] for row in results),
        "rejected": sum(row["rejected"] for row in results),
    }
    for field in ("detection_delay_ms", "investigation_ms"):
        observed = [row[field] for row in positive if row[field] is not None]
        metrics[f"mean_{field}"] = round(sum(observed) / len(observed), 2) if observed else None
    return {"metrics": metrics, "runs": results}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-port", type=int, default=19420)
    parser.add_argument("--repeats", type=int, choices=range(1, 11), default=3)
    parser.add_argument("--out", type=Path, default=ROOT / ".local" / "evaluation")
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    results = evaluate(args.base_port, args.repeats, args.out)
    (args.out / "results.json").write_text(json.dumps(results, indent=2) + "\n", encoding="utf-8")
    lines = ["# Preliminary local evaluation", "",
             f"{args.repeats} independent service sessions with eight fresh normal training windows each.",
             "One held-out normal window and five controlled fault windows per session.", "",
             "| Metric | Measured value |", "| --- | --- |"]
    lines.extend(f"| {key.replace('_', ' ')} | {value} |" for key, value in results["metrics"].items())
    lines.extend(["", "Top-1 and top-3 use all held-out fault windows, including any missed detections.",
                  "Delay includes the checkout batch and detection. Investigation time includes persistence.",
                  "These results describe the local testbed and do not establish production performance."])
    (args.out / "results.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
