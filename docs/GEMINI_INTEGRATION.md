# Google Gemini Integration

AI Incident Commander supports Google Gemini as an explicit opt-in reasoning provider alongside the default deterministic **offline** reasoning engine and the optional OpenAI adapter.

## Configuration

The default mode is `AIC_REASONING=offline`. To enable Gemini, configure either an ignored local `.env` file at the repository root or process environment variables / VS Code settings:

```dotenv
AIC_REASONING=gemini
AIC_GEMINI_MODEL=gemini-3.5-flash-lite
GEMINI_API_KEY=<your-gemini-api-key>
```

- **Environment file loading:** `backend/app/env.py` (`load_local_env`) loads `.env` at backend startup (`backend/app/main.py`) without overriding non-empty process environment variables. `.env` is excluded from Git (`.gitignore`) and from VSIX extension packages (`extension/.vscodeignore`).
- **VS Code integration:** The dashboard includes a compact **AI reasoning provider** panel (`Reasoning mode`, `Gemini model`, `Apply`, `Configure Gemini key` via VS Code `SecretStorage`, `Clear key`, and `Test connection`). When `.env` configures Gemini and the VS Code settings are left at their defaults, the extension preserves the `.env` configuration.
- **Credential protection:** API keys are sent only in the `x-goog-api-key` HTTP header (never in URLs), redacted from errors/logs via `redact_secrets`, excluded from telemetry, webview payloads, and exported Markdown reports.

## Architecture and Grounding

Gemini operates strictly downstream of investigation and evidence verification:

```text
Telemetry Collection -> Preprocessing -> ML Anomaly Detection -> Incident Identification -> Agentic Investigation -> Root Cause Analysis -> Evidence Verification -> Gemini Reasoning -> VS Code Interface
```

1. **Bounded structured input:** `GeminiProvider` sends only sanitized observation summaries, candidate metadata, and vetted topic options to `POST /v1beta/models/{model}:generateContent` with `generationConfig.responseMimeType = "application/json"` and `responseSchema`. Raw application log text and operator chat questions are explicitly isolated as untrusted data.
2. **Verification & anti-hallucination:** The backend accepts only known option IDs from the vetted map and rejects unknown services, duplicate IDs, empty/safety-blocked responses, or invalid JSON. Deterministic Isolation Forest detection, NetworkX dependency graphs, root-cause rankings, and verified evidence records cannot be altered by Gemini.
3. **Reliability & fallback:** Invalid keys (`401`/`403`) and unsupported models (`404`) fail fast without retries. Transient rate limits (`429`), server errors (`5xx`), and timeouts (`8.0s` default) perform at most one bounded retry before falling back automatically to the offline deterministic engine. Fallback responses are labeled `offline` with `fallback_from="gemini"` and never presented as Gemini-generated.

## Measured Live Verification Results (December 13, 2026)

- **Model discovery (`GET /v1beta/models`):** `51` `generateContent`-capable models discovered. `gemini-3.8-flash` timed out (`>20s`), while **`gemini-3.5-flash-lite`** succeeded in `~653–1225 ms` on the free tier.
- **Live generation requests consumed in verification run:** `7` requests (out of 15-request session cap):
  1. `POST /provider/test` (`ok=true`): `653.3 ms`, `113` total tokens (`100` prompt / `13` candidates)
  2. Incident `43e9f4f224a84b9e9d7f671287f30a52` (`payment-database`) report (`mode=gemini`, top candidate `database`, score `24`, all claims `verified`): `832.8 ms`, `195` total tokens
  3. Chat `"What caused this incident?"` (`mode=gemini`, `9` citations): `930.9 ms`, `253` total tokens
  4. Chat `"Why did Payment Service fail?"` (`mode=gemini`, `9` citations): `902.0 ms`, `275` total tokens
  5. Chat `"How did the failure propagate?"` (`mode=gemini`, `3` citations): `902.3 ms`, `282` total tokens
  6. Chat `"What should I investigate next?"` (`mode=gemini`, `9` citations): `770.5 ms`, `254` total tokens
  7. Recovery check `"Has the system recovered?"` after `POST /testbed/restore` (`mode=gemini`): `739.2 ms`, `142` total tokens
- **Offline fallback check:** Simulated `ReadTimeout` returned `mode="offline"`, `fallback_from="gemini"`, and updated provider status to `unavailable` without leaking secrets.

## Limitations

- Gemini selects and orders vetted verified observations and answer topics rather than generating unconstrained prose, trading open-ended phrasing for strict prevention of fabricated measurements and unsupported evidence IDs.
- Free-tier rate limits and model latency depend on Google AI Studio availability; models with default extended thinking (such as `gemini-3.8-flash` during testing) may exceed the 8-second backend timeout and trigger offline fallback.
- Changing `.env` externally requires restarting the backend process so the new environment variables are loaded.
