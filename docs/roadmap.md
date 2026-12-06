# Roadmap

1. Technical proof of concept.
2. Dataset and protocol management.
3. Experiment execution engine.
4. Screening evaluation against human references.
5. Prompt and primitive experimentation.
6. Criterion-level task decomposition.
7. Stability and execution efficiency.
8. Probability calibration and screening policies.
9. Prototype consolidation and benchmark readiness.

## Completed implementation scope

- **Increment 1** provides credential-free dry runs, validated Noul and Choice calls, thresholds, and per-article CSV and JSON evidence. API errors produce failure records.
- **Increment 2** prepares article and human reference CSVs with stable IDs, validates exact coverage and protocol text, and supports selecting an article by ID.
- **Increment 3** persists the shared TRUSTSE sample, original and adapted COT prompts, and the E01 and E02 plans. It supports sequential execution, retry and resume, and paired CSV export. MockJev exercises the same workflow offline.
- **Increment 4** evaluates Noul and binary Choice against human screening labels and exports confidence-based abstentions, confusion, metrics, and paired disagreements offline.
- **Increment 5A** adds native categorical and confidence-based four-way Choice evaluation on the fixed TRUSTSE sample. It records abstention reasons, retention recall, and reference-stratified transitions between primitives.

Live runs require explicit authorization. The 19-review benchmark is reserved for the subsequent empirical study.
