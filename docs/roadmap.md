# Roadmap

| Increment | Objective |
| --- | --- |
| 1–4 | Infrastructure and baseline evaluation (completed) |
| 5A | Decision primitives and uncertainty (completed) |
| 5B | Thematic relevance clarification (completed) |
| 5C | Preliminary validation (completed) |
| 6A | Exclusion-oriented single-turn formulation (completed) |
| 6B | [Original SELECTION prompt archived and audited](prompt-strategy-audit.md). Candidate selection now falls under 8B. |
| 6C-PREP | [Scientific reproducibility and multi-SLR preparation](experiments/6c-prep.md) (completed offline) |
| 7A | Decision, confidence, and prefiltering stability (brought forward and completed) |
| 7B | Bounded concurrent execution engine (completed) |
| 7C | Execution efficiency and concurrency evaluation (completed) |
| 7D | Execution bottleneck diagnosis and optimization (completed) |
| 8A | [Dataset alignment and comparative evaluation preparation](experiments/8a-alignment.md) (audit complete) |
| 8B | [Finalize candidate Jev configurations on D1 and D2](experiments/8b-selection.md) (completed) |
| 8C | [Freeze the two Jev exclusion policies using D1 and D2](experiments/8c-exclusion-policy.md) (completed offline) |
| 9 | [Evaluate the frozen Jev policies on the 530-article curation corpus](../results/evaluation/8c-trustse-exclusion-policy/increment-9-execution-plan.md) and compare aggregate results with the two archived GPT-4-Turbo operating points |
| 10 | Comparative evaluation across additional SLRs with verified historical baselines and reference provenance |

The remaining study focuses on whether Jev can save more screening work at equivalent or lower evidence loss. The approved operational TRUSTSE benchmark has 530 complete-text articles, including 109 INCLUDE and 421 EXCLUDE references. Curation provenance and identical class totals support aggregate comparison with the historical archive. Historical article identity remains unverified, and article-level paired comparisons are outside scope. Report frozen-policy performance separately from retrospective sweeps and disclose development overlap. BEHAVE remains the approved additional candidate for provenance work under Increment 10.

## Completed implementation scope

- **Increment 1** provides credential-free dry runs, validated Noul and Choice calls, thresholds, and per-article CSV and JSON evidence. API errors produce failure records.
- **Increment 2** prepares article and human reference CSVs with stable IDs, validates exact coverage and protocol text, and supports selecting an article by ID.
- **Increment 3** persists the shared TRUSTSE sample, original and adapted COT prompts, and the E01 and E02 plans. It supports sequential execution, retry and resume, and paired CSV export. MockJev exercises the same workflow offline.
- **Increment 4** evaluates Noul and binary Choice against human screening labels and exports confidence-based abstentions, confusion, metrics, and paired disagreements offline.
- **Increment 5A** adds native categorical and confidence-based four-way Choice evaluation on the fixed TRUSTSE sample. It records abstention reasons, retention recall, and reference-stratified transitions between primitives.
- **Increment 5B** varies thematic relevance in two matched prompt pairs on the fixed TRUSTSE sample. Controlled prompt comparisons verify the stored request difference and compare screening effectiveness offline.
- **Increment 5C** validates four frozen Choice configurations on a disjoint TRUSTSE sample. Thresholds are selected from D1 before D2 inference, and reports distinguish preliminary validation from pooled development and validation evidence.
- **Increment 6A** tests an exclusion-oriented formulation against the original binary and four-way COT configurations. D1 and D2 both inform the development analysis. Exact observed tradeoffs compare Work Saved with evidence loss.
- **Increment 7A** measures native, probability, confidence, and operational stability over five repeated requests per article and configuration on D2. The original executions provide a separate temporal reference.
- **Increment 7B** runs independent requests with bounded concurrency, serialized persistence, graceful interruption, and session telemetry. Offline MockJev tests exercise the engine before live scalability evaluation.
- **Increment 7C** evaluates actual short-batch throughput and stability across five concurrency limits in three randomized TRUSTSE blocks. It records a heuristic concurrency recommendation and conditional benchmark projections.
- **Increment 7D** profiles SQLite commit overhead, groups durable writes, and verifies the result on matched offline workloads and two randomized live blocks. The live study supports concurrency 8 for short TRUSTSE runs and leaves sustained provider capacity open.

Live runs require explicit authorization. Increment 9 follows policy selection and freezing in 8C. Additional SLRs require their own provenance and comparability checks.
