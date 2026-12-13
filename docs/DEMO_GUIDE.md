# Guide demonstration

Allow three to five minutes. Install the VSIX and prepare the checkout before presenting.

1. Open regular VS Code and click the installed **AI Incident Commander** Activity Bar icon. Open the investigation dashboard.
2. Check the **AI reasoning provider** panel: verify the current mode (`Google Gemini` with `gemini-3.5-flash-lite` from `.env`, or `Offline`) and optionally click **Test connection** to confirm live Gemini connectivity.
3. Click **Start testbed**. Wait for the baseline batches and the first normal measurement. Show the five healthy services, real request p95 values and the directed graph.
4. Select **Payment database connectivity failure** and click **Run scenario**. Follow the eight investigation stage indicators.
5. Read the leading hypothesis and confirm the reasoning pill (`Gemini reasoning · gemini-3.5-flash-lite` or `Offline reasoning`). Select the red Database node and the Payment → Database arrow. Expand the Database candidate for verified error logs, availability probes and request metrics. Point out the affected Payment, Order and Gateway services.
6. Expand the distributed traces and evidence timeline. Show matching trace IDs and parent span IDs. Ask **Why did Payment Service fail?** and open a citation.
7. Click **Export Markdown**. Return to the dashboard tab, click **Restore normal traffic**, and show healthy services. Select the historical incident and ask **Has the system recovered?** Click **Stop**.

## Suggested narration

> This is a regular installed VS Code extension. Starting the testbed sends real checkout traffic across five local services and trains a normal baseline. After I inject the database fault, thresholds and Isolation Forest examine a fresh batch. The investigation follows failed dependency calls upstream and ranks the database as the probable source. The verifier checks the cited log, metric and trace observations against their source records. The offline assistant can answer with those citations. I’ll export the report, restore traffic and confirm recovery using a newer batch.

If a port is already occupied, update the backend or testbed port settings in VS Code. Use **AI Incident Commander: Connect or Start Local Backend** after changing the backend port. For a testbed port conflict, use a free five-port range outside the backend port, then start the testbed again. Backend startup logs are under `.local/backend.log` and worker logs are under `.local/testbed`.
