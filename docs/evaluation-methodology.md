# Evaluation methodology

## Offline effectiveness evaluation

The evaluator joins accepted predictions with the frozen references associated with the experiment. A legacy report without verified references identifies the current research labels as unverified. Noul and binary Choice use `p >= 0.5` and `abs(2p - 1)`, where `p` is the native inclusion probability. A margin strictly below the cutoff yields UK.

E03 uses the existing native Choice criteria below. The exact strings and all four probabilities are stored with every request and response. The plan fingerprint includes the request bytes through their ordered hashes.

| Native category | Exact definition |
| --- | --- |
| INCLUDE | Retain the article for full-text screening under the protocol. |
| MAYBE_INCLUDE | The title and abstract favor retaining the article, with substantial uncertainty. |
| MAYBE_EXCLUDE | The title and abstract favor excluding the article, with substantial uncertainty. |
| EXCLUDE | Exclude the article at title and abstract screening under the protocol. |

Both MAYBE labels express semantic uncertainty and map to UK under both policies. The native categorical policy preserves definite labels even when their probability is below 0.5. The confidence-based categorical policy additionally sends definite decisions below the cutoff to UK. Equality at the cutoff is accepted. Zero reproduces native categorical screening. Confidence in a MAYBE label measures how strongly the distribution favors that uncertainty category.

Four-way confidence is `(p_max - 0.25) / 0.75`. The general formula `(p_max - 1/K) / (1 - 1/K)` reduces to the binary margin for a normalized two-option distribution. Four-way cutoff and discrepancy comparisons use exact ratios. The evaluator requires the native category to be among the maximum-probability categories and preserves it on ties. Nearest-hundredth rounding preserves the order or creates ties. It allows the sum to differ from one by up to `K * 0.005` for independently rounded values.

Under nearest-hundredth rounding, the propagated confidence error is at most `0.005 / (1 - 1/K)` from the reported probability plus `0.005` from reported confidence. The resulting limits are `0.015` for two options and `7/600` (about `0.011667`) for four. Larger gaps trigger diagnostic warnings. Reports preserve both confidence values and the gap. The warning leaves the screening decision intact.

UK reasons distinguish native MAYBE_INCLUDE and MAYBE_EXCLUDE from low-confidence INCLUDE and EXCLUDE. Native MAYBE takes precedence. Each reason has a human INCLUDE and EXCLUDE count. The reason counts sum to `UK_POS` and `UK_NEG`. Failed, pending, invalid, and unreferenced rows have no confusion outcome. `N_expected = N + N_unevaluated` counts each article once. `N_missing_reference` can overlap with other unevaluated counts.

| Measure | Formula |
| --- | --- |
| MCC | `(TP*TN - FP*FN) / sqrt((TP+FP)(TP+FN)(TN+FP)(TN+FN))` |
| Precision | `TP / (TP+FP)` |
| Recall | `TP / (TP+FN)` |
| Specificity | `TN / (TN+FP)` |
| Balanced accuracy | `(recall + specificity) / 2` |
| NPV | `TN / (TN+FN)` |
| Workload | `(TP+FP+UK) / N` |
| Abstention rate | `UK / N` |
| Coverage | `(TP+TN+FP+FN) / N` |
| Retention recall | `(TP+UK_POS) / (TP+FN+UK_POS)` |
| Negative exclusion rate | `TN / (TN+FP+UK_NEG)` |
| Workload reduction | `1 - workload` |

`N` is the sum of the human INCLUDE and EXCLUDE counts among evaluated articles. The six binary effectiveness metrics use only classified articles. Retention recall measures how many evaluated human INCLUDE articles are included or routed for further assessment. Read it with workload and coverage. A zero denominator yields an undefined metric. Balanced accuracy requires defined recall and specificity.

Evaluation CSVs record the exact SQLite reference label, its mapped classification value, the column used, and the shared SHA-256 of the article-ID-to-raw-label mapping. The report fingerprints the selected attempt records separately from their total attempt counts. Paired reports match backend, article IDs, prompt, model, and reference snapshot. Known differing returned builds block paired interpretation. The common screening outcome space is INCLUDE, EXCLUDE, and UK. Transition matrices split by human reference, and binary agreement is undefined for four-way Choice. Confidence diagnostics group values by reference, confusion outcome, and four-way native category.

