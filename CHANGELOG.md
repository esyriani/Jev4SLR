# Changelog

## Unreleased

- Added labeled dataset validation and single-article lookup from a CSV.
- Added a read-only exporter for article text and human screening decisions from a PromptSR SQLite copy.
- Added article CSV fingerprints to screening records and prepared the TRUSTSE dataset for later evaluation.
- Added diagnostic sampling from screening-stage or final human decisions, alongside confusion-outcome sampling.
- Added persistent sample membership, versioned prompt snapshots, resumable SQLite experiments, and paired prediction exports.
- Added an in-process MockJev transport with Noul and four-way Choice for offline experiments.
- Added offline effectiveness evaluation with confidence abstention, native MAYBE handling, and paired CSVs.

## 0.1.0

- Added the single-article CLI for Jev Noul and binary Choice via OpenRouter.
- Added dry runs, response validation, threshold decisions, and per-attempt CSV and JSON evidence.
- Added the example SCCPS protocol, synthetic smoke cases, and offline automated tests.
- Live verification is pending explicit authorization and available OpenRouter credentials.
