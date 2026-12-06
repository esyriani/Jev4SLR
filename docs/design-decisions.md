# Design decisions

## Decisions and evidence

Send the title and abstract as distinct state fields to the Decisions endpoint and pin the requested Jev version. Keep the request, raw response, native probabilities and confidence, and the execution record. Record the returned build and usage when available. Choice preserves the named distribution, including both MAYBE probabilities for four-way requests. The execution CSV retains the earlier threshold projection for inspection. Effectiveness evaluation derives its own decisions from supported native predictions. [OpenRouter Decisions guide](https://openrouter.ai/docs/guides/features/decisions)

MockJev is an HTTPX transport with deterministic response data generated from the request. For Choice with `K` options, it derives confidence from the returned probabilities using `(p_max - 1/K) / (1 - 1/K)`. The top-two gap agrees for binary Choice and can differ with more options. Saved MockJev responses keep their original values. The backend is frozen per experiment. Exports and evaluation reject combinations of MockJev and OpenRouter runs. [TypeSafe confidence calculation](https://docs.typesafe.ai/confidence#choice)

## Prompt adaptations

The SCCPS example originally replaced references to TITLE and ABSTRACT with state-field references and clarified the final question as retention for full-text screening. Native criteria supply the two outcome definitions. The review questions, domain definitions, leniency, and original spelling were preserved.

For TRUSTSE, the original prompt is data/trustse_COT.txt and the adapted prompt is data/trustse_COT_jev.txt. The adaptation replaces the task and input sentences with a reference to the title and abstract fields and the screening stage. It changes the final question to retention for full-text screening. The four steps, research questions, domain knowledge, eligibility criteria, and leniency are retained. The supplied prompt already omitted requests for JSON, self-reported confidence, and explanations. SQLite stores both exact texts and their fingerprints.

The separate `data/trustse_COT_jev_four_way.txt` variant changes the task sentence and final decision instruction to explain when to use each Choice outcome. The MAYBE outcomes distinguish evidence that leans toward or against eligibility when information is insufficient for a definite decision. Both retain the article for further assessment. Jev supplies the structured answer and confidence. This variant leaves the E01–E03 protocol and eligibility criteria intact.

## Sampling and resumption

The TRUSTSE sample uses the capacity-aware allocator on records with a human screening label and complete title and abstract. The 30-article draw has 15 INCLUDE and 15 EXCLUDE references and is fixed across primitives. Its balance is useful for diagnosis and changes the observed label prevalence.

| Current TRUSTSE snapshot | Human INCLUDE | Human EXCLUDE | Total |
| --- | ---: | ---: | ---: |
| Before complete-text filtering | 91 | 360 | 451 |
| Excluded for missing abstract | 3 | 18 | 21 |
| Eligible after filtering | 88 | 342 | 430 |

The SQLite snapshot and `data/trustse.csv` have the same counts and label distributions. Every SQLite article has a title and a valid reference. Screening and final decisions agree on all 451 articles. The historical GPT-4 CSV has 530 distinct IDs for each of COT and SELECTION, with no exact matches to the SQLite IDs for either prompt. The 79-record difference between the source counts has no verified article mapping or exclusion reasons. Human reference totals for the historical 530 are unavailable.

The experiment fingerprint includes the configuration, prompt hash, and ordered request hashes. SQLite records each attempt and allows one accepted success per experiment and article. Status, resume, export, and evaluation select that success even if a later attempt failed. If there is no success, the latest attempt supplies status and retry information. Retries share the experiment ID and its attempt budget. An intentional repeat uses a new experiment ID with its own attempts and accepted evidence. An interrupted in-flight request can require another request if its response was never saved.

## Offline effectiveness evaluation

The evaluator joins accepted predictions with `Articles.ScreenedDecision`. Noul and binary Choice use `p >= 0.5` and `abs(2p - 1)`, where `p` is the native inclusion probability. A margin strictly below the cutoff yields UK.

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

`N` is the sum of the human INCLUDE and EXCLUDE counts among evaluated articles. The six binary effectiveness metrics use only classified articles. Retention recall measures how many evaluated human INCLUDE articles are included or routed for further assessment. Read it with workload and coverage. A zero denominator yields an undefined metric. Balanced accuracy requires defined recall and specificity.

Evaluation CSVs record the exact SQLite reference label, its mapped classification value, the column used, and the shared SHA-256 of the article-ID-to-raw-label mapping. The report fingerprints the selected attempt records separately from their total attempt counts. Paired reports match backend, article IDs, prompt, model, and reference snapshot. Known differing returned builds block paired interpretation. The common screening outcome space is INCLUDE, EXCLUDE, and UK. Transition matrices split by human reference, and binary agreement is undefined for four-way Choice. Confidence diagnostics group values by reference, confusion outcome, and four-way native category.

### TRUSTSE limitations

- The adapted COT prompt may encourage a restrictive view of thematic relevance. Its security-oriented definition of trustworthiness may capture only part of the research questions. The instruction to focus exclusively on the topic may conflict with the leniency instruction.
- The protocol excludes secondary and tertiary studies even though the human INCLUDE sample contains a systematic literature review. Several eligibility criteria may require full text.
- The provenance of `ScreenedDecision` and its equality with `FinalDecision` need investigation. Historical and current TRUSTSE populations have no verified article mapping.
- Human INCLUDE prevalence is 50% by design. The MAYBE proportions describe this small diagnostic sample. The human labels are binary, and the operational equivalence of confidence values across primitives is unresolved.
