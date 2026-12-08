# 6C-PREP completion report

This offline increment followed the 7D execution review. It prepares evidence and reusable study procedures for Increment 6C. The archived experiments, accepted predictions, requests, prompts, reference labels, thresholds, and policies remain available under their original identities.

## 1. Complete the 7D review

Synchronous per-attempt commits on the study volume accounted for most of the controlled baseline session. The archived 7D optimization grouped durable registrations and writes. In the 1,000-article uniform MockJev run at concurrency 16, throughput rose from 7.47 to 42.63 articles/s and steady HTTP utilization from 7.1% to 40.6%. Storage sensitivity and the UTC-versus-monotonic overlap discrepancy are documented separately. The study supports concurrency 8 for comparable short runs. Sustained live capacity remains unmeasured. 7D optimization evidence (`results/evaluation/trustse-cot-openrouter-7d/optimization-summary.md`) · Profiling and timing reconciliation (`results/evaluation/trustse-cot-openrouter-7d/profiling-report.md`)

The coordinator now collects finished futures before starting another registration group. Progress counts outstanding work and the telemetry separately measures HTTP intervals. Response commit UTC timestamps are captured at the measured commit boundary. The regression in `test_concurrent_execution.py` stops the coordinator strictly after durable registration and before dispatch. Resume charges those registered attempts to the original budget. The group bounds that exposure to the configured concurrency. Changes are in `experiments.py` and `execution_log.py`. Archived measurements describe the archived runner.

## 2. Freeze references and identify datasets

Mutable research rows could previously change the effective references for an existing prediction. `reference_snapshots.py`, `experiment_db.py`, `evaluation_reports.py`, `cli.py`, and the sampler now bind new samples to reference snapshots in their registration transaction. A new experiment on an older sample gets its own binding. Sampling may use the final decision for stratification. The existing default evaluation still uses the screening reference. A different reference column is an explicit reevaluation. The recorded stage defaults to `unverified` until supported by source evidence.

The historical audit recovered the screening labels for **75 of 75 archived OpenRouter experiments**. Each capture checks the ordered sample IDs and exact archived screening labels against the saved reference hash. It checks other archived evidence hashes when present. Original inference text comes from accepted request state. Historical snapshots leave unverified alternate labels and untransmitted BibTeX unset. Their logical fingerprint is explicitly scoped to the verified sample. It cannot establish the historical research corpus or the human screening stage. The legacy `evaluate` path labels an unfrozen current-reference join as `legacy_current_unverified`. Strict reproduction requires original verified evidence. Historical verification ledger (`results/evaluation/6c-prep/historical-reference-audit-v1.csv`)

| SHA-256 field or record | Evidence it identifies |
| --- | --- |
| `dataset_sha256` | Versioned logical membership, exact text and BibTeX, raw labels, and eligibility rules. Execution writes leave it stable. |
| `snapshot_sha256` | The captured ordered references and content fingerprints, label mapping, column, stated stage, rules, and provenance. |
| `sample_membership_sha256` | The sample article IDs in their persisted order. |
| `prompt_sha256` | Exact registered adapted instructions. |
| `protocol_sha256` | Structured instructions, primitive, ordered native definitions and optional parent. |
| `request_sha256` | The exact effective request bytes for the article. |
| `experiment_input_sha256` | Frozen plan configuration and ordered request hashes. Newly configured protocols include their protocol fingerprint. |
| `predictions_sha256` | Selected attempt evidence. Accepted successes take precedence over subsequent failures. |
| `evaluation_sha256` | Selected evidence, reference identity, evaluator version, and evaluation policy. |

The physical database hash remains supplemental provenance. Older hash definitions and plan associations retain their original meaning.

### Reference commands

From the repository root, use a fresh output path for each command.

~~~powershell
python -m jev_screening capture-reference --experiment Jev-Binary --artifact path/to/archived/articles.csv --references-sha256 SAVED_REFERENCE_SHA256 --output results/Jev-Binary-original.json
python -m jev_screening reproduce --experiment Jev-Binary --reference-snapshot results/evaluation/6c-prep/verified-references-v1/Jev-Binary.json --output results/Jev-Binary-reproduction
python -m jev_screening capture-reference --dataset TRUSTSE --basis final --output results/trustse-final.json
python -m jev_screening reevaluate --experiment Jev-Binary --reference-snapshot results/trustse-final.json --output results/Jev-Binary-final-reference-review
~~~

For new experiments with frozen references, `reproduce` can use the stored binding directly. For a historical experiment, supply its independently verified archived snapshot. `--stage` and `--dataset-version` can describe documented provenance for a new dataset snapshot. Reevaluation checks membership, accepted request content, and frozen original article content when available. It writes separate reports and preserves the original evidence. These example commands illustrate the operations. The alternate TRUSTSE reference was only exercised with synthetic data in regression tests.

## 3. Review schema evolution

The existing transactional sample metadata record holds the bindings and their version. The registered prompt row points to a verified protocol archive. Both choices avoid rewriting the research database or existing evidence. The exact-shape initialization policy in `AGENTS.md` still applies. Versioned snapshot and protocol readers reject unsupported versions. A future schema change would require an approved conversion and integrity plan. The compatible request replay used a separate SQLite backup and passed an integrity check.

## 4. Add corpus metrics and standardize agreement

