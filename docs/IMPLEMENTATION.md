# Implementation notes

## Telemetry and features

The testbed measures inbound request latency and HTTP outcomes, outbound dependency calls, structured informational and error logs, health probe outcomes, worker startup deployment events and configuration reload events. The pipeline groups actual inbound spans to calculate counts, failures, request rate, error rate and p95 duration. It aligns chart windows in one-second buckets and retains complete span IDs and parent relationships. Services that lack observations surface data quality notices. A successful independent health probe can establish availability when a service received no checkout requests.

Training uses eight normal batches per service after a warm-up. Detection applies a configurable-in-code p95 threshold of the larger of 2.5 times the training median and the median plus 140 ms. Error rate compares against the larger of 15% and training median plus 10 percentage points. Trace and log rules flag failures, timeouts, missing availability and slow spans. A seeded Isolation Forest uses p95 latency, error rate and request rate. In a batch with multiple requests, latency-only detection needs at least two supporting slow requests. The dashboard identifies each detection method.

An Isolation Forest outlier strengthens an incident when a threshold, health, trace or log observation corroborates it. An isolated model outlier stays in the anomaly count. Repeated windows with the same local error are associated with the original incident even if upstream symptoms vary.

## Fault behaviors

| Scenario | Actual testbed effect |
| --- | --- |
| Normal | Enables the SQLite ledger, checkout currency and inventory reservations. |
| Payment latency | Adds 300 ms of processing time inside Payment. |
| Payment database | Database tries to open the unavailable local ledger using SQLite read/write mode. Payment receives an HTTP failure which propagates to Order and Gateway. |
| Inventory unavailable | Inventory rejects reservation requests and its availability probe reports HTTP 503. |
| Cascade | Payment takes 900 ms before calling Database. Order's 600 ms request deadline expires and Gateway receives an upstream failure. |
| Configuration regression | Reloads Order configuration with an empty currency value, which fails checkout validation. |

## Ranking heuristic

| Points | Observation |
| --- | --- |
| +2 | The candidate has a critical anomaly. |
| +5 | A local failed request has no observed failed outgoing call in the same trace. |
| +2 | That local failure was recorded before its caller recorded the failed dependency call. |
| +7 | A service emitted a specific local error. |
| +5 | An independent availability probe failed. |
| +4 | p95 latency crossed the service threshold. |
| +5 | A slow request spent at least 130 ms outside the union of observed downstream call intervals. |
| +3 | A caller recorded a failed dependency call to the candidate. |
| +4 | An upstream request timed out while the candidate showed elevated local latency. |
| −8 | A failed outgoing dependency call supports a propagated symptom explanation. |
| +4 | A recorded local configuration change preceded a local failed request. |

The leading explanation requires a minimum score of six, verified direct evidence and successful verification of all its structured claims. Ranking points express heuristic support. Impact counts correlated traces and affected upstream nodes in the observed batch. Candidates can remain visible as uncertain alternatives.

## Optional reasoning providers

The default report and chatbot use a deterministic offline generator. The backend loads an ignored `.env` file at startup without overriding non-empty process environment variables.

- **Google Gemini:** Set `AIC_REASONING=gemini`, `AIC_GEMINI_MODEL` (for example `gemini-3.5-flash-lite`), and `GEMINI_API_KEY` in `.env` or via VS Code `SecretStorage` (**Configure Gemini API Key**). `GeminiProvider` uses the Gemini v1beta REST API (`x-goog-api-key` header, `responseMimeType: "application/json"`, `responseSchema`), treats application logs and operator chat questions as untrusted data, rejects unknown option IDs or unverified services, and falls back to offline reasoning on timeout, invalid key, quota exhaustion, or invalid output. See [Gemini integration](GEMINI_INTEGRATION.md).
- **OpenAI:** Set `AIC_REASONING=openai`, `AIC_OPENAI_MODEL` to an approved model, and `OPENAI_API_KEY` in the process environment. [OpenAI Responses API](https://developers.openai.com/api/reference/resources/responses/methods/create)

The adapters receive bounded categories, sanitized measurements, and vetted answer topics. They select and order vetted option IDs while the backend produces displayed wording strictly from verified observations. Invalid output, HTTP errors, and timeouts automatically fall back to the offline engine and mark the response with `fallback_from` rather than presenting fallback output as LLM-generated. `POST /provider/test` performs a genuine connectivity and structured-output check.

## Installed extension

The extension ID is `nikhil6750.ai-incident-commander`. The manifest contributes the Activity Bar container and webview. Opening the sidebar or dashboard resolves the project from the explicit setting, open workspace, development checkout or last valid saved location. **Locate project** lets the operator update the profile's saved path. The extension uses an explicit virtual-environment Python path and checks the loopback backend's checkout fingerprint. Concurrent connection attempts in a window share startup, and the backend's reserved socket prevents two servers from binding the configured port.

Offline chat separates observed anomalies and probable causes. Recovery answers require a newer window with measured checkout results and service health probes. When the window is missing or still degraded the answer marks recovery as unverified.

## Service startup and readiness

Each testbed worker uses the repository's virtual-environment Python and binds to its assigned loopback port. Workers write their bind and listen phases to `.local/testbed`. Startup verifies all five workers via independent authenticated HTTP probes. Port ownership, an early process exit, an identity mismatch and a failed readiness probe produce distinct errors. The supervisor stops only the workers it started.

The Extension Host and the supervisor signal their children through an owned stdin pipe. Windows uses nonblocking pipe inspection so that waiting for the parent cannot stall native NumPy initialization. Closing the owning pipe shuts down the process.

The control API and telemetry aggregation can run before NumPy or scikit-learn load. Inclusive p95 interpolation uses the Python standard library. Baseline training accepts eight complete normal checkout batches with successful probes, and the API reports acquisition and model-training progress separately. Latency-related degradation uses the same trained threshold as incident detection. Current health and recovery use windows collected by the current testbed, while incident history retains the original evidence windows.
