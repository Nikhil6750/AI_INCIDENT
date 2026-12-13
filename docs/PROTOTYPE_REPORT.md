# Prototype report

AI Incident Commander runs controlled failures through a real checkout system and connects service telemetry to an evidence-grounded investigation. The operator can run the testbed, inspect telemetry and reports, ask questions and export a local Markdown incident report from VS Code.

## Contribution

The verifier checks more than whether an evidence ID exists. It validates the record's time window, service attribution and reported field. It recomputes metric claims from inbound spans and checks dependency claims against observed caller spans. Root-cause hypotheses remain separate from the observations supporting them.

## Experimental design

Normal windows train the threshold baseline and Isolation Forest. Every evaluation session then runs separate normal and fault windows against a fresh testbed. The evaluator resolves expected service labels from an independent manifest after analysis receives telemetry. Confidence is limited by the small local fixture, shared scenario topology and controlled fault types.

See the [evaluation](EVALUATION.md), [milestone ledger](../PROGRESS.md), [implementation](IMPLEMENTATION.md) and [demo guide](DEMO_GUIDE.md).