`evaluation_reports.py` adds operational metrics keyed to expected article membership and counts exclusions without a reference separately. Failed, pending, missing, and invalid predictions retain the article. The reference-based metrics and their UK treatment are preserved. `stability.py` and `report_policy_stability.py` distinguish native, directional, evaluator, and operational agreement. Tests cover incomplete runs, ties, cutoff equality, and an evaluation whose references have changed. [Metric and agreement definitions](../evaluation-methodology.md)

The independently versioned 7A exports evaluate 60 articles under each policy using the saved repetitions. The original 7A report had projected native categories for its screening-agreement column. These exports use actual evaluator decisions. Native policy report (`results/evaluation/6c-prep/7a-policy-native-v2/summary.csv`) · Frozen policy report (`results/evaluation/6c-prep/7a-policy-frozen-v2/summary.csv`)

## 5. Inventory the available SLRs

The read-only `audit_datasets.py` census verified release content for 45,064 records across all 32 SLRs. It reports the publication mapping, reference-label counts, duplicate metadata, text completeness, eligibility, prompt evidence, and historical population differences. Eighteen datasets have zero supported records under the application's exact label mapping. Any broader label or eligibility policy requires a separate decision. TRUSTSE's historical 530, imported 451, and eligible 430 are distinct populations. [Inventory and candidate decisions](../provenance/srbench-inventory.md) · [TRUSTSE provenance](../trustse-provenance-audit.md)

BEHAVE is the sole approved candidate. It has 444 eligible records and 19.5% stored inclusion prevalence. The author workbooks contain at least one matching title and abstract marked included by the authors and excluded in SQLite. The reference stage and Jev protocol still need verification before inference. ESM_2 is a deferred smaller option with 89 eligible records. Neither was sampled during preparation. [BEHAVE workbook reconciliation](../provenance/srbench-inventory.md#behave-reference-stage)

## 6. Generalize study helpers and protocol registration

Dataset-specific scripts previously depended on each other's private helpers. Shared provenance, repeat planning, concurrency, analysis, stability, and reporting now live in `study_provenance.py`, `repeated_inference.py`, `concurrency_study.py`, `screening_analysis.py`, `operating_points.py`, `stability.py`, and `repetition_reports.py`. Existing study commands retain their manifests, defaults, and legacy exports.

`register-prompt --configuration PATH` optionally registers version-1 JSON with `instructions`, `primitive`, `outcomes`, and optional `parent`. Each outcome contains an `identifier` and `description`. Array order is request order. Instructions must match the adapted text and the native identifiers must match the existing primitive. The parent, when present, names a registered protocol for the same dataset. The hash-checked archive directory `<database filename>.jev-protocols` belongs with the SQLite backup. The manifest supplies request definitions independently of model execution settings and evaluation policy.

The compatibility check matched **330 request bodies byte for byte** across 11 archived development configurations, including the BibTeX variant. Frozen historical fingerprints verified. MockJev tests exercise reordered supported outcomes and archive tamper detection. This increment registered no new experimental variant. Request compatibility ledger (`results/evaluation/6c-prep/protocol-compatibility.csv`)

## 7. Profile and optimize offline analysis

Three repeated synthetic runs used the same fixed 10,000 articles, seed, and two-decimal scores. Ranking uses sorted score groups and exact half-credit ties. Operating-point evaluation updates ordered exclusion events at exact rational boundaries. The exhaustive algorithm remains a regression oracle for exclusion sets, undefined metrics, inclusive cutoffs, and Pareto outputs.

| Measurement | Median before | Median after | Speedup |
| --- | ---: | ---: | ---: |
| Ranking diagnostics | 1.6642 s | 0.00943 s | 177× |
| Exact operating points and Pareto selection | 0.7052 s | 0.0628 s | 11.2× |

These are offline analysis timings on the study host. Memory for exported exclusion sets still depends on the number and sizes of the sets. Baseline measurements (`results/evaluation/6c-prep/offline-analysis-before.json`) · Optimized measurements (`results/evaluation/6c-prep/offline-analysis-after.json`)

## 8. Consolidate documentation and verify compatibility

Stable implementation rationale remains in [design decisions](../design-decisions.md). [Evaluation methodology](../evaluation-methodology.md) defines metrics and policy. [Experimental protocol](../experimental-protocol.md) records the study controls. [Architecture](../architecture.md), the [roadmap](../roadmap.md), and the repository README link the workflows.

The pre-change suite passed 257 tests. The final full suite passed **268 tests**, using MockJev and synthetic HTTP fixtures behind a network-rejecting test guard. Archived 5C, 6A, 7A, 7C, and 7D workflows were replayed offline. Across 16 selected report files, the only changed shared field was the 5C evaluator version label, from 4 to 5. Legacy metric and decision values matched. JUnit results (`results/evaluation/6c-prep/automated-tests.xml`) · Historical report replay (`results/evaluation/6c-prep/historical-replay-audit.csv`)

The infrastructure is ready to prepare a BEHAVE study once its reference stage and protocol are verified. A second SLR, further eligibility changes, and a full benchmark require separate research decisions. Increment 6B was awaiting the original TRUSTSE SELECTION prompt at the close of 6C-PREP. The researcher later supplied it. [Prompt source audit](../prompt-strategy-audit.md)
