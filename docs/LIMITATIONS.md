# Prototype limitations

- Instrumentation uses a local record format. OpenTelemetry exporters, Prometheus scrapes and cloud or production ingest adapters are pending.
- Investigation operates on discrete checkout batches. Continuous collection, alert delivery, retention policies and long-running multi-user operation are outside the current design.
- The five-process topology is a controlled local fixture. The Database service wraps a real SQLite file. The dependency map contains edges observed during the selected window.
- Coarse request windows, p95 over small sample counts and machine-dependent process scheduling limit accuracy and timing stability.
- The final evaluation used three held-out normal windows. A longer negative-control run is needed to estimate false positives under variable host load.
- Ranking scores are heuristic. A verified observation can support several hypotheses. Partial traces or missing logs can result in an insufficient-evidence report.
- The optional OpenAI adapter was exercised with test doubles. Live provider authentication, latency and billing were untested. Offline chat supports incident topics including cause, timing, impact, propagation, evidence and next checks.
- The VSIX contains the extension. The backend and Python environment come from the prepared repository. A different VS Code profile needs its own installation.
- Recovery answers reflect the most recent measured traffic window. Start or restore the testbed to collect another batch after a process or window restart.
