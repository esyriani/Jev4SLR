"""Render the versioned 8C policy evidence and comparative benchmark plan."""

import io
from collections import defaultdict

from jev_screening.exclusion_policy import CONFIDENCE, FORMULAS, PROBABILITY, TOP_TWO

SCORE_LABELS = {
    PROBABILITY: "Exclusion probability",
    CONFIDENCE: "Derived confidence",
    "inclusion_exclusion_margin": "Inclusion–exclusion margin",
    TOP_TWO: "Top-two margin",
    "directional_margin": "Directional margin",
    "non_exclusion_margin": "Non-exclusion margin",
}


def plot_frontiers(points, selected):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import PercentFormatter

    styles = {
        ("Jev-Binary", PROBABILITY): ("#126172", "o", "-"),
        ("Jev-FourWay", PROBABILITY): ("#9d4f34", "s", "--"),
        ("Jev-FourWay", "inclusion_exclusion_margin"): ("#478070", "^", ":"),
        ("Jev-FourWay", TOP_TWO): ("#732e80", "D", "-"),
        ("Jev-FourWay", "directional_margin"): ("#a47826", "v", "--"),
        ("Jev-FourWay", "non_exclusion_margin"): ("#596999", "P", ":"),
    }
    figure, axes = plt.subplots(1, 3, figsize=(14.6, 5.6), sharex=True, sharey=True)
    for sample, axis in zip(("D1", "D2", "pooled"), axes):
        for (config, score), (color, marker, line) in styles.items():
            frontier = sorted((r for r in points if (r["sample"], r["configuration"], r["score"]) == (sample, config, score)),
                              key=lambda r: (r["prefiltering_loss"], r["work_saved"]))
            axis.plot([row["prefiltering_loss"] for row in frontier], [row["work_saved"] for row in frontier],
                      color=color, marker=marker, linestyle=line, markersize=3.6, linewidth=1.5,
                      label=f"{config} {SCORE_LABELS[score].lower()}")
        axis.set_title(f"{sample.capitalize()} · {60 if sample == 'pooled' else 30} articles", loc="left", fontweight="bold")
        axis.set_xlabel("Prefiltering evidence loss")
        axis.xaxis.set_major_formatter(PercentFormatter(1))
        axis.yaxis.set_major_formatter(PercentFormatter(1))
        axis.spines[["right", "top"]].set_visible(False)
        axis.grid(color="#dbe3e9", alpha=.8)
    # The chosen policies can coincide at zero loss and five exclusions.
    for config, (score, outcome) in selected.items():
        values = outcome.metrics()
        axes[-1].scatter(values["prefiltering_loss"], values["work_saved"], s=74 if config == "Jev-Binary" else 43,
                         facecolors="none", edgecolors=styles[config, score][0], linewidth=1.7, zorder=6)
    axes[0].set_ylabel("Work Saved")
    figure.suptitle("TRUSTSE exclusion-score frontiers", x=.075, y=.97, ha="left", fontweight="bold", fontsize=18)
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="upper center", bbox_to_anchor=(.51, .90), ncol=3, frameon=False)
    figure.text(.075, .035, "Retrospective development boundaries. Rings mark the pooled zero-FN selections. Curves can overlap.")
    figure.subplots_adjust(left=.075, right=.98, top=.765, bottom=.15, wspace=.15)
    with io.BytesIO() as stream:
        figure.savefig(stream, format="png", dpi=175, facecolor="white")
        plt.close(figure)
        return stream.getvalue()


def percentage(value):
    return "undefined" if value is None else f"{value:.2%}"


