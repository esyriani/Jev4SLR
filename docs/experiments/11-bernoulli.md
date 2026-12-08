# Increment 11 — Consensus evaluation and historical BERNOULLI provenance

## Comparative methodology

The primary comparison uses the researcher-approved conservative rule applied after each arm's existing decision policy. Matching definite INCLUDE or EXCLUDE outputs give that consensus decision. Every other pair gives UK. GPT-Consensus uses the archived GPT-4-Turbo COT and SELECTION outcomes. Jev-Consensus uses frozen Jev-Binary (definite EXCLUDE and exclusion probability ≥0.91) and Jev-FourWay (definite EXCLUDE and top-two margin ≥0.46). Either four-way MAYBE, a missing result, or an invalid result keeps the article in human screening. The archived confidence-weighted method retains the historical BERNOULLI-GPT label.

Each family pairs articles by its own identifiers. Jev arms use the same frozen references and confirmed membership. Reference labels in the historical export are identifiable where at least one arm has a definite outcome and both arms have compatible evidence. The BEHAVE conflict and both-UK records retain blank article-level reference labels. Sensitivity analysis enumerates the feasible class allocations within each group of unresolved decision pairs, subject to known labels and historical marginals. TRUSTSE supplies an aggregate historical label split. The other historical totals vary independently of the curation totals. BEHAVE's archived single-arm counts retain their respective recorded references. Paired dependence diagnostics use both admissible labels for the conflict in sensitivity analysis.

The conditional-independence model multiplies the two arms' TP and FN counts and divides by the full number of reference positives. It similarly uses the full number of reference negatives for TN and FP. The remaining counts in each class are UK. The analysis preserves exact fractions and computes the established metrics from each expected confusion matrix, including the plug-in MCC. It compares the empirical and analytical results within each feasible scenario. The exclusion diagnostics track joint and complementary exclusions, Jaccard overlap, and exclusion-indicator phi within each reference class.

Primary review-level and pooled metrics follow the [evaluation methodology](../evaluation-methodology.md). Macro statistics give each review equal weight. Median and quartile calculations use inclusive quantiles. Joint case enumeration yields the micro bounds, and IQR ranges conservatively combine the quartile bounds. The five-review analysis exhausts the observed and analytical sensitivity cases. The runner accepts additional reviewed cohorts and explicitly marks pooled analytical output unavailable if the exact case enumeration exceeds its configured internal limit.

The retrospective grid applies the existing inclusive Jev score gates to every pair of observed definite-exclusion scores, plus a no-exclusion endpoint for each arm. A two-dimensional cumulative count yields false and true exclusions at each pair. The Pareto envelope maximizes Work Saved for each FN budget. Matched Work Saved requires meeting or exceeding the comparator's excluded fraction. Both comparisons retain the historical reference split sensitivity. The sweeps describe the observed score distributions. They leave the frozen thresholds as the operating policy.

## Main findings

Across five reviews, frozen Jev-Consensus recorded 50 FN, 9.4% evidence loss, 29.8% Work Saved, and MCC 0.734 at 36.6% classification coverage. Jev-Binary and Jev-FourWay each recorded 57 FN and saved 32.7% and 32.6% of human workload, respectively. GPT-Consensus recorded 189 FN, 33.1%–37.7% evidence loss, 50.4% Work Saved, and MCC 0.381 at 69.3% coverage. These are aggregate cohort comparisons. TESTNN remained difficult. Jev-Consensus shared all 37 false exclusions of Jev-FourWay, saved less work than either Jev arm, and achieved zero Work Saved at a zero-FN budget. The TESTNN independence estimate was 17.41 FN for Jev, compared with 37 observed. The correlation of the two Jev error indicators was 0.931 among reference positives. In retrospective analysis, paired thresholds beat the better single-arm frontier at some budgets in each review, with the reverse at other budgets.

## Source rules

The PromptSLR article draft proposes a conservative two-agent agreement rule as future work. The thesis section in `sections/prefilter/prompts-combo.tex` reports an article-level BERNOULLI rule. For each article it represents the COT and SELECTION decisions as 0 for EXCLUDE or 1 for INCLUDE, and forms `E = p_COT × d_COT + p_SELECTION × d_SELECTION` with confidence-derived weights. The active draft leaves the weight normalization implicit. It excludes when both prompts say EXCLUDE with confidence at least 7 on a 0–10 scale, or when they disagree and `E < 0.39`. The draft describes calibration and reports balanced accuracy, MCC, NPV, and a measure labeled WS.

The linked `bernoulli.xlsx` workbook implements an observable variant. Its Prompt6 and Prompt8 values match the zero-shot SELECTION and COT values in the original GPT-4-Turbo data workbook for every ESM2 and TESTNN article. It maps MAYBE_EXCLUDE to EXCLUDE and MAYBE_INCLUDE to INCLUDE. It also uses a third prompt for the denominator, `E_68 = (c_6 × d_6 + c_8 × d_8) / (c_1 + c_6 + c_8)`, and derives the cached reference from the mapped Prompt1 decision and its correctness flag.

