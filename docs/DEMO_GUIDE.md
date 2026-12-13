# Guide demonstration

1. Open the repository in VS Code and press **F5**. In the Extension Development Host, click the AI Incident Commander Activity Bar icon and open the investigation dashboard.
2. Click **Start testbed**. Wait for the baseline batches and the first normal measurement. Show the five healthy services, real request p95 values and the directed graph.
3. Select **Payment database connectivity failure** and click **Run scenario**. Follow the eight investigation stage indicators.
4. Read the leading hypothesis. Expand the Database candidate and select the error log, availability probe, measured error rate and Payment → Database call evidence. Inspect why Payment, Order and Gateway are propagated symptoms.
5. Expand the distributed traces and evidence timeline. Show matching trace IDs and parent span IDs. Ask **Why did Payment Service fail?** and open a citation.
6. Click **Export Markdown**. Return to the dashboard tab, click **Restore normal traffic**, and show the normal measurements and historical incident. Click **Stop testbed**.

## Suggested narration

> First I’ll show normal checkout traffic across five real local HTTP services. I’ll then make the Payment database connection fail. We can follow the same trace from the SQLite error through Payment and Order to Gateway. The verifier checks each reported observation against its source record. The report identifies the database as the leading cause and lists the affected callers. After restoring the ledger connection, new requests succeed and the incident remains available for review.

If a port is already occupied, update the backend or testbed port settings and reload the Extension Development Host. Backend startup logs are under `.local/backend.log` and service startup logs are under `.local/testbed`.
