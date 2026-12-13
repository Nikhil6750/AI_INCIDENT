from collections.abc import Callable
from dataclasses import dataclass, field

import networkx as nx

from .models import Evidence, Incident, Metric, Snapshot, ToolStep


@dataclass
class Findings:
    metrics: list[Metric] = field(default_factory=list)
    logs: list[Evidence] = field(default_factory=list)
    spans: list[Evidence] = field(default_factory=list)
    changes: list[Evidence] = field(default_factory=list)
    health: list[Evidence] = field(default_factory=list)
    graph: nx.DiGraph = field(default_factory=nx.DiGraph)
    history: list[ToolStep] = field(default_factory=list)
    missing: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class Context:
    incident: Incident
    snapshot: Snapshot
    graph: nx.DiGraph


@dataclass(frozen=True)
class Tool:
    name: str
    output: str
    run: Callable[[Context], list]


def gather(context: Context, kind: str) -> list[Evidence]:
    return [row for row in context.snapshot.records if row.kind == kind
            and (kind != "log" or row.level == "error")]


TOOLS = {
    "Metric analysis": Tool("Metric analysis", "metrics", lambda ctx: [
        row for row in ctx.snapshot.metrics if row.service in ctx.incident.services]),
    "Trace analysis": Tool("Trace analysis", "spans", lambda ctx: gather(ctx, "span")),
    "Log analysis": Tool("Log analysis", "logs", lambda ctx: gather(ctx, "log")),
    "Availability analysis": Tool("Availability analysis", "health", lambda ctx: gather(ctx, "health")),
    "Recent change analysis": Tool("Recent change analysis", "changes", lambda ctx: gather(ctx, "change")),
    "Dependency analysis": Tool("Dependency analysis", "graph", lambda ctx: [
        item["edge"] for _, _, item in ctx.graph.edges(data=True)]),
}


class InvestigationManager:
    def investigate(self, context: Context) -> Findings:
        result = Findings(graph=context.graph.copy(), missing=list(context.snapshot.issues))
        types = {anomaly.type for anomaly in context.incident.anomalies}
        available = {row.kind for row in context.snapshot.records}
        queue = ["Metric analysis", "Trace analysis"]
        if "availability" in types:
            queue.insert(0, "Availability analysis")
        if any(kind.startswith("error log") for kind in types):
            queue.insert(0, "Log analysis")
        if "change" in available:
            queue.append("Recent change analysis")
        if "span" not in available:
            queue.append("Availability analysis")

        visited = set()
        for _ in range(len(TOOLS)):
            if not queue:
                break
            name = queue.pop(0)
            if name in visited:
                continue
            visited.add(name)
            tool = TOOLS[name]
            try:
                rows = tool.run(context)
            except Exception:
                result.history.append(ToolStep(tool=name, state="failed", detail="Tool execution failed."))
                result.missing.append(f"{name} failed.")
                if "Availability analysis" not in visited and "Availability analysis" not in queue:
                    queue.append("Availability analysis")
                continue
            if not rows:
                result.history.append(ToolStep(tool=name, state="unavailable", detail="No matching evidence."))
                result.missing.append(f"{name} returned no matching evidence.")
                continue
            if tool.output != "graph":
                setattr(result, tool.output, rows)
            ids = [row.id for row in rows if isinstance(row, Evidence)]
            ids.extend(i for row in rows if not isinstance(row, Evidence) for i in row.evidence_ids)
            result.history.append(ToolStep(tool=name, state="completed", detail=f"{len(rows)} findings.",
                                           evidence_ids=list(dict.fromkeys(ids))[:40]))
            if tool.output == "spans":
                if any(row.peer for row in rows) and "Dependency analysis" not in visited:
                    queue.append("Dependency analysis")
                if any(row.outcome != "ok" for row in rows) and "Log analysis" not in visited and "Log analysis" not in queue:
                    queue.append("Log analysis")
                if any(row.outcome == "timeout" for row in rows) and "Availability analysis" not in visited and "Availability analysis" not in queue:
                    queue.append("Availability analysis")
        if "change" not in available:
            result.missing.append("No operational change was observed in this investigation window.")
        return result