def write_narrative(tables, manifest, tests=None):
    policies = {row["configuration"]: row for row in manifest["policies"]}
    overlap = manifest["development_exclusion_overlap"]
    budgets = defaultdict(list)
    for row in tables["matched-fn-budgets"]:
        budgets[row["configuration"], row["score"]].append(row)
    diagnostics = {(row["sample"], row["configuration"], row["score"]): row
                   for row in tables["exclusion-score-diagnostics"]}
    comparisons = []
    transfer = defaultdict(list)
    for row in tables["threshold-transfer"]:
        transfer[row["configuration"], row["score"]].append(row)
    transfers = []
    for (config, score), rows in budgets.items():
        auc = diagnostics["pooled", config, score]["AUROC"]
        comparisons.append(f"| {config} | {SCORE_LABELS[score]} | "
                           + " | ".join(str(r["observed_exclusions"]) for r in rows)
                           + f" | {'undefined' if auc is None else format(auc, '.3f')} |")
        values = []
        for row in transfer[config, score]:
            threshold = row["training_threshold_exact"] or "no prefiltering"
            saved = row["transfer_N_automatic_exclusions"]
            fn = row["transfer_FN"]
            values.append(f"{threshold} → {saved} excluded, {fn} FN")
        transfers.append(f"| {config} | {SCORE_LABELS[score]} | {' | '.join(values)} |")
    budgets_table, transfer_table = "\n".join(comparisons), "\n".join(transfers)
    frozen_lines = []
    for config, row in policies.items():
        point = row["development_metrics"]
        threshold = row["threshold_exact"] or "no prefiltering"
        counts = " | ".join(str(point[k]) for k in ("TP", "TN", "FP", "FN", "UK", "UK_POS", "UK_NEG"))
        frozen_lines.append(f"| {config} | {SCORE_LABELS[row['score']]} | {threshold} | {counts} | "
                            f"{percentage(point['work_saved'])} | {percentage(point['coverage'])} |")
    frozen_table = "\n".join(frozen_lines)
    split_frozen = {(row["sample"], row["configuration"]): row for row in tables["frozen-policy-effectiveness"]}
    known = sum(row["preliminary_verified"] for row in tables["matched-fn-budgets"])
    total = len(tables["matched-fn-budgets"])
    verification = f"The stored predictions reproduced **{known} of {total}** preliminary exclusion counts."
    historical = "\n".join(
        f"| {r['prompt']} | {r['TN'] + r['FN']}/530 | {r['FN']}/109 | {percentage(r['retention_recall'])} |"
        for r in tables["historical-gpt4-metrics"])
    formulas = "\n".join(f"| {count} | {SCORE_LABELS[score]} | \u0060{formula}\u0060 |"
                         for count, definitions in FORMULAS.items() for score, formula in definitions.items())
    shortlist = " and ".join(f"{name} {SCORE_LABELS[row['score']].lower()} at {row['threshold_exact'] or 'no prefiltering'}"
                            for name, row in policies.items())
    top_two_exclusions = budgets["Jev-FourWay", TOP_TWO][0]["observed_exclusions"]
    probability_exclusions = budgets["Jev-FourWay", PROBABILITY][0]["observed_exclusions"]
    stratum_binary = diagnostics["pooled", "Jev-Binary", PROBABILITY]["N_definite_EXCLUDE"]
    stratum_four_way = diagnostics["pooled", "Jev-FourWay", PROBABILITY]["N_definite_EXCLUDE"]
    test_line = (f"The complete automated suite passed **{tests['passed']} tests** using MockJev and mocked HTTP."
                 if tests else "The offline replay does not embed a test run.")
    return {
        "exclusion-score-definitions.md": f"""# Exclusion score definitions

Only definite EXCLUDE under the existing zero-cutoff policy is eligible. The probabilities are the original native probabilities parsed exactly from stored decimal values. The exclusion gate includes equality at the cutoff and keeps tied observations together.

| Choice options | Score | Exact formula |
| ---: | --- | --- |
{formulas}

Derived confidence for both configurations is a strictly increasing affine transform of p_E on the definite EXCLUDE stratum. Its exact transformed cutoffs give the same exclusion sets, ties and AUROC as exclusion probability. The report verifies the transforms and uses probability as the representative of each equivalent pair. Jev-Binary's historical symmetric confidence uses p_I. It equals the p_E expression when the two probabilities sum to one, as they do in these stored development predictions. The formulas remain distinct when independent rounding makes their sum differ from one.

The other four-way scores depend on how probability is allocated among the remaining outcomes. They are not generally affine transforms of exclusion probability. Directional and non-exclusion margins can be negative. Boundaries come from observed scores among definite EXCLUDE decisions. An explicit no-prefiltering point covers the all-retained option above the observed score range.

The versioned exclusion-only policy retains definite INCLUDE for validation at every threshold. It sends MAYBE and below-cutoff EXCLUDE to screening as UK. Failed, pending, missing and invalid predictions go to screening under their own statuses. The legacy symmetric evaluator can also abstain on definite INCLUDE. At equivalent exclusion cutoffs both policies have the same automatic exclusions, Work Saved and evidence loss. The routing of definite INCLUDE can change classification metrics and coverage.
""",
        "policy-selection-report.md": f"""# TRUSTSE exclusion-score selection

{verification} Each pooled development cap uses 60 articles including 30 human INCLUDE. The values under caps 0–3 are the maximum exclusion counts, including any false negatives within the cap. AUROC measures correct exclusions among the {stratum_binary} Jev-Binary and {stratum_four_way} Jev-FourWay definite EXCLUDE predictions. Work Saved and evidence loss use the entire development population.

| Configuration | Score | 0 FN | 1 FN | 2 FN | 3 FN | Correct-exclusion AUROC |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
{budgets_table}

## Exact threshold transfer

Each cell gives the training threshold and the outcome when applied unchanged to the other 30-article split. The training optimum maximizes exclusions at zero observed FN and prefers the lowest qualifying observed score. The CSV includes training and target metrics and membership. Both samples contributed to earlier development.

| Configuration | Score | D1 → D2 | D2 → D1 |
| --- | --- | --- | --- |
{transfer_table}

## Frozen pooled policies

| Configuration | Score | Threshold | TP | TN | FP | FN | UK | UK_POS | UK_NEG | Work Saved | Coverage |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{frozen_table}

Under the frozen thresholds, Jev-Binary excluded {split_frozen['D1', 'Jev-Binary']['TN']} articles on D1 and {split_frozen['D2', 'Jev-Binary']['TN']} on D2. Jev-FourWay excluded {split_frozen['D1', 'Jev-FourWay']['TN']} on D1 and {split_frozen['D2', 'Jev-FourWay']['TN']} on D2. Neither excluded a reference-INCLUDE article on either split. [Frozen effectiveness by split](frozen-policy-effectiveness.csv)

The Jev-FourWay top-two margin excluded {top_two_exclusions} articles at pooled zero FN, compared with {probability_exclusions} for exclusion probability. The Jev-FourWay probability and inclusion–exclusion margins reached the same counts at all four caps, with differing exact boundaries. Directional margin did better at the one-FN cap than top-two margin. The pooled conservative result and threshold transfer govern the selection.

The selected sets share **{len(overlap['intersection'])}** correct exclusions. Jev-Binary's unique IDs are {', '.join(key[:8] for key in overlap['Jev-Binary_only']) or 'none'}, and Jev-FourWay's are {', '.join(key[:8] for key in overlap['Jev-FourWay_only']) or 'none'}. Their union contains **{len(overlap['union'])}** articles. This complementarity is descriptive. Each frozen policy will be evaluated individually.

[Threshold transfer](threshold-transfer.csv) · [All exact points](exact-operating-points.csv) · [Pareto curves](work-saved-evidence-loss.png) · [Exclusion membership](selected-exclusion-sets.csv)
""",
        "increment-9-execution-plan.md": f"""# Increment 9 — Planned aggregate TRUSTSE comparison

Evaluate the two frozen policies on the 530 approved complete-text curation records with 109 INCLUDE and 421 EXCLUDE references. Verify the curation dataset and eligible membership hashes against the frozen manifest. The 8A curation mapping verified 59 of the 60 development counterparts and found one ambiguous counterpart. Disclose this overlap, and report agreement with the source workbook's benchmark annotation. Matching provenance and aggregate counts support historical comparison with article-level equivalence unverified. [Development overlap evidence](../8a-trustse-alignment/development-data-overlap.csv)

Prepare one pinned Jev request per article and configuration using the manifest's exact prompt and ordered native outcomes. Verify title and abstract only in the article state. Keep the references local. Obtain explicit live authorization before the benchmark. Preserve accepted raw evidence, report the returned build and execution coverage, and send failed, missing, pending or invalid cases to human screening. Keep one accepted outcome per article and configuration.

## A. Frozen-policy aggregate comparison

Apply the frozen thresholds as recorded, inclusive of equality. Compare all conventional and operational metrics with the two archived GPT-4-Turbo points. Use the expected corpus denominator for operational Work Saved and all 109 known positives for operational evidence loss. Preserve valid-reference-only denominators for the existing classified-outcome metrics and report any incomplete execution separately.

| GPT-4-Turbo | Work Saved | Evidence loss | Retention recall |
| --- | --- | --- | ---: |
{historical}

## B. Retrospective tradeoff comparison

Enumerate distinct eligible score boundaries and the no-prefiltering point on the benchmark, keeping tied groups intact. Show the complete Jev Work Saved–evidence loss curves and both historical aggregate points. Report the maximum Work Saved among thresholds with at most 0, 5 or 33 false negatives. These caps correspond to 0, 5/109 and 33/109 evidence loss.

Also report minimum evidence loss at Work Saved of at least 46/530 and 259/530, with missing feasible points marked explicitly. A Jev point Pareto-dominates a historical point when its Work Saved is at least as high and its evidence loss is at most as high, with at least one strict improvement. Identify any such point separately for the frozen and retrospective analyses.

Retrospective results describe achievable operating points after observation. The primary comparison uses the policy frozen beforehand. Both D1 and D2 informed development, and the full benchmark has overlap. The study makes aggregate comparisons only. [Frozen manifest](frozen-policy-manifest.json) · [Recomputed historical metrics](historical-gpt4-metrics.csv)
""",
        "completion-report.md": f"""# Increment 8C completion report

Froze **{shortlist}**. {verification} The selected thresholds are inclusive and were determined from the 60 saved development articles. The underlying symmetric evaluator reproduced the saved 8B zero-cutoff outputs.

See the [policy selection report](policy-selection-report.md) for all six budget profiles, exclusion discrimination, transfer, and frozen classification metrics. The [manifest](frozen-policy-manifest.json) fingerprints the source predictions, development samples, prompts, model build, native definitions, routing rules, and exact thresholds.

The two policies share {len(overlap['intersection'])} exclusions. Jev-Binary alone excludes {len(overlap['Jev-Binary_only'])}, and Jev-FourWay alone excludes {len(overlap['Jev-FourWay_only'])}. The conservative development results do not establish future zero evidence loss.

{test_line} Zero live API requests were made. Increment 9 has a [frozen-policy and retrospective evaluation plan](increment-9-execution-plan.md) for the approved 530-article benchmark.
""",
    }
