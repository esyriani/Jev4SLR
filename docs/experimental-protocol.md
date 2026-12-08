# Experimental protocol

## Prompt adaptations

The SCCPS example originally replaced references to TITLE and ABSTRACT with state-field references and clarified the final question as retention for full-text screening. Native criteria supply the two outcome definitions. The review questions, domain definitions, leniency, and original spelling were preserved.

For TRUSTSE, the original prompt is data/trustse_COT.txt and the adapted prompt is data/trustse_COT_jev.txt. The adaptation replaces the task and input sentences with a reference to the title and abstract fields and the screening stage. It changes the final question to retention for full-text screening. The four steps, research questions, domain knowledge, eligibility criteria, and leniency are retained. The supplied prompt already omitted requests for JSON, self-reported confidence, and explanations. SQLite stores both exact texts and their fingerprints.

The separate `data/trustse_COT_jev_four_way.txt` variant changes the task sentence and final decision instruction to explain when to use each Choice outcome. The MAYBE outcomes distinguish evidence that leans toward or against eligibility when information is insufficient for a definite decision. Both retain the article for further assessment. Jev supplies the structured answer and confidence. This variant leaves the E01–E03 protocol and eligibility criteria intact.

E04 uses COT-REL from Jev-Binary, and E05 uses COT-4WAY-REL from E03-MAYBE. Both replace the exact stored passage about security and exclusive topic focus. The replacement broadens the trust definition and invites direct or indirect contributions to the research questions. Each registration stores the immediate parent text and hash. The preparation script exports exact UTF-8 variants, diffs, and parent lineage. All eligibility, leniency, and decision instructions are retained.

## TRUSTSE studies

