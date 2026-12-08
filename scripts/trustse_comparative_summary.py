"""Figures and completion report for the TRUSTSE aggregate benchmark."""

import io
from datetime import datetime
from decimal import Decimal
from xml.etree import ElementTree

STYLES = {("Jev", "Jev-Binary"): ("#136b79", "o"),
          ("Jev", "Jev-FourWay"): ("#8a477d", "D"),
          ("GPT-4-Turbo", "COT"): ("#97532c", "X"),
          ("GPT-4-Turbo", "SELECTION"): ("#785f1c", "P")}


def _key(row):
    return row["family"], row["configuration"]


def _name(row):
    return " ".join(_key(row))


def _xy(row):
    return row["corpus_prefiltering_loss"], row["corpus_work_saved"]


def _finish(figure, pyplot):
    with io.BytesIO() as stream:
        figure.savefig(stream, format="png", dpi=180, facecolor="white")
        pyplot.close(figure)
        return stream.getvalue()


def plot(tables):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot
    from matplotlib.ticker import PercentFormatter

    files = {}
    frozen = tables["frozen-policy-effectiveness"]
    historical = tables["historical-gpt4-metrics"]
    for name, retrospective in (("frozen-policy-comparison", False), ("retrospective-tradeoffs", True)):
        figure, axes = pyplot.subplots(1, 2, figsize=(13, 5.7))
        base = tables["retrospective-operating-points"] if retrospective else frozen
        scale = base + historical if retrospective else base
        for index, axis in enumerate(axes):
            if retrospective:
                for config in ("Jev-Binary", "Jev-FourWay"):
                    color, marker = STYLES["Jev", config]
                    cohort = [row for row in base if row["configuration"] == config]
                    pareto = sorted((row for row in cohort if row["nondominated_within_configuration"]), key=_xy)
                    axis.scatter(*zip(*map(_xy, cohort)), color=color, alpha=.30, marker=marker, s=21)
                    axis.plot(*zip(*map(_xy, pareto)), color=color, marker=marker, markersize=4,
                              linewidth=1.5, label=f"{config} frontier")
                markers = historical
            else:
                markers = frozen
            for row in markers:
                color, marker = STYLES[_key(row)]
                axis.scatter(*_xy(row), color=color, marker=marker, s=91, label=_name(row), zorder=5)
            if index == 0:
                xmax = max(_xy(row)[0] for row in scale)
                ymax = max(_xy(row)[1] for row in scale)
                axis.set(xlim=(-.011, xmax + .044), ylim=(-.016, ymax + .066))
            else:
                axis.set(xlim=(-.004, .065), ylim=(-.008, .24 if retrospective else .13))
            axis.set(title="Full operating range" if index == 0 else "Low evidence loss", xlabel="Prefiltering evidence loss")
            axis.xaxis.set_major_formatter(PercentFormatter(1))
            axis.yaxis.set_major_formatter(PercentFormatter(1))
            axis.spines[["right", "top"]].set_visible(False)
            axis.grid(color="#dce4eb", alpha=.8)
        axes[0].set_ylabel("Work Saved")
        title = "TRUSTSE retrospective Work Saved–evidence loss curves" if retrospective else "TRUSTSE frozen-policy comparison"
        figure.suptitle(title, x=.077, ha="left", fontsize=18, fontweight="bold")
        handles, labels = axes[0].get_legend_handles_labels()
        figure.legend(handles, labels, loc="upper center", bbox_to_anchor=(.52, .90), ncol=4, frameon=False)
        caption = ("Faint marks show all observed Jev gates. Lines connect nondominated points. GPT-4-Turbo has two archived operating points."
                   if retrospective else "Jev thresholds were frozen before inference. Both panels use the same aggregate results.")
        figure.text(.077, .033, caption)
        figure.subplots_adjust(left=.078, right=.981, top=.77, bottom=.15, wspace=.2)
        files[name + ".png"] = _finish(figure, pyplot)
    return files


def percentage(value):
    return "undefined" if value is None else f"{value:.2%}"


def _usage(value):
    return "unreported" if value is None else format(value, ",")


