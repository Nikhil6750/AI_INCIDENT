# Prototype completion

**98% verified weighted completion** against the implementation brief. v0.2.1 has automated coverage of the offline workflow. The VS Code CLI confirmed v0.2.1 installation in the regular Default profile. Interactive verification of this build is pending.

| Milestone | Available | Verified | Evidence |
| --- | ---: | ---: | --- |
| Repository and setup | 5 | 5 | Independent Git repository, Windows setup, development launch configuration and CLI-verified Default-profile installation. |
| Distributed application and faults | 10 | 10 | Five HTTP processes, five controlled faults, normal negative control and recovery. |
| Telemetry collection | 10 | 10 | Actual application logs, spans, timings, probes, dependency calls and operational change events. |
| Preprocessing | 5 | 5 | Schema validation, UTC timestamps, deduplication, windowing, correlation and missing data tests. |
| Anomaly detection | 10 | 10 | Thresholds, rules and trained Isolation Forest checked with held-out measurements. |
| Incident identification | 5 | 5 | Correlation, repeated-window association, persistence and lifecycle transitions. |
| Dependency analysis | 5 | 5 | NetworkX graph and observed upstream propagation. |
| Investigation orchestration | 10 | 10 | Context-selected tools, bounded execution, partial-data handling and recorded progress. |
| Root-cause analysis | 10 | 10 | Ranked causes, impact, downstream penalties and insufficient-evidence paths. |
| Evidence verification | 5 | 5 | Verifies source IDs, observed value, subject, time, metric population and graph edge. |
| Reasoning and chatbot | 5 | 4 | Offline reporting and question answering verified. Optional external adapter exercised with test doubles. |
| Backend and VS Code interface | 10 | 10 | Live backend, dashboard, investigation, evidence clicks, history, chat, export and restore. |
| Testing, evaluation and documentation | 10 | 9 | Backend and extension suites, a real-backend Extension Host action test and three independent evaluation sessions. Desktop and F5 walkthroughs for this package are pending. |
| **Total** | **100** | **98** | |

The [demonstration guide](docs/DEMO_GUIDE.md) gives the presentation sequence. The [evaluation report](docs/EVALUATION.md) records the measured sample and its limitations.