The fixed 30-article TRUSTSE samples contain 15 INCLUDE and 15 EXCLUDE references. They use complete title and abstract eligibility. Their balance supports diagnosis, and their prevalence differs from the full source population. [TRUSTSE population audit](trustse-provenance-audit.md#population-counts)

### TRUSTSE limitations

- The adapted COT prompt may encourage a restrictive view of thematic relevance. Its security-oriented definition of trustworthiness may capture only part of the research questions. The instruction to focus exclusively on the topic may conflict with the leniency instruction.
- The protocol excludes secondary and tertiary studies even though the human INCLUDE sample contains a systematic literature review. Several eligibility criteria may require full text.
- The provenance of `ScreenedDecision` and its equality with `FinalDecision` need investigation. Historical and current TRUSTSE populations have no verified article mapping.
- Human INCLUDE prevalence is 50% by design. The MAYBE proportions describe this small diagnostic sample. The human labels are binary, and the operational equivalence of confidence values across primitives is unresolved.

The separate [TRUSTSE provenance audit](trustse-provenance-audit.md) documents the local screening and label evidence.

### Disjoint validation

Increment 5C freezes Jev-Binary, E04, E03-MAYBE, and E05 using their accepted D1 requests, exact prompt hashes, pinned model, and native criteria. The fixed 0.00–1.00 grid steps by 0.01. Among D1 thresholds with zero FN and retention recall one, the lowest workload wins and ties favor the smallest threshold. The manifests precede D2 inference. A D1 cutoff can fail to retain relevant articles on D2.

D2 uses seed 43, the same complete-text eligibility and reference column, and a capacity-aware draw after excluding all 30 registered D1 articles. Its manifest fingerprints the ordered sample CSV and eligible population, records all excluded IDs, and identifies the 400 remaining eligible articles. Comparisons between samples are unpaired. The controlled prompt comparisons use matching D2 articles and cutoffs. Cross-primitive direction is a descriptive label projection. Both four-way MAYBE categories remain UK for effectiveness evaluation.

The source label stage remains unverified, so the results measure agreement with the stored benchmark reference. Balanced sampling fixes reference prevalence at 50%. One inference per article provides no estimate of within-model repeatability. D2 ceases to be independent preliminary validation data if its outcomes inform later prompts, decisions, or thresholds.

### Exclusion-oriented single-turn prefiltering

The prototype follows the prefiltering methodology and feature-oriented prompt experimentation described in *Systematic Reviews with AI: Practical Guidelines for LLM Integration*. Each independent request has one article and one final native decision. Definite EXCLUDE permits automatic removal, definite INCLUDE is routed to human validation, and UK is routed to full human screening. Both MAYBE categories always yield UK. These are proposed review actions, and their respective human time costs have yet to be measured.

E06 (`COT-EXCL`) derives from Jev-Binary, and Jev-FourWay (`COT-4WAY-EXCL`) derives from E03-MAYBE. The treatment replaces the task formulation, final decision instructions, and native Choice descriptions. It changes both the direction of the question and its screening-stage framing. Prompt and request fingerprints, parent identifiers, native criterion text, and textual diffs are frozen before execution. The opt-in decision-formulation comparison validates the exact transformation and permits only the reviewed instruction and description changes. It checks native labels and order, sample contents, reference decisions, backend, primitive, all other inference settings, and the common returned build. Other comparison modes retain their existing checks.

Both samples contribute development evidence. Pooled metrics combine the outcomes of disjoint articles under matching inference configurations and a common returned build. Exact observed cutoff analysis includes 0 and 1, applies confidence `< threshold` using rational boundaries, and keeps ties together. The separate all-retained reference routes all articles for full human screening. Observed Pareto points maximize Work Saved at a given or lower evidence loss. Under FN caps of 0–3, ties favor fewer FN and then the lower cutoff. The cap analysis compares actual exclusion sets and is retrospective.

The TRUSTSE reference stage remains unresolved. Results measure agreement with stored decisions on two balanced samples and use one inference per configuration and article. The known secondary-study restriction, narrow domain framing, and criteria that can require full text are preserved. Jev confidence is uncalibrated for agreement with the human reference. Both samples inform prompt and operating-point development. No cutoff is independently validated here, and Work Saved counts articles rather than measured reviewer time.

### COT versus SELECTION

The [source audit](prompt-strategy-audit.md) records the original TRUSTSE SELECTION text for possible Jev adaptation during candidate selection in 8B. Preserve original eligibility and logical conditions when adapting the input and response interfaces. A controlled comparison within Jev requires the same sample, article text, references, model build, native criteria, and option order. The historical GPT-4-Turbo comparison allows model-appropriate screening interfaces with shared article and reference evidence. [Comparative alignment](experiments/8a-alignment.md)

### Repeated inference measures

Increment 7A reuses the ordered D2 sample and checks every planned request byte-for-byte against accepted Jev-Binary-D2 or E03-MAYBE-D2 evidence. Each intentional repetition has its own experiment identifier. Retries stay within that identifier. The SQLite schema stores the raw responses and attempt evidence. The group ledger captures the allowlisted cache response headers and execution timestamps separately. Prompt-cache token counts concern reused input and are distinct from evidence of a response-cache hit. Missing metadata means the cache status is unknown. [OpenRouter response caching](https://openrouter.ai/docs/guides/features/response-caching) · [Prompt caching](https://openrouter.ai/docs/guides/best-practices/prompt-caching)

Analyze native agreement, three-way screening agreement, and automatic exclusion separately. An exclusion confidence crossing has a stable native category and moves between EXCLUDE and low-confidence EXCLUDE routed to UK. The report uses the six prespecified grid points and the 5C frozen cutoffs of 0.81 for Jev-Binary and 0.65 for E03-MAYBE. Complete articles contribute to stability summaries within each returned build. Complete 30-article repetitions contribute to effectiveness variability within the matching build. Historical comparisons are separate and explicitly identify build changes.

The 30 D2 articles are the units of analysis, and the five repeated results for each article are related observations. The experiment measures observed reproducibility at the API’s returned precision. It cannot establish exact underlying probabilities or fresh inference for responses served by a cache. Each operational decision still uses one independent request.

### Concurrency study

Increment 7C compared concurrency levels 1, 2, 4, 8, and 16 using the frozen Jev-Binary-D2 and E03-MAYBE-D2 requests. Seed `20261207` determines the order within each of three blocks. Each block contains one run per configuration and level, and the runs execute sequentially. The manifest binds article ordinal and request bytes. An exhausted transient retry budget or 429s on three distinct articles stops admission and preserves saved evidence.

Concurrency 1 on the same runner supplies the contemporary baseline. Cross-level comparisons pair articles within the same block and average over articles. Increment 7A supplies a separate historical reference compared using pairwise agreement because the repetition counts differ. Three-way screening agreement uses the actual zero-cutoff policy. A binary tie can therefore change screening agreement while leaving the native category unchanged. Build changes are identified in the exports. Within-level stability and effectiveness keep builds separate. Effectiveness is computed independently per repetition at the prespecified grid and frozen cutoffs.

Wall-time speedup uses the ratio of median run durations. HTTP percentiles use linear interpolation, and the scalability table summarizes those run-level percentiles. The recommendation uses the smallest level reaching 90% of the highest median accepted throughput among levels with three complete, single-session, expected-build runs with complete timing evidence and zero reported 429s or response-cache hits. The application default remains 1. Runs of 30 articles characterize short-batch performance, and the highest observed overlap fell below the largest configured ceilings. The projections assume unchanged throughput and cost and leave sustained benchmark performance open.

Increment 7D reuses the 7C live design with two independently randomized blocks and distinct experiment IDs. Its offline design uses 30 and 1,000 synthetic articles, a fixed 150 ms MockJev delay and a seeded 50–250 ms delay distribution with the same mean. Three short repetitions capture variation. One sustained repetition per cell limits the runtime. Before and after runs check the exact inference payload and raw MockJev response hashes and the evaluated metrics. Live projections use the same recommendation rule as 7C, with two complete repetitions required at each eligible level.

[Evaluation and agreement definitions](evaluation-methodology.md) · [TRUSTSE provenance](trustse-provenance-audit.md)