Controlled prompt comparisons require the same backend, model version and returned build, sample, reference snapshot, evaluation policy, and saved execution settings. Every accepted request must match apart from the exact registered instructions. This verifies article contents, native criterion text and ordering, and provider settings. The comparison exports the two prompt fingerprints and unified diff. E04 against E05 is descriptive because both decision representation and final instructions differ.

## Prefiltering and corpus workload

| Added field | Definition |
| --- | --- |
| Work Saved | `(TN+FN) / N`, numerically equivalent to `1 - workload` |
| Prefiltering evidence loss | `FN / (TP+FN+UK_POS)` |
| Classification loss | `FN / (TP+FN)` |
| Correctly excluded fraction | `TN / N` |
| Exclusion error rate | `FN / (TN+FN)` |
| Human validation fraction | `(TP+FP) / N` |
| Human screening fraction | `UK / N` |

`N` is the evaluated population. Work Saved measures the fraction of articles automatically removed, including false negatives. Retention recall is the complement of prefiltering loss. NPV alone cannot establish prefiltering safety. Interpret it alongside evidence loss, absolute FN, and negative exclusion rate. MCC remains the principal conventional classification metric. Evaluation export version 5 adds fields while preserving previous calculations and compatibility with the version 4 frozen Increment 5C operating points.

Corpus measures use the number of articles the experiment was expected to screen. For a sampled experiment, that denominator is the sample size. An eligible corpus experiment uses its full planned membership.

| Measure | Formula or definition |
| --- | --- |
| Corpus Work Saved | Automatic exclusions from valid predictions divided by `N_expected` |
| Corpus workload | One minus corpus Work Saved |
| Execution coverage | Articles with valid predictions divided by `N_expected` |
| Retained without a valid prediction | `N_expected - N_valid_predictions` |

A failed, pending, missing, or invalid prediction retains the article for human review. It contributes neither an automatic exclusion nor a confusion-category UK. A valid exclusion without a reference contributes to corpus Work Saved and is counted separately. Its correctness is unavailable. With complete references, the automatic exclusion count equals `TN + FN`.

## Exclusion-only policy

The existing zero-cutoff outcome determines eligibility to exclude. A definite EXCLUDE qualifies for removal if its score equals or exceeds the exact threshold. Below-threshold EXCLUDE and both native MAYBE outcomes become UK. Definite INCLUDE goes to human validation at every exclusion score threshold. At equivalent exclusion gates, this routing can change conventional classification metrics and coverage while preserving automatic exclusions, Work Saved, and evidence loss.

Unprocessed articles are retained for human screening and reported separately from UK. Corpus Work Saved uses expected membership. Corpus evidence loss uses all known reference INCLUDE labels, including retained execution failures. The conventional evaluation still uses valid predictions with reference labels.

## Ranking diagnostics

The ranking diagnostics use AUROC with half credit for tied positive–negative pairs and noninterpolated average precision at distinct score thresholds. Brier score is reported for binary P(INCLUDE). Legacy exclusion-discrimination AUROC conditions on native EXCLUDE. Under the exclusion-only policy it conditions on the configuration's zero-cutoff EXCLUDE predictions. Both use reference EXCLUDE as the positive class. Ranking measures with a missing comparison class are reported as undefined. Pooled metrics are recomputed from disjoint article outcomes, and any build mismatch blocks pooling for that configuration.

## Agreement on repeated predictions

| Measure | Compared result |
| --- | --- |
| Native agreement | Exact returned native Choice category |
| Directional agreement | Native category projected to inclusion or exclusion |
| Screening agreement | Actual evaluator decision, including the selected abstention policy |
| Operational agreement | Automatic exclusion or retention for human review |

A binary probability of 0.5 selects INCLUDE even when the returned native Choice is EXCLUDE. Confidence equal to the cutoff satisfies the gate. Native agreement and directional agreement are undefined when there are fewer than two observed native Choice categories to compare, including Noul runs.

Article-level pairwise agreement equally weights the ten unordered pairs of five repetitions. Entropy is divided by `log2(K)`, and modal ties list all tied categories. The probability diagnostics check equality at returned precision and compare complete argmax sets, including ties. Jensen–Shannon divergence uses base-2 logarithms and normalized copies of the rounded distributions. Statistical summaries use sample standard deviations and record the defined observation counts. Directional projection is a four-way diagnostic and both native MAYBE labels remain UK for screening and effectiveness.

The archived 7A native report used native-category projection for its screening-agreement column. The revised 7A policy agreement exports use actual evaluator decisions and carry separate paths. The archived statistics remain available for reproduction.
