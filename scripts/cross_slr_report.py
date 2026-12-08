"""Render the scientific completion report from aggregate tables."""

from datetime import datetime

from scripts.trustse_comparative_summary import percentage, _test_summary


def _table(headers, rows):
    return "\n".join([
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
        *["| " + " | ".join(map(str, row)) + " |" for row in rows],
    ])


def _number(value, decimals=3):
    return "Unavailable" if value is None else f"{value:.{decimals}f}"


def _loss(row):
    if row["prefiltering_loss"] is not None:
        return percentage(row["prefiltering_loss"])
    return f"Unavailable ({row['evidence_loss_min']:.2%}–{row['evidence_loss_max']:.2%})"


def _name(row):
    return f"{row['family']} {row['configuration']}"


def _frozen_table(rows):
    return _table(("Review", "Configuration", "MCC", "Balanced accuracy", "Coverage", "Exclusions",
                   "Work Saved", "FN", "Evidence loss"),
                  ((r["dataset"], _name(r), _number(r["MCC"]), percentage(r["balanced_accuracy"]),
                    percentage(r["coverage"]), r["exclusions"], percentage(r["work_saved"]), r["FN"], _loss(r))
                   for r in rows))


def _budget_table(rows, results):
    return _table(("Review", "Jev", "GPT target", "FN cap", "Zero-FN Work Saved",
                           "Maximum Work Saved at cap", "Actual FN", "Minimum FN at GPT Work Saved",
                           "Minimum evidence loss at GPT Work Saved", "Work Saved at that minimum"),
                          ((r["dataset"], r["configuration"], r["historical_prompt"], r["historical_FN"],
                            f"{r['zero_FN_work_saved']:.2%} ({r['zero_FN_exclusions']})",
                            f"{r['jev_work_saved']:.2%} ({r['max_exclusions_at_historical_FN']})",
                            r["FN_at_max_exclusions"], r["min_FN_at_historical_work_saved"] if r["target_feasible"] else "Infeasible",
                            percentage(r["min_evidence_loss_at_historical_work_saved"]) if r["target_feasible"] else "Infeasible",
                            f"{r['exclusions_at_min_evidence_loss'] / results[r['dataset'], r['configuration']]['N']:.2%}"
                            if r["target_feasible"] else "Infeasible") for r in rows))


def _dominance_table(rows):
    return _table(("Population", "Jev", "Historical GPT", "Policy", "Datasets dominated",
                        "Robust to historical UK split"),
                       ((r["population"].replace("_", " "), r["configuration"], r["historical_prompt"], r["policy"],
                         f"{r['dominates_on_FN_counts']}/{r['datasets']} ({r['dominance_proportion']:.0%})",
                         f"{r['robust_rate_dominance']}/{r['datasets']}") for r in rows))


def _pooled_table(rows):
    return _table(("Population", "Configuration", "Articles", "MCC", "Balanced accuracy", "Work Saved",
                     "FN", "Evidence loss"),
                    ((r["population"].replace("_", " "), _name(r), r["N"], _number(r["MCC"]),
                      percentage(r["balanced_accuracy"]), percentage(r["work_saved"]), r["FN"],
                      percentage(r["prefiltering_loss"]) if r["prefiltering_loss"] is not None else "Unavailable")
                     for r in rows))


def _performance_table(rows):
    return _table(("Review", "Jev", "Accepted", "Session seconds", "Accepted/s", "Median HTTP ms", "Input tokens",
                   "Output tokens", "API USD", "Failed attempts", "Retries"),
                  ((r["dataset"], r["configuration"], r["accepted"], f"{r['session_wall_seconds']:.2f}",
                    f"{r['accepted_articles_per_second']:.2f}", _number(r["http_latency_ms_median"], 2),
                    f"{r['input_tokens']:,}" if r["input_tokens"] is not None else "Unavailable",
                    f"{r['output_tokens']:,}" if r["output_tokens"] is not None else "Unavailable",
                    _number(r["cost_usd"], 6), r["failed_attempts"], r["retries"]) for r in rows))