def _test_summary(path):
    if not path:
        return ""
    root = ElementTree.parse(path).getroot()
    suites = [root] if root.tag == "testsuite" else root.findall("testsuite")
    passed = sum(int(suite.get("tests", "0")) - int(suite.get("skipped", "0")) for suite in suites)
    if not passed or any(int(suite.get("failures", "0")) + int(suite.get("errors", "0")) for suite in suites):
        raise ValueError("The archived benchmark test report must show a passing suite.")
    return f"The complete automated suite passed **{passed} tests** with MockJev and mocked HTTP. [Test evidence](automated-tests.xml)"


def completion(tables, overlap, test_report=None):
    results = tables["frozen-policy-effectiveness"]
    execution = tables["execution-summary"]
    labels = ("TP", "TN", "FP", "FN", "UK", "UK_POS", "UK_NEG")
    matrix = "\n".join(f"| {_name(row)} | " + " | ".join(str(row[name]) for name in labels)
                       + f" | {percentage(row['corpus_work_saved'])} | {percentage(row['corpus_prefiltering_loss'])} |"
                       for row in results)
    sizes = tables["matched-fn-budgets"]
    budgets = "\n".join(f"| {config} | " + " | ".join(
        f"{row['N_automatic_exclusions']} ({percentage(row['corpus_work_saved'])}), {row['FN']} FN"
        for row in sizes if row["configuration"] == config) + " |" for config in ("Jev-Binary", "Jev-FourWay"))
    targets = "\n".join(
        f"| {r['configuration']} | GPT-4-Turbo {r['gpt4_prompt']} | {r['target_exclusions']} | "
        + (f"{r['N_automatic_exclusions']} | {r['FN']} ({percentage(r['corpus_prefiltering_loss'])}) |"
           if r["feasible"] else "infeasible | — |") for r in tables["matched-work-saved"])
    winners = {source: [f"{row['configuration']} over GPT-4-Turbo {row['gpt4_prompt']}"
                        for row in tables["dominance-comparisons"] if row["policy_source"] == source and row["jev_dominates_gpt4"]]
               for source in ("frozen_before_benchmark", "retrospective_best_at_gpt4_FN")}
    retrospective = ", ".join(winners["retrospective_best_at_gpt4_FN"]) or "none"
    frozen_winners = ", ".join(winners["frozen_before_benchmark"])
    frozen_dominance = (f"Frozen Jev policies dominate these historical points — {frozen_winners}."
                        if frozen_winners else "Neither frozen Jev policy Pareto-dominates either historical operating point.")
    unseen = [row for row in tables["supplementary-unseen-effectiveness"] if row["population"] == "no_identified_development_overlap"]
    unseen_table = "\n".join(f"| {row['configuration']} | {row['N_expected']} | {row['N_positive']} | "
                             f"{row['N_automatic_exclusions']} ({percentage(row['corpus_work_saved'])}) | "
                             f"{row['FN']} ({percentage(row['corpus_prefiltering_loss'])}) |" for row in unseen)
    start = min(datetime.fromisoformat(row["started_utc"]) for row in execution)
    end = max(datetime.fromisoformat(row["ended_utc"]) for row in execution)
    wall = (end - start).total_seconds()
    accepted = sum(row["accepted"] for row in execution)
    retries = sum(row["retries"] for row in execution)
    failures = sum(row["failed_attempts"] for row in execution)
    total = {name: sum((row[name] or Decimal(0)) for row in execution) if any(row[name] is not None for row in execution) else None
             for name in ("input_tokens", "output_tokens", "cost_usd")}
    usages = "\n".join(f"| {row['configuration']} | {row['accepted']} | {row['session_wall_seconds']:.2f} | "
                       f"{row['accepted_articles_per_second']:.2f} | {_usage(row['input_tokens'])} | {_usage(row['output_tokens'])} | "
                       f"{_usage(row['cost_usd'])} |" for row in execution)
    binary, four_way = (next(r for r in results if _key(r) == ("Jev", name)) for name in ("Jev-Binary", "Jev-FourWay"))
    interpretation = ("The frozen binary policy saved more work and lost less evidence than the frozen four-way policy."
                      if binary["N_automatic_exclusions"] > four_way["N_automatic_exclusions"] and binary["FN"] < four_way["FN"]
                      else "The frozen binary and four-way tradeoff is shown in the table.")
    selection = next(row for row in results if _key(row) == ("GPT-4-Turbo", "SELECTION"))
    budget_by_configuration = {(row["configuration"], row["maximum_FN"]): row["N_automatic_exclusions"] for row in sizes}
    binary_leads = all(budget_by_configuration["Jev-Binary", cap] > budget_by_configuration["Jev-FourWay", cap] for cap in (0, 5, 33))
    comparison = ("Jev-Binary led Jev-FourWay at all three retrospective budgets." if binary_leads
                  else "The matched budgets show where each Jev configuration saved more work.")
    return f"""# Increment 9 — Aggregate TRUSTSE benchmark

The approved cohort contains 530 articles with 109 INCLUDE and 421 EXCLUDE reference labels. Historical GPT-4-Turbo equivalence is supported by curation provenance and identical aggregate totals. Article-level equivalence remains unverified. Both stored reference columns come from the original workbook's benchmark inclusion annotation. Its screening-stage interpretation remains uncertain. The comparison uses descriptive aggregates.

## Frozen-policy results

Jev-Binary used exclusion probability ≥ 0.91. Jev-FourWay used top-two margin ≥ 0.46. The exact inclusive thresholds were fixed in Increment 8C.

| Configuration | TP | TN | FP | FN | UK | UK_POS | UK_NEG | Work Saved | Evidence loss |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
{matrix}

{frozen_dominance} {interpretation} Classification coverage varies across the four points, so interpret MCC and the other definite-outcome metrics alongside coverage. [Full metric table](frozen-policy-effectiveness.csv) · [Frozen comparison plot](frozen-policy-comparison.png)

## Retrospective tradeoffs

The table reports the most automatic exclusions within each budget. The false-negative count at the chosen boundary can be below the budget.

| Jev configuration | At most 0 FN | At most 5 FN | At most 33 FN |
| --- | --- | --- | --- |
{budgets}

| Jev configuration | Historical Work Saved target | Target exclusions | Achieved exclusions | Minimum evidence loss |
| --- | --- | ---: | ---: | --- |
{targets}

Retrospective Jev dominance over historical GPT-4-Turbo occurs for **{retrospective}**. These boundaries describe the observed benchmark curves. The frozen policies above supply the prespecified comparison. [All boundaries](retrospective-operating-points.csv) · [Pareto comparisons](dominance-comparisons.csv) · [Retrospective plot](retrospective-tradeoffs.png)

## Supplementary analysis without identified development overlap

The full cohort includes {sum(overlap.values())} records linked or potentially linked to development. The supplementary subset excludes the 8A verified matches, ambiguous counterparts, and additional exact normalized DOI or title aliases. These are Jev-only metrics under the same frozen thresholds.

| Configuration | Articles | INCLUDE references | Work Saved | Evidence loss |
| --- | ---: | ---: | --- | --- |
{unseen_table}

[Overlap evidence](development-overlap.csv) · [Full supplementary results](supplementary-unseen-effectiveness.csv)

## Execution

All requests used the recorded concurrency 8. The benchmark accepted **{accepted:,} predictions** in **{wall:.2f} seconds** from first session start to last session end, with {retries} retries and {failures} failed attempts. Reported API usage totals **{_usage(total['input_tokens'])} input tokens**, **{_usage(total['output_tokens'])} output tokens**, and **USD {_usage(total['cost_usd'])}**.

| Configuration | Accepted | Session seconds | Accepted per second | Input tokens | Output tokens | API cost (USD) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
{usages}

{_test_summary(test_report)}

[Execution telemetry summary](execution-summary.csv) · [Article-level predictions](article-predictions.csv) · [Frozen policy manifest](frozen-policy-manifest.json)

## Conclusion

The frozen binary policy excluded {binary['N_automatic_exclusions']} articles with {binary['FN']} FN. Historical GPT-4-Turbo SELECTION excluded {selection['N_automatic_exclusions']} with {selection['FN']} FN. This quantifies the evidence-preservation benefit at nearly the same workload in this corpus. {comparison} The retrospective dominance findings describe achievable tradeoffs in these data. The prespecified policies have the separate frozen effectiveness results above.
"""