The workbook caches binary cuts at 0.50 and 0.36 and a conditional rule with the confidence gate of 7 and a strict disagreement cutoff of 0.50. The archived summary additionally labels a version with the gate of 7 and cutoff 0.36. Under the cached gate, both prompts saying EXCLUDE require both confidences to reach 7. On disagreements, a low weighted score can trigger exclusion. Other articles receive a binary INCLUDE. The separately archived `threshold_tuning.py` sweeps 0.00 through 0.99 in 0.01 steps using a CSV of scores and labels without article identifiers. That CSV covers subsets of the reviews. The stored material supports identifying each version and replaying the workbook cache. The exact run and inputs behind the draft's 0.39 table remain unverified.

The Increment 11 equations estimate the approved agreement policy under conditional independence. The archived rule uses confidence-based arbitration, including automatic exclusions on some disagreements.

## Reproduction and scale of the discrepancy

The replay matched all 4,665 cached rows across six reviews, including the stored score and decision formulas. ESM2 and TESTNN are the two of the five benchmark reviews with cached article-level rows. Their workbook truth flags disagree with definite historical COT reference labels on 25 and 14 articles, respectively, and with definite SELECTION reference labels on 23 and 20. The disagreement counts have a separate denominator for each prompt. For that reason, the workbook truth flags stay with the workbook replay.

The workbook also records four sets of static metrics for nine datasets. A unique definite count matrix reproduces the stored accuracy, precision, recall, specificity, NPV, and MCC in each of the 36 sets. The table below uses the archived confidence-7 and 0.36 panel. Its rounded balanced accuracy, MCC, and NPV match the corresponding thesis rows for all five reviews. The classified subset and confusion counts in this table carry the archived workbook's reference semantics.

| Review | Classified / archive | TP | TN | FP | FN | BAcc | MCC | NPV | Workbook WS | Thesis WS |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| TRUSTSE | 193 / 530 | 48 | 41 | 5 | 99 | 0.609 | 0.208 | 0.293 | 36.4% | 72.5% |
| BEHAVE | 536 / 584 | 120 | 357 | 11 | 48 | 0.842 | 0.739 | 0.881 | 91.8% | 75.6% |
| DTCPS | 357 / 401 | 26 | 239 | 82 | 10 | 0.733 | 0.306 | 0.960 | 89.0% | 68.8% |
| ESM_2 | 94 / 114 | 5 | 42 | 46 | 1 | 0.655 | 0.152 | 0.977 | 82.5% | 45.7% |
| TESTNN | 104 / 175 | 17 | 36 | 44 | 7 | 0.579 | 0.135 | 0.837 | 59.4% | 41.0% |

The workbook's WS column in this panel corresponds to classified coverage. Increment 11 uses the existing prefiltering Work Saved definition, `(TN + FN) / N`. The thesis WS column has separate provenance and could not be reproduced from the recovered counts. As an example, the workbook classifies 104 of 175 TESTNN articles and excludes 43 of 175, giving 59.4% coverage and 24.6% Work Saved. The thesis reports 41.0% WS. The confidence-7/0.50 panel also has eight balanced accuracy entries inconsistent with its own recall and specificity by more than rounding allows. The replay exports both the archived and recomputed values.

## Comparison input checks

Both Jev arms have identical membership and reference decisions within each review. The benchmark verifier accepted all 3,608 stored OpenRouter responses against the original request, reference, and execution evidence. All reviews use the same frozen policy manifest with Jev-Binary at exclusion probability 0.91 and Jev-FourWay at top-two margin 0.46. The historical COT and SELECTION exports share their within-family article identifiers for all five reviews, and their counts agree with the historical operating points.

| Review | GPT pairs | Identifiable INCLUDE references | Identifiable EXCLUDE references | Both UK | Conflicting reference |
| --- | ---: | ---: | ---: | ---: | ---: |
| TRUSTSE | 530 | 98 | 374 | 58 | 0 |
| BEHAVE | 584 | 138 | 429 | 16 | 1 |
| DTCPS | 401 | 127 | 264 | 10 | 0 |
| ESM_2 | 114 | 56 | 52 | 6 | 0 |
| TESTNN | 175 | 71 | 67 | 37 | 0 |

TRUSTSE has an independently supplied aggregate GPT reference split of 109 INCLUDE and 421 EXCLUDE, so 11 of its 58 articles with two UK outcomes belong to the INCLUDE reference class. The split provides no article-specific assignment. For the other reviews, curation class totals and historical outcome counts are separate evidence. BEHAVE has one UUID with opposing reference labels in the two GPT exports.

## Replay

With the historical workbook and outcome CSV available locally, install `openpyxl` in the project environment and run the offline replay.

```powershell
python -m scripts.replay_bernoulli_gpt --workbook 'path/to/bernoulli.xlsx' --historical 'data/final_gpt4_data_parsed_2-30740.csv'
```

The replay creates a new `results/evaluation/11-bernoulli/provenance` directory with source SHA-256 fingerprints, workbook results, aggregate metric recovery, and a per-review reference audit. Use `--output` for a fresh directory on subsequent runs.

With the archived Increment 9 and 10 benchmark plans, SQLite evidence, outcomes CSV, and the historical replay available locally, run the analysis with the project's analysis dependencies.

```powershell
python -m scripts.analyze_consensus
```

The analysis creates `results/evaluation/11-bernoulli/comparison` with the completion report, six-configuration tables, macro and micro summaries, independence estimates, article-level decisions, score-pair operating points, Pareto plots, and source fingerprints. Earlier results remain available in their original directories.
