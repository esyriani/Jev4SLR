# Design decisions

## Decisions and evidence

Send the title and abstract as distinct state fields to the Decisions endpoint and pin the requested Jev version. Keep the request, raw response, native probabilities and confidence, and the execution record. Record the returned build and usage when available. Choice preserves the named distribution, including both MAYBE probabilities for four-way requests. The execution CSV retains the earlier threshold projection for inspection. Effectiveness evaluation derives its own decisions from supported native predictions. [OpenRouter Decisions guide](https://openrouter.ai/docs/guides/features/decisions)

MockJev is an HTTPX transport with deterministic response data generated from the request. For Choice with `K` options, it derives confidence from the returned probabilities using `(p_max - 1/K) / (1 - 1/K)`. The top-two gap agrees for binary Choice and can differ with more options. Saved MockJev responses keep their original values. The backend is frozen per experiment. Exports and evaluation reject combinations of MockJev and OpenRouter runs. [TypeSafe confidence calculation](https://docs.typesafe.ai/confidence#choice)

## Prompt adaptations

The SCCPS example originally replaced references to TITLE and ABSTRACT with state-field references and clarified the final question as retention for full-text screening. Native criteria supply the two outcome definitions. The review questions, domain definitions, leniency, and original spelling were preserved.

For TRUSTSE, the original prompt is data/trustse_COT.txt and the adapted prompt is data/trustse_COT_jev.txt. The adaptation replaces the task and input sentences with a reference to the title and abstract fields and the screening stage. It changes the final question to retention for full-text screening. The four steps, research questions, domain knowledge, eligibility criteria, and leniency are retained. The supplied prompt already omitted requests for JSON, self-reported confidence, and explanations. SQLite stores both exact texts and their fingerprints.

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

The evaluator joins accepted predictions with `Articles.ScreenedDecision`. For Noul and binary Choice, `p` is the native inclusion probability. `p >= 0.5` yields INCLUDE and `abs(2p - 1)` gives the uncalibrated confidence margin. A margin strictly below the specified cutoff yields `UK`. Effectiveness reports reject four-way Choice. Its native MAYBE labels and raw responses remain available for the policy decision in Increment 5. The older M02 effectiveness scores in `results/evaluation/mock-0p0`, `mock-0p6`, and `mock-0p8` are superseded.

For binary Choice, rounding a probability to the nearest hundredth can introduce at most `0.005` error. The absolute margin `abs(2p - 1)` changes by at most twice the error in `p`, or `0.010`. Rounding the reported confidence can add another `0.005`, giving a combined bound of `0.015`. A strictly larger gap triggers a diagnostic warning. The report preserves the native values, derived margin, and gap. The warning has no effect on the evaluation decision.

Abstentions split by human reference into `UK_POS` and `UK_NEG`. Their sum is `UK`, which contributes to workload and abstention but is excluded from TP, TN, FP, and FN. Failed, pending, invalid, and unreferenced rows have no confusion outcome. `N_expected = N + N_unevaluated` counts each article once. `N_missing_reference` is a separate diagnostic and can overlap with failed, pending, and invalid counts.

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

`N` is the number of valid evaluations, including abstentions. The six binary effectiveness metrics use only classified articles. Conditional recall can rise when a stricter threshold removes difficult articles, so interpret it with coverage and workload. A zero denominator yields an undefined metric. Balanced accuracy requires defined recall and specificity.

Evaluation CSVs record the exact SQLite reference label, its mapped classification value, the column used, and the shared SHA-256 of the article-ID-to-raw-label mapping. The report fingerprints the selected attempt records separately from their total attempt counts. Later failures therefore leave accepted prediction fingerprints stable. Paired reports require the same backend, article IDs, and reference snapshot.
