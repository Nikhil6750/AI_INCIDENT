from collections import defaultdict

import networkx as nx

from .models import Edge, Graph, Health, Snapshot


def build(snapshot: Snapshot) -> nx.DiGraph:
    graph = nx.DiGraph()
    graph.add_nodes_from((node.service, {"health": node}) for node in snapshot.health)
    calls = defaultdict(list)
    for record in snapshot.records:
        if record.kind == "span" and record.peer:
            calls[record.service, record.peer].append(record)
    for (source, target), rows in sorted(calls.items()):
        graph.add_edge(source, target, edge=Edge(
            source=source, target=target, calls=len(rows),
            failures=sum(row.outcome != "ok" for row in rows), evidence_ids=[row.id for row in rows],
        ))
    return graph


def serialize(graph: nx.DiGraph) -> Graph:
    return Graph(
        nodes=[graph.nodes[name].get("health") or Health(service=name, state="unknown") for name in graph],
        edges=[data["edge"] for _, _, data in graph.edges(data=True)],
    )


def upstream(graph: nx.DiGraph, service: str) -> set[str]:
    return nx.ancestors(graph, service) if service in graph else set()


def downstream(graph: nx.DiGraph, service: str) -> set[str]:
    return nx.descendants(graph, service) if service in graph else set()
