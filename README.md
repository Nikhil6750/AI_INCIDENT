# AI Incident Commander

AI Incident Commander investigates failures in a local distributed checkout application. It measures requests, detects anomalies, traces effects upstream and ranks possible causes. The VS Code dashboard presents each hypothesis with verified observations, competing evidence and diagnostic next checks.

```mermaid
flowchart TD
    A[Distributed checkout application] --> B[Telemetry collection]
    B --> C[Data acquisition and preprocessing]
    C --> D[Anomaly detection]
    D --> E[Incident identification]
    E --> F[Agentic investigation]
    F --> G[Root cause analysis]
    G --> H[Evidence verification]
    H --> I[Reasoning and explanation]
    I --> J[VS Code incident response]
    J --> K[DevOps engineer or system administrator]
    C --> L[Observed dependency graph]
    L --> F
    L --> H
```

## Setup on Windows

Install Python 3.10 or newer, Node.js 22 or newer and desktop VS Code 1.93 or newer. Run this setup command from the repository root in PowerShell.

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\setup.ps1
```

The script creates `.venv`, installs Python and Node dependencies, compiles the extension and prepares `.local`. Initial dependency installation needs internet access. The testbed, analysis, dashboard and chatbot can then run offline.

## Open the application

1. Open the repository folder in VS Code and press **F5**. Select **AI Incident Commander** if prompted.
2. In the **Extension Development Host**, click **AI Incident Commander** in the Activity Bar. The sidebar starts the local backend or connects to an instance already running.
3. Click **Open investigation dashboard** for the editor-area view. The Command Palette also offers **AI Incident Commander: Open Investigation Dashboard**.

For a separately launched backend, run the **Start Incident Commander backend** task or the following PowerShell command.

```powershell
.\.venv\Scripts\python.exe -m backend.app.main
```

The default backend address is `127.0.0.1:8765`. The five service ports are `8810–8814`. If a port is occupied, update the VS Code settings **Backend Port** and **Testbed Base Port**, reload the extension host and use matching CLI flags if starting manually. If installing a VSIX, open the repository folder or set **Project Path** to the checkout.

## Demonstrate a failure

1. Click **Start testbed**. The backend starts five processes, trains on eight normal windows and runs a held-out normal batch.
2. Select **Payment database connectivity failure** and click **Run scenario**. Requests fail as SQLite attempts to open an unavailable ledger.
3. Follow the investigation stages. Open the root-cause report, inspect the verified database error and select a dependency edge's evidence through its service node.
4. Ask **Why did Payment Service fail?** in **Ask Incident Commander**, then click **Export Markdown**. The report opens in VS Code and is saved under `.local/reports`.
5. Click **Restore normal traffic** and check that all five services are healthy. The incident remains in history. Click **Stop testbed** when finished.

[Presenter walkthrough](docs/DEMO_GUIDE.md)

## Included functionality

- FastAPI and Uvicorn run the control API and the Gateway, Order, Payment, Inventory and SQLite Database services.
- HTTPX sends real requests and health probes. Local instrumentation captures structured logs, spans, request timing and operational changes in raw SQLite storage.
- Pydantic, Pandas and NumPy validate and aggregate telemetry. Scikit-learn Isolation Forest and deterministic checks detect abnormal windows.
- NetworkX builds a directed graph from outgoing spans. The investigation manager selects bounded tools and stores their execution history.
- The evidence verifier checks the claim's subject, time, observed value and graph relationship. The deterministic explanation and offline chatbot use verified findings.
- The TypeScript extension renders native-themed webviews, controls the testbed and exports reports.

## Verification and packaging

```powershell
.\.venv\Scripts\python.exe -m pytest -q
npm.cmd --prefix extension test
npm.cmd --prefix extension run test:host
.\.venv\Scripts\python.exe -m experiments.evaluate --repeats 3
npm.cmd --prefix extension run package
```

The host test uses a local VS Code installation when found, or the test runner downloads a compatible build. Set `AIC_VSCODE_EXECUTABLE` to an explicit executable if needed. The evaluator writes measured JSON and Markdown under `.local/evaluation`. Packaging writes the VSIX under `.local`.

## Scope and runtime files

This is a single-operator testbed with small, on-demand traffic batches. The default reasoning mode is **offline**. An optional OpenAI adapter can select and order supported statements with explicit operator opt-in. See the [implementation notes](docs/IMPLEMENTATION.md) and [limitations](docs/LIMITATIONS.md). Credentials, databases, project runtime logs and report exports stay under ignored local paths.
