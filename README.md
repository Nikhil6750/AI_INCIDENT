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

## Install in regular VS Code

Build the package on the target computer, or copy a built VSIX there after setting up a matching checkout.

```powershell
npm.cmd --prefix extension run package
code --profile Default --install-extension .local/ai-incident-commander-0.2.1.vsix
```

If `code` is unavailable on PATH, use **Extensions: Install from VSIX…** from the Command Palette in the intended VS Code profile. For a named profile via the CLI, add `--profile "Profile name"`. The extension ID is `nikhil6750.ai-incident-commander`. The VSIX contains the interface. The prepared repository supplies Python, the backend and the testbed.

1. Open the prepared repository in regular desktop VS Code. Click **AI Incident Commander** in the left Activity Bar. If the icon is hidden, check the Activity Bar context menu.
2. Click **Open investigation dashboard**. Opening the sidebar or dashboard starts the backend. The extension remembers the checkout for other windows in the profile.
3. If opened before the checkout has been discovered, click **Locate project** and select the repository folder. The **Project Path** user setting also accepts an absolute path.

For extension development, compile with `npm.cmd --prefix extension run compile` and press **F5** with the repository open. This opens the separate Extension Development Host. The regular installed extension opens directly from its Activity Bar icon.

For a separately launched backend, run the **Start Incident Commander backend** task or the following PowerShell command.

```powershell
.\.venv\Scripts\python.exe -m backend.app.main
```

The default backend address is `127.0.0.1:8765`. The five service ports are `8810–8814`. If a port is occupied, update **Backend Port** or **Testbed Base Port** and reconnect. Use matching CLI flags if starting manually.

## Demonstrate a failure

1. Click **Start testbed**. The backend starts five processes, trains on eight normal windows and runs a held-out normal batch.
2. Select **Payment database connectivity failure** and click **Run scenario**. Requests fail as SQLite attempts to open an unavailable ledger.
3. Follow the investigation stages. Open the root-cause investigation to inspect the verified database error. Select the Payment → Database arrow or a service node to inspect cited evidence.
4. Ask **Why did Payment Service fail?** in **Ask Incident Commander**, then click **Export Markdown**. The report opens in VS Code and is saved under `.local/reports`.
5. Click **Restore normal traffic** and check that all five services are healthy. Reopen the historical incident and ask **Has the system recovered?** to see citations from the latest live batch. Click **Stop** when finished.

[Presenter walkthrough](docs/DEMO_GUIDE.md)

## Included functionality

- FastAPI and Uvicorn run the control API. Five lightweight Python HTTP workers run Gateway, Order, Payment, Inventory and SQLite Database in separate processes.
- HTTPX sends real requests and health probes. Local instrumentation captures structured logs, spans, request timing and operational changes in raw SQLite storage.
- Pydantic validates telemetry, and Python computes counts, rates and inclusive p95 durations. NumPy and scikit-learn Isolation Forest support anomaly detection alongside deterministic checks.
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

This is a single-operator testbed with small, on-demand traffic batches. The default reasoning mode is **offline**. Explicit operator opt-in supports **Google Gemini** (`AIC_REASONING=gemini`, `AIC_GEMINI_MODEL`, `GEMINI_API_KEY`, verified with `gemini-3.5-flash-lite`) or OpenAI (`AIC_REASONING=openai`). See [Gemini integration](docs/GEMINI_INTEGRATION.md), [implementation notes](docs/IMPLEMENTATION.md), and [limitations](docs/LIMITATIONS.md). Credentials, `.env`, databases, project runtime logs and report exports stay under ignored local paths.
