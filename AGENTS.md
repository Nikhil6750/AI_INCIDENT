# AI Incident Commander development

Maintain the Python backend, dedicated local testbed and VS Code extension in this repository. See the [architecture](docs/ARCHITECTURE.md) and [demo guide](docs/DEMO_GUIDE.md).

- Keep fault control and evaluation expectations out of the telemetry, detection and investigation data contracts.
- Preserve loopback bindings and session credential enforcement. The testbed supervisor owns only processes it starts.
- Keep raw telemetry, derived incident snapshots, credentials and report exports in the ignored runtime directory.
- Run backend tests with `.\.venv\Scripts\python.exe -m pytest -q` and extension tests with `npm.cmd --prefix extension test`. Run the Extension Host test when modifying activation, commands or backend startup.