def completion(tables, test_results=None):
    main = tables["frozen-policy-effectiveness"]
    results = {(r["dataset"], r["configuration"]): r for r in main}
    frozen_table = _frozen_table(main)
    budget_table = _budget_table(tables["matched-fn-budgets"], results)
    dominance = _dominance_table(tables["dominance-summary"])
    pooled = _pooled_table(tables["micro-aggregate"])
    native = tables["native-outcomes"]
    ranking = tables["exclusion-ranking"]
    four_rows = []
    for dataset in ("TRUSTSE", "BEHAVE"):
        maybes = {r["llm_outcome"]: r for r in native if r["dataset"] == dataset and r["configuration"] == "Jev-FourWay"
                  and r["llm_outcome"].startswith("MAYBE_")}
        auc = {r["configuration"]: _number(r["AUROC"]) for r in ranking if r["dataset"] == dataset}
        four_rows.append((dataset, *[maybes[key]["count"] for key in ("MAYBE_INCLUDE", "MAYBE_EXCLUDE")],
                          *[sum(r[field] for r in maybes.values()) for field in ("gold_include", "gold_exclude")],
                          auc["Jev-Binary"], auc["Jev-FourWay"]))
    four = _table(("Review", "MAYBE_INCLUDE", "MAYBE_EXCLUDE", "INCLUDE references among MAYBEs",
                   "EXCLUDE references among MAYBEs", "Jev-Binary exclusion AUROC", "Jev-FourWay exclusion AUROC"), four_rows)
    shift = _table(("Jev", "TRUSTSE Work Saved", "BEHAVE Work Saved", "TRUSTSE evidence loss", "BEHAVE evidence loss"),
                   ((key, *[percentage(results[dataset, key][metric])
                            for metric in ("work_saved", "prefiltering_loss") for dataset in ("TRUSTSE", "BEHAVE")])
                    for key in ("Jev-Binary", "Jev-FourWay")))
    live = [r for r in tables["execution-summary"] if r["family"] == "Jev"]
    performance = _performance_table(live)
    per_review_time = {}
    for dataset in ("TRUSTSE", "BEHAVE"):
        rows = [r for r in live if r["dataset"] == dataset]
        per_review_time[dataset] = (max(datetime.fromisoformat(r["ended_utc"]) for r in rows)
                                    - min(datetime.fromisoformat(r["started_utc"]) for r in rows)).total_seconds()
    total = next(row for row in tables["execution-totals"] if row["population"] == "both_reviews")
    abstentions = sum(r[1] + r[2] for r in four_rows)
    tests = _test_summary(test_results)
    return f"""# Increment 10C · Cross-SLR comparative evaluation

**The frozen Jev policies missed substantially less evidence on BEHAVE while leaving more articles for manual screening than either historical GPT-4-Turbo strategy.** On the retrospective curves, Jev-Binary Pareto-dominated both GPT operating points on both reviews. Jev-FourWay dominated SELECTION on both. The four-way configuration had the stronger zero-FN operating point on BEHAVE. The binary configuration had the stronger zero-FN operating point on TRUSTSE.

## Frozen-policy results

Jev-Binary applied the prespecified exclusion probability gate ≥ 0.91. Jev-FourWay applied the prespecified top-two margin gate ≥ 0.46. Work Saved counts all automatic exclusions, including FN. Evidence loss uses all relevant references as its denominator. Conventional recall and MCC use definite classifications. Coverage shows how often those classifications were available.

{frozen_table}

Observed BEHAVE GPT evidence-loss rates are unavailable. The displayed intervals use the smallest and largest positive denominators allowed by each archived UK count. GPT COT has 135 classified positives and 24 UK, giving 15/159–15/135. Under the curation denominator of 144 positives, the rates would be 10.42% for COT and 7.64% for SELECTION. The corresponding UK splits would be 9 positive and 15 negative, and 9 positive and 31 negative. These are conditional aggregate values. Neither frozen Jev policy dominates a historical GPT point on Work Saved and FN counts. [All TRUSTSE metrics](trustse-metrics.csv) · [All BEHAVE metrics](behave-metrics.csv) · [Historical baselines and conditional results](historical-gpt4-metrics.csv) · [Classification figure](frozen-classification.svg) · [Prefiltering figure](frozen-prefiltering.svg)

## Retrospective comparisons

The exact curves include every observed score boundary among definite EXCLUDE predictions plus a zero-exclusion point. Each review uses its own historical FN budgets. Parentheses give exclusion counts. These points describe performance achievable on the observed data. The frozen gates above remain the prespecified policies.

{budget_table}

{dominance}

Dominance uses equal Work Saved denominators within each review, with one strict improvement across Work Saved and FN. The rate-robust column also requires Pareto dominance at the lowest historical evidence-loss rate allowed by the archive. GPT COT's Work Saved exceeded Jev-FourWay's maximum on both reviews. [Exact points](retrospective-operating-points.csv) · [Pareto fronts](pareto-operating-points.csv) · [All matched targets](matched-comparisons.csv) · [Complete curves](retrospective-curves.svg) · [Matched budgets figure](matched-fn-budgets.svg)

## Cross-review effectiveness and transfer

{pooled}

The micro rows use pooled confusion counts. The companion table gives the macro mean, median, quartiles, IQR and number of defined dataset values for each metric. A cross-review statistic remains unavailable when a required value is missing. With BEHAVE alone, quartiles and median equal its single observation. Wins and losses count each dataset once per metric. [Pooled metrics](micro-aggregate.csv) · [Macro, median and IQR](macro-median-iqr.csv) · [Per-review wins, ties and losses](dataset-wins-ties-losses.csv) · [Aggregate wins, ties and losses](cross-dataset-wins-ties-losses.csv)

{shift}

TRUSTSE has 109 positives among 530 records (20.57%) and BEHAVE has 144 among 584 (24.66%). The higher-prevalence review also yielded far more Work Saved under both gates. Two observations cannot identify a prevalence effect. Review topic, eligibility, reference provenance and score distributions differ. The gates demonstrated practical transfer on BEHAVE, with an increased evidence-loss rate for Jev-Binary and a lower rate for Jev-FourWay. This is one transfer review. [Prevalence and effectiveness](prevalence-and-effectiveness.csv)

## Four-way probability evidence

{four}

Jev-FourWay surfaced {abstentions} native MAYBE responses across the reviews and routed them to human screening. The AUROC values describe separation of correct from incorrect exclusions within each configuration's definite EXCLUDE predictions. Those strata can differ in size and composition. BEHAVE's higher zero-FN Work Saved shows a practical benefit for the complete Jev-FourWay configuration. Jev-Binary reached higher workload targets and used fewer tokens in both reviews. The configurations also differ in prompt formulation and scoring. The isolated effect of four-way probabilities remains unresolved. [Native distributions](native-outcomes.csv) · [Exclusion ranking](exclusion-ranking.csv)

## Execution and integrity

{performance}

All 2,228 expected accepted responses were checked against raw JSON, frozen requests and reference snapshots. The completed runs used concurrency 8, the pinned Jev model, and returned build `typesafe/jev-1.14-20261014`. Time from the first session start to the last session end within each review was {per_review_time['TRUSTSE']:.2f} seconds for TRUSTSE and {per_review_time['BEHAVE']:.2f} seconds for BEHAVE. Active session durations sum to {total['session_wall_seconds']:.2f} seconds. Reported API cost was USD {_number(total['cost_usd'], 6)}. The measured cost and throughput support operational feasibility at this scale. Sustained throughput on substantially larger reviews and comparable historical GPT cost or runtime remain unverified. [Execution data](execution-summary.csv) · [Execution totals](execution-totals.csv) · [Execution figure](execution-performance.svg) · [Analysis provenance](analysis-provenance.json)

{tests}

## Scope and limitations

TRUSTSE contributed to methodological development. The full benchmark includes 62 mapped or possible development-overlap records, and the transfer evidence here is BEHAVE alone. TRUSTSE's stored labels share one original annotation and its screening stage is uncertain. BEHAVE uses a database-search selection annotation that sometimes incorporated full-text evidence. Curation provenance and population size support aggregate comparison. Historical article-level equivalence remains unverified, and the BEHAVE archive contains one conflicting gold indication across prompts. Benchmark protocol details and exact historical wording remain incomplete. The reported confidence gates are empirical rules whose cross-review calibration remains unverified. The frozen points favor evidence preservation, and the retrospective results show a workload advantage at matched FN budgets. Jev-Binary covers a broader workload range, and Jev-FourWay offers stronger low-loss routing on BEHAVE.
"""


