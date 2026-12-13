# Architecture

| Stage | Implementation | Input and output |
| --- | --- | --- |
| Distributed application | `testbed/service.py` | Gateway accepts checkouts. Order calls Inventory and Payment. Payment calls the SQLite Database service. |
| Telemetry collection | `testbed/telemetry.py`, `backend/app/storage.py` | Real request timing, request and dependency results, structured logs, deployment events and availability probes become raw records. |
| Acquisition and preprocessing | `backend/app/models.py`, `backend/app/preprocessing.py` | Validate records, normalize to UTC, deduplicate, correlate trace IDs and compute per-service features. |
| Anomaly detection | `backend/app/anomaly_detection.py` | Compare with normal service windows using threshold rules, trace and log rules and Isolation Forest. |
| Incident identification | `backend/app/incident_detection.py` | Group related anomalies by traces, service identity and observed connections, then associate repeated windows with an open incident. |
| Dependency analysis | `backend/app/dependency_analysis.py` | NetworkX maps directed caller-to-dependency edges from outbound spans. |
| Agentic investigation | `backend/app/investigation.py`, `backend/app/pipeline.py` | Select tools from anomaly context and evidence availability. Keep bounded execution history and data gaps. |
| Root cause analysis | `backend/app/rca.py` | Rank underlying causes and competing explanations with explicit heuristic factors. |
| Evidence verification | `backend/app/evidence_verification.py` | Recheck evidence IDs, window, subject, value and graph edge. Metric claims are recomputed. |
| Reasoning and explanation | `backend/app/llm.py` | Produce a report and chat responses using verified evidence and explicit uncertainty. |
| Incident response | `backend/app/api.py`, `extension/` | Typed localhost APIs and VS Code sidebar and editor webviews for the operator. |

## Request and process boundaries

The backend occupies loopback port 8765 by default. It starts one worker process per testbed service on five contiguous loopback ports. Each child receives a per-supervisor request credential. The backend's state-changing routes require a separate local session credential. The extension host reads that credential on disk and sends requests on the webview's behalf.

Clients propagate a trace ID and the outgoing caller span ID over HTTP. A service records an inbound span and optional log tied to that trace, with outgoing spans parented to its inbound span. The parent of the next service's inbound span is the caller's outgoing span. The supervisor measures availability from real HTTP responses to health probes.

Raw records are in `raw.sqlite3`. Processed windows, incidents, tool execution history and reports are in `processed.sqlite3`. A separate local control file holds fault parameters and is read by testbed services. The evaluator alone reads the ground-truth manifest. Request records describe observed results and fields such as the SQLite connection error or an observed configuration reload.
