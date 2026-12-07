# Design decisions

## Decisions and evidence

Send the title and abstract as distinct state fields to the Decisions endpoint and pin the requested Jev version. Keep the request, raw response, native probabilities and confidence, and the execution record. Record the returned build and usage when available. Choice preserves the named distribution, including both MAYBE probabilities for four-way requests. New execution CSVs leave the binary decision field blank for four-way Choice. The existing internal SQLite projection remains part of the saved execution record. Effectiveness evaluation derives decisions from the native evidence. [OpenRouter Decisions guide](https://openrouter.ai/docs/guides/features/decisions)

MockJev is an HTTPX transport with deterministic response data generated from the request. For Choice with `K` options, it derives confidence from the returned probabilities using `(p_max - 1/K) / (1 - 1/K)`. The top-two gap agrees for binary Choice and can differ with more options. Saved MockJev responses keep their original values. The backend is frozen per experiment. Exports and evaluation reject combinations of MockJev and OpenRouter runs. [TypeSafe confidence calculation](https://docs.typesafe.ai/confidence#choice)

The E05-D2 BibTeX comparison uses identical instructions, title, abstract, and Choice definitions. The opt-in plan adds the available entry as `state.bibtex` after removing source export wrapping quotes. Missing-value markers leave the request identical to the baseline. The plan fingerprint includes the opt-in setting. The comparison measures the effect of offering the entry under the original screening instructions.

## Prompt adaptations

The SCCPS example originally replaced references to TITLE and ABSTRACT with state-field references and clarified the final question as retention for full-text screening. Native criteria supply the two outcome definitions. The review questions, domain definitions, leniency, and original spelling were preserved.

For TRUSTSE, the original prompt is data/trustse_COT.txt and the adapted prompt is data/trustse_COT_jev.txt. The adaptation replaces the task and input sentences with a reference to the title and abstract fields and the screening stage. It changes the final question to retention for full-text screening. The four steps, research questions, domain knowledge, eligibility criteria, and leniency are retained. The supplied prompt already omitted requests for JSON, self-reported confidence, and explanations. SQLite stores both exact texts and their fingerprints.

The separate `data/trustse_COT_jev_four_way.txt` variant changes the task sentence and final decision instruction to explain when to use each Choice outcome. The MAYBE outcomes distinguish evidence that leans toward or against eligibility when information is insufficient for a definite decision. Both retain the article for further assessment. Jev supplies the structured answer and confidence. This variant leaves the E01–E03 protocol and eligibility criteria intact.

E04 uses COT-REL from E02, and E05 uses COT-4WAY-REL from E03-MAYBE. Both replace the exact stored passage about security and exclusive topic focus. The replacement broadens the trust definition and invites direct or indirect contributions to the research questions. Each registration stores the immediate parent text and hash. The preparation script exports exact UTF-8 variants, diffs, and parent lineage. All eligibility, leniency, and decision instructions are retained.

## Sampling and resumption

The TRUSTSE sample uses the capacity-aware allocator on records with a human screening label and complete title and abstract. The 30-article draw has 15 INCLUDE and 15 EXCLUDE references and is fixed across primitives. Its balance is useful for diagnosis and changes the observed label prevalence.

| Current TRUSTSE snapshot | Human INCLUDE | Human EXCLUDE | Total |
| --- | ---: | ---: | ---: |
| Before complete-text filtering | 91 | 360 | 451 |
| Excluded for missing abstract | 3 | 18 | 21 |
| Eligible after filtering | 88 | 342 | 430 |

The SQLite snapshot and the TRUSTSE corpus exports have the same counts and label distributions. Every SQLite article has a title and a valid reference. Screening and final decisions agree on all 451 articles. The supplied historical COT and SELECTION matrices each have 530 articles with 109 gold INCLUDE and 421 gold EXCLUDE decisions. The historical outcome CSV has zero exact article-ID matches to SQLite, and the 79-record difference remains unexplained at article level. The aggregate archive uses the existing evaluator and stays separate from Jev results. [TRUSTSE provenance audit](trustse-provenance-audit.md#historical-aggregate-reference)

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
| Negative exclusion rate | `TN / (TN+FP+UK_NEG)` |
| Workload reduction | `1 - workload` |

`N` is the sum of the human INCLUDE and EXCLUDE counts among evaluated articles. The six binary effectiveness metrics use only classified articles. Retention recall measures how many evaluated human INCLUDE articles are included or routed for further assessment. Read it with workload and coverage. A zero denominator yields an undefined metric. Balanced accuracy requires defined recall and specificity.

Evaluation CSVs record the exact SQLite reference label, its mapped classification value, the column used, and the shared SHA-256 of the article-ID-to-raw-label mapping. The report fingerprints the selected attempt records separately from their total attempt counts. Paired reports match backend, article IDs, prompt, model, and reference snapshot. Known differing returned builds block paired interpretation. The common screening outcome space is INCLUDE, EXCLUDE, and UK. Transition matrices split by human reference, and binary agreement is undefined for four-way Choice. Confidence diagnostics group values by reference, confusion outcome, and four-way native category.

Controlled prompt comparisons require the same backend, model version and returned build, sample, reference snapshot, evaluation policy, and saved execution settings. Every accepted request must match apart from the exact registered instructions. This verifies article contents, native criterion text and ordering, and provider settings. The comparison exports the two prompt fingerprints and unified diff. E04 against E05 is descriptive because both decision representation and final instructions differ.

### TRUSTSE limitations

- The adapted COT prompt may encourage a restrictive view of thematic relevance. Its security-oriented definition of trustworthiness may capture only part of the research questions. The instruction to focus exclusively on the topic may conflict with the leniency instruction.
- The protocol excludes secondary and tertiary studies even though the human INCLUDE sample contains a systematic literature review. Several eligibility criteria may require full text.
- The provenance of `ScreenedDecision` and its equality with `FinalDecision` need investigation. Historical and current TRUSTSE populations have no verified article mapping.
- Human INCLUDE prevalence is 50% by design. The MAYBE proportions describe this small diagnostic sample. The human labels are binary, and the operational equivalence of confidence values across primitives is unresolved.

The separate [TRUSTSE provenance audit](trustse-provenance-audit.md) documents the local screening and label evidence.

### Disjoint validation

Increment 5C freezes E02, E04, E03-MAYBE, and E05 using their accepted D1 requests, exact prompt hashes, pinned model, and native criteria. The fixed 0.00–1.00 grid steps by 0.01. Among D1 thresholds with zero FN and retention recall one, the lowest workload wins and ties favor the smallest threshold. The manifests precede D2 inference. A D1 cutoff can fail to retain relevant articles on D2.

D2 uses seed 43, the same complete-text eligibility and reference column, and a capacity-aware draw after excluding all 30 registered D1 articles. Its manifest fingerprints the ordered sample CSV and eligible population, records all excluded IDs, and identifies the 400 remaining eligible articles. Comparisons between samples are unpaired. The controlled prompt comparisons use matching D2 articles and cutoffs. Cross-primitive direction is a descriptive label projection. Both four-way MAYBE categories remain UK for effectiveness evaluation.

The ranking diagnostics use pairwise AUROC with half credit for ties and noninterpolated average precision at distinct score thresholds. Brier score is reported for binary P(INCLUDE). The four-way derived scores support ranking only. Exclusion-discrimination AUROC conditions on native EXCLUDE and treats human EXCLUDE as positive. Ranking measures with a missing comparison class are reported as undefined. Pooled metrics are recomputed from disjoint article outcomes, and any build mismatch blocks pooling for that configuration.

The source label stage remains unverified, so the results measure agreement with the stored benchmark reference. Balanced sampling fixes reference prevalence at 50%. One inference per article provides no estimate of within-model repeatability. D2 ceases to be independent preliminary validation data if its outcomes inform later prompts, decisions, or thresholds.

### Exclusion-oriented single-turn prefiltering

The prototype follows the prefiltering methodology and feature-oriented prompt experimentation described in *Systematic Reviews with AI: Practical Guidelines for LLM Integration*. Each independent request has one article and one final native decision. Definite EXCLUDE permits automatic removal, definite INCLUDE is routed to human validation, and UK is routed to full human screening. Both MAYBE categories always yield UK. These are proposed review actions, and their respective human time costs have yet to be measured.

E06 (`COT-EXCL`) derives from E02, and E07 (`COT-4WAY-EXCL`) derives from E03-MAYBE. The treatment replaces the task formulation, final decision instructions, and native Choice descriptions. It changes both the direction of the question and its screening-stage framing. Prompt and request fingerprints, parent identifiers, native criterion text, and textual diffs are frozen before execution. The opt-in decision-formulation comparison validates the exact transformation and permits only the reviewed instruction and description changes. It checks native labels and order, sample contents, reference decisions, backend, primitive, all other inference settings, and the common returned build. Other comparison modes retain their existing checks.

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

Both samples contribute development evidence. Pooled metrics combine the outcomes of disjoint articles under matching inference configurations and a common returned build. Exact observed cutoff analysis includes 0 and 1, applies confidence `< threshold` using rational boundaries, and keeps ties together. The separate all-retained reference routes all articles for full human screening. Observed Pareto points maximize Work Saved at a given or lower evidence loss. Under FN caps of 0–3, ties favor fewer FN and then the lower cutoff. The cap analysis compares actual exclusion sets and is retrospective.

The TRUSTSE reference stage remains unresolved. Results measure agreement with stored decisions on two balanced samples and use one inference per configuration and article. The known secondary-study restriction, narrow domain framing, and criteria that can require full text are preserved. Jev confidence is uncalibrated for agreement with the human reference. Both samples inform prompt and operating-point development. No cutoff is independently validated here, and Work Saved counts articles rather than measured reviewer time.

### COT versus SELECTION

Use the historical TRUSTSE SELECTION prompt as the source for E08 and E09. The [source audit](prompt-strategy-audit.md) tracks its provenance. Preserve the original eligibility and logical conditions when adapting the input and response interfaces. If the protocols differ substantively, interpret the experiment as a comparison of two established configurations. The strict comparison still requires the same sample, article text, references, model build, native criteria, and option order.

### Repeated inference measures

Increment 7A reuses the ordered D2 sample and checks every planned request byte-for-byte against accepted E02-D2 or E03-MAYBE-D2 evidence. Each intentional repetition has its own experiment identifier. Retries stay within that identifier. The SQLite schema stores the raw responses and attempt evidence. The group ledger captures the allowlisted cache response headers and execution timestamps separately. Prompt-cache token counts concern reused input and are distinct from evidence of a response-cache hit. Missing metadata means the cache status is unknown. [OpenRouter response caching](https://openrouter.ai/docs/guides/features/response-caching) · [Prompt caching](https://openrouter.ai/docs/guides/best-practices/prompt-caching)

Article-level pairwise agreement equally weights the ten unordered pairs of five repetitions. Entropy is divided by `log2(K)`, and modal ties list all tied categories. The probability diagnostics check equality at returned precision and compare complete argmax sets, including ties. Jensen–Shannon divergence uses base-2 logarithms and normalized copies of the rounded distributions. Statistical summaries use sample standard deviations and record the defined observation counts. Directional projection is a four-way diagnostic and both native MAYBE labels remain UK for screening and effectiveness.

Analyze native agreement, three-way screening agreement, and automatic exclusion separately. An exclusion confidence crossing has a stable native category and moves between EXCLUDE and low-confidence EXCLUDE routed to UK. The report uses the six prespecified grid points and the 5C frozen cutoffs of 0.81 for E02 and 0.65 for E03-MAYBE. Complete articles contribute to stability summaries within each returned build. Complete 30-article repetitions contribute to effectiveness variability within the matching build. Historical comparisons are separate and explicitly identify build changes.

The 30 D2 articles are the units of analysis, and the five repeated results for each article are related observations. The experiment measures observed reproducibility at the API’s returned precision. It cannot establish exact underlying probabilities or fresh inference for responses served by a cache. Each operational decision still uses one independent request.

### Bounded concurrent execution

Use a bounded thread pool because the synchronous HTTPX client supports sharing connections across threads. Workers send and validate one prepared request and return the outcome. Only the coordinator accesses the experiment database and records progress. As of Increment 7D, it commits one registration group for the available slots before dispatch. When a worker completes, it writes the outcomes that are already available in one transaction. Workers can continue their independent exchanges during these short transactions. The separate process lock prevents a second executor from scheduling the same work. Exports read persisted sample ordinal. [HTTPX Client API](https://www.python-httpx.org/api/)

```mermaid
sequenceDiagram
    participant Runner as Coordinator
    participant DB as SQLite
    participant Pool as Worker pool
    participant HTTP as Shared HTTPX client
    participant Jev as Jev Decisions API
    Runner->>DB: Load frozen plan and accepted attempts
    Runner->>DB: Commit running attempts for free slots
    Runner->>Pool: Dispatch one request per article
    par First worker completes
        Pool->>HTTP: Send article A
        HTTP->>Jev: Submit one screening question for A
        Jev-->>HTTP: Return decision and usage for A
        HTTP-->>Pool: Return body and timing for A
        Pool-->>Runner: Return outcome for A
        Runner->>DB: Commit A and any other available outcomes
        Runner->>DB: Commit next eligible attempts for freed slots
        Runner->>Pool: Refill the freed slot
    and Another worker is still active
        Pool->>HTTP: Send article B
        HTTP->>Jev: Submit one screening question for B
        Jev-->>HTTP: Return decision and usage for B
        HTTP-->>Pool: Return body and timing for B
        Pool-->>Runner: Return outcome for B
        Runner->>DB: Commit outcome for B
    end
```

`--concurrency` controls the current session with a default of 1. Socket reuse preserves the request body and strips response cookies from subsequent requests. The coordinator releases the worker slot during an article’s backoff so another article can run. A 429 may delay the retry beyond the usual backoff via `Retry-After`. Retry delays are scheduled within the session. Ctrl+C stops admission and drains dispatched attempts subject to HTTPX’s configured phase timeouts. A hard interruption can leave a running row. Resume recovers it within the saved budget and skips accepted work. The unique accepted-success constraint prevents duplicate accepted predictions. It remains possible for a request to be billed again after its outcome was lost.

Execution settings are separate from inference fingerprints. The append-only execution log beside the database records a session ID, configured concurrency, inference fingerprint, and UTC dispatch and completion timestamps. SQLite retains request bodies, responses, and authoritative attempt status. A crash between a SQLite commit and a log write can leave telemetry incomplete. Sessions that resume at a different limit remain distinguishable. Historical records retain their existing evidence and fingerprints.

| Measurement | Boundaries |
| --- | --- |
| Session wall time | Runner entry through worker and client teardown and final status reads |
| Initialization and finalization | Runner entry to queue readiness, and scheduler exit to the final measurement |
| HTTP latency | From handing the request to HTTPX until its response body or transport error returns |
| Queueing time | From initial eligibility or a retry deadline to entering HTTPX |
| Article processing time | First dispatch in the session through committing the terminal outcome, including backoff and retries |
| Article end-to-end time | Initial queue readiness through committing the terminal outcome |
| Maximum and mean in flight | Overlap of measured HTTP intervals, and their summed duration divided by session wall time |
| Throughput | Accepted successes or measured requests in the session divided by session wall time |

Elapsed durations use monotonic clocks. The session log counts completed attempts, retries, 429s, transport timeouts, and HTTP timeout responses separately. Cache headers and provider usage are recorded when available. The report leaves session-wide HTTP overlap and request throughput unavailable if an attempt lacks HTTP timing. Article durations describe the current session even when an article had earlier attempts.

Increment 7D also records session-relative checkpoints for attempt eligibility, registration and commit, task submission and worker start, HTTP start and completion, worker finish, coordinator retrieval, and response persistence and commit. Queue occupancy and utilization use half-open monotonic intervals. The optional HTTP header-send trace separates time before headers from the HTTPX exchange. That interval includes connection setup and transport overhead. SQLite transaction totals separate lock acquisition, statements, and commits, and exclude time an outcome spends waiting for the coordinator. [HTTPCore trace extension](https://www.encode.io/httpcore/extensions/#trace)

At most one group of ready registrations or outcomes is written at a time. The group never exceeds the session concurrency, and the coordinator submits the registered jobs only after commit. Responses remain bounded by the same worker slots while storage catches up. A rollback leaves accepted attempts from prior commits intact and the affected running attempts recoverable. A cooperative stop during a commit drains the bounded work already admitted. SQLite keeps its existing journal, synchronization settings, foreign keys, and schema.

### Concurrency study

Increment 7C compared concurrency levels 1, 2, 4, 8, and 16 using the frozen E02-D2 and E03-MAYBE-D2 requests. Seed `20261207` determines the order within each of three blocks. Each block contains one run per configuration and level, and the runs execute sequentially. The manifest binds article ordinal and request bytes. An exhausted transient retry budget or 429s on three distinct articles stops admission and preserves saved evidence.

Concurrency 1 on the same runner supplies the contemporary baseline. Cross-level comparisons pair articles within the same block and average over articles. Increment 7A supplies a separate historical reference compared using pairwise agreement because the repetition counts differ. Three-way screening agreement uses the actual zero-cutoff policy. A binary tie can therefore change screening agreement while leaving the native category unchanged. Build changes are identified in the exports. Within-level stability and effectiveness keep builds separate. Effectiveness is computed independently per repetition at the prespecified grid and frozen cutoffs.

Wall-time speedup uses the ratio of median run durations. HTTP percentiles use linear interpolation, and the scalability table summarizes those run-level percentiles. The recommendation uses the smallest level reaching 90% of the highest median accepted throughput among levels with three complete, single-session, expected-build runs with complete timing evidence and zero reported 429s or response-cache hits. Both configurations met this rule at concurrency 2. The application default remains 1. Runs of 30 articles characterize short-batch performance, and the highest observed overlap fell below the largest configured ceilings. The projections assume unchanged throughput and cost and leave sustained benchmark performance open.

Increment 7D reuses the 7C live design with two independently randomized blocks and distinct experiment IDs. Its offline design uses 30 and 1,000 synthetic articles, a fixed 150 ms MockJev delay and a seeded 50–250 ms delay distribution with the same mean. Three short repetitions capture variation. One sustained repetition per cell limits the runtime. Before and after runs check the exact inference payload and raw MockJev response hashes and the evaluated metrics. Live projections use the same recommendation rule as 7C, with two complete repetitions required at each eligible level.

The 7D study supports concurrency 8 for both frozen TRUSTSE configurations on this host. SQLite commit time was the dominant local bottleneck. Bounded transactions reduced its cost per article, and the separate system-volume control showed that the remaining local limit depends strongly on storage. The live 30-article blocks showed a throughput plateau or decline beyond concurrency 8. Higher transport latency and continued SQLite commit overhead contribute to that result, and provider saturation remains unresolved. The default concurrency and evaluation policies remain unchanged. [7D profiling](../results/evaluation/trustse-cot-openrouter-7d/profiling-report.md) · [7D results](../results/evaluation/trustse-cot-openrouter-7d/optimization-summary.md)