def extension(tables, test_results=None):
    main = tables["frozen-policy-effectiveness"]
    results = {(r["dataset"], r["configuration"]): r for r in main}
    datasets = tuple(dict.fromkeys(r["dataset"] for r in main))
    native = tables["native-outcomes"]
    ranking = {(r["dataset"], r["configuration"]): r["AUROC"] for r in tables["exclusion-ranking"]}
    native_rows = []
    for dataset in datasets:
        four = {r["llm_outcome"]: r for r in native if r["dataset"] == dataset and r["configuration"] == "Jev-FourWay"}
        native_rows.append((dataset, four["MAYBE_INCLUDE"]["count"], four["MAYBE_EXCLUDE"]["count"],
                            _number(ranking[dataset, "Jev-Binary"]), _number(ranking[dataset, "Jev-FourWay"])))
    executions = [r for r in tables["execution-summary"] if r["family"] == "Jev"]
    execution = {r["population"]: r for r in tables["execution-totals"]}
    full, added = execution["all_reviews"], execution["new_reviews"]
    matched = tables["matched-fn-budgets"]
    zero = {(r["dataset"], r["configuration"]): r["zero_FN_exclusions"] for r in matched}
    zero_table = _table(("Review", "Jev-Binary exclusions at zero FN", "Jev-FourWay exclusions at zero FN"),
                        ((dataset, zero[dataset, "Jev-Binary"], zero[dataset, "Jev-FourWay"]) for dataset in datasets))
    metrics = " · ".join(f"[{d} metrics]({d.lower()}-metrics.csv)" for d in datasets)
    tests = _test_summary(test_results)
    return f"""# Cross-SLR extension · Five-review aggregate comparison

The frozen policies transferred unevenly. DTCPS had low evidence loss, ESM_2 lost a material share of relevant records, and TESTNN lost about half. Jev-Binary and Jev-FourWay each lost 57 of 533 relevant records across all five reviews. Their pooled Work Saved differed by one exclusion. The review-level results show where the frozen policies are useful and where these thresholds are too risky.

## Frozen policies

Jev-Binary excludes a definite EXCLUDE at exclusion probability ≥ 0.91. Jev-FourWay excludes a definite EXCLUDE at top-two margin ≥ 0.46. Work Saved includes all automatic exclusions. Evidence loss is FN divided by total positive references. MCC and balanced accuracy use definite classifications, and coverage gives their share of the cohort.

{_frozen_table(main)}

Historical positive totals and UK splits are unverified for the four reviews outside TRUSTSE. The table gives the range of evidence-loss rates allowed by each historical UK count. The baseline CSV also gives conditional points using curation class totals. At the frozen gates, both Jev configurations dominate the TESTNN historical COT point on the raw exclusion and FN counts. The evidence-loss-rate result depends on the unknown historical positive denominator. The frozen Jev gates on ESM_2 and DTCPS trade much less evidence loss for more human screening.

{metrics} · [Historical baselines](historical-gpt4-metrics.csv) · [Classification figure](frozen-classification.svg) · [Prefiltering figure](frozen-prefiltering.svg)

## Retrospective workloads and dominance

Each curve evaluates the exact observed gates on definite EXCLUDE predictions and includes a zero-exclusion point. Thresholds and retrospective outcomes describe these data. The evaluation keeps the original frozen gates for prospective comparison. Historical matching uses the FN counts and workloads observed for each review.

{zero_table}

Neither TESTNN curve yielded a nonzero workload saving at zero FN. DTCPS had 27 zero-FN exclusions with Jev-FourWay and 12 with Jev-Binary. ESM_2 and DTCPS historical workloads were beyond the full Jev curves. TESTNN matched both historical workloads with fewer raw FN under both configurations. That improvement in FN does not establish rate dominance across all allowed historical UK splits. The report counts dominance only when Work Saved is at least as high and loss at least as low, with one strict improvement. Rate-robust dominance must also hold at the minimum historical evidence-loss rate allowed by the archive.

{_budget_table(matched, results)}

{_dominance_table([r for r in tables["dominance-summary"] if r["population"] == "all_reviews"])}

[All exact points](retrospective-operating-points.csv) · [Pareto fronts](pareto-operating-points.csv) · [Matched comparisons](matched-comparisons.csv) · [All dominance summaries](dominance-summary.csv) · [Complete curves](retrospective-curves.svg) · [Matched budgets figure](matched-fn-budgets.svg)

## Pooled results and review-level variation

{_pooled_table(tables["micro-aggregate"])}

The aggregate table reports micro metrics from pooled counts. Macro means, medians, quartiles, IQR and win/tie/loss counts use one value per review. The table includes the full set, the set excluding development review TRUSTSE, and the three added reviews. An unknown historical class split stays unavailable in dependent pooled and macro metrics. Prevalence alone does not explain transfer. TESTNN (48.57% relevant) lost nearly half its evidence, ESM_2 (53.51%) lost 13–16%, and DTCPS (33.42%) lost 3–4.5%. Review protocols, annotations and article mixes also differ.

[Pooled metrics](micro-aggregate.csv) · [Macro metrics and quartiles](macro-median-iqr.csv) · [Review-level wins and losses](dataset-wins-ties-losses.csv) · [Prevalence and effectiveness](prevalence-and-effectiveness.csv)

## Binary and four-way Choice

{_table(("Review", "Jev-FourWay MAYBE_INCLUDE", "Jev-FourWay MAYBE_EXCLUDE", "Jev-Binary exclusion AUROC", "Jev-FourWay exclusion AUROC"), native_rows)}

The AUROC compares correct and incorrect exclusions among each configuration's own definite EXCLUDE predictions. Jev-FourWay had higher MCC and lower classification coverage in every review. It yielded stronger zero-FN workloads on BEHAVE and DTCPS, while Jev-Binary did so on TRUSTSE and ESM_2. TESTNN tied at zero. This is a comparison between complete configurations, which differ in prompt formulation and score as well as the number of choices.

[Native distributions](native-outcomes.csv) · [Exclusion ranking](exclusion-ranking.csv)

## Execution

{_performance_table(executions)}

The six added runs accepted {added['accepted']:,} responses in {added['session_wall_seconds']:.2f} active seconds, with {added['failed_attempts']} failures and {added['retries']} retries. Those runs used {added['input_tokens']:,} input tokens and {added['output_tokens']:,} output tokens at a reported cost of USD {_number(added['cost_usd'], 6)}. Across all five reviews, {full['accepted']:,} accepted responses cost USD {_number(full['cost_usd'], 6)} over {full['session_wall_seconds']:.2f} active seconds. The pinned returned build was `typesafe/jev-1.14-20261014`. Historical execution metrics remain unavailable. These runs establish feasibility at the observed scale.

[Execution detail](execution-summary.csv) · [Execution totals](execution-totals.csv) · [Execution figure](execution-performance.svg) · [Fingerprints](analysis-provenance.json)

{tests}

## Limits

The benchmark is aggregate and unpaired. Historical article equivalence remains unverified. TRUSTSE includes possible development overlap. BEHAVE references sometimes incorporated full-text evidence. DTCPS uses title-and-abstract decisions. ESM_2 labels come from the curation's later-stage pool. TESTNN combines introduction/conclusion decisions and snowballing, including one submitted label with a conflicting author-workbook indication. These differences limit the available comparison of transfer and screening-stage errors. The benchmark used the frozen policies without new inference or threshold tuning.
"""
