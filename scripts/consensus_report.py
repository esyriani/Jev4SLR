"""Readable tables and Work Saved frontiers for the consensus benchmark."""

from io import BytesIO
from math import ceil

from jev_screening.consensus import frontier
from scripts.consensus_tables import CONFIGS


COLORS = dict(zip(CONFIGS, ("#a04a18", "#a04a18", "#71366d", "#167178", "#2b4f9a", "#263b38")))
METRICS = (("FN", "FN", 0), ("prefiltering_loss", "Evidence loss", 1),
           ("work_saved", "Work Saved", 1), ("MCC", "MCC", 3), ("coverage", "Coverage", 1))


def format_value(value, precision, percent=False):
    if value is None:
        return "undefined"
    if percent:
        return f"{float(value):.{precision}%}"
    return f"{float(value):.{precision}f}"


def cell(row, metric, precision, percent=False):
    value = row.get(metric)
    low, high = (row.get(f"{metric}{ending}") for ending in ("_min", "_max"))
    fmt = lambda number: format_value(number, precision, percent)
    if value is not None:
        return fmt(value)
    if low is None:
        return "undefined"
    return fmt(low) if low == high else f"{fmt(low)}–{fmt(high)}"


def table(headers, rows):
    return ["| " + " | ".join(headers) + " |", "| " + " | ".join("---" for _ in headers) + " |",
            *("| " + " | ".join(str(part) for part in row) + " |" for row in rows)]


def performance(rows, group):
    fields = tuple((key, title, places, key not in ("FN", "MCC")) for key, title, places in METRICS)
    return table([group, "Configuration", *(item[1] for item in fields)],
                 [(r[group], r["configuration"], *(cell(r, key, places, pct) for key, _, places, pct in fields))
                  for r in rows])


def report(tables, cohorts, n_responses, tests):
    comparative = tables["comparative-metrics"]
    observed = {(r["dataset"], r["configuration"]): r for r in comparative}
    totals = [r for r in tables["micro-aggregates"] if r["basis"] == "observed"]
    macro = [r for r in tables["macro-median-iqr"] if r["basis"] == "observed" and r["metric"] in ("prefiltering_loss", "work_saved", "MCC", "coverage")]
    pooled = {row["configuration"]: row for row in totals if row["population"] == "all_reviews"}
    gpt, jev, binary, fourway = (pooled[name] for name in ("GPT-Consensus", "Jev-Consensus", "Jev-Binary", "Jev-FourWay"))
    lines = [
        "# Increment 11 — GPT and Jev consensus",
        "",
        f"Across {len(cohorts)} reviews, the offline analysis verified {n_responses:,} accepted Jev responses. "
        "Each consensus policy uses two article judgments. Its Work Saved measures human screening workload. "
        "The execution table records the two-call burden separately. GPT historical cost and timing are unavailable.",
        "",
        f"Jev-Consensus incurred {jev['FN']} pooled false negatives, compared with {binary['FN']} for Jev-Binary "
        f"and {fourway['FN']} for Jev-FourWay. Its Work Saved was {cell(jev, 'work_saved', 1, True)}. "
        f"GPT-Consensus incurred {gpt['FN']} false negatives at {cell(gpt, 'work_saved', 1, True)} Work Saved. "
        "The frozen comparison shows lower evidence loss for Jev and higher Work Saved for GPT across the pooled cohorts.",
        "",
        "## Primary results",
        "",
        *performance(comparative, "dataset"),
        "",
        "A range spans feasible historical class allocations. MCC and coverage use the definite classifications as "
        "specified by the benchmark evaluator. Evidence loss divides false negatives by all reference-INCLUDE articles. "
        "Work Saved divides all automatic exclusions by the full cohort.",
        "",
        "## Cross-review results",
        "",
        *performance(totals, "population"),
        "",
        "Macro means give each review equal weight. Micro metrics use pooled confusion counts. Inclusive quartiles and "
        "median, the full macro and micro results, and counts of defined values are in the accompanying CSVs. "
        "An IQR range is conservative when historical review values vary.",
        "",
        *table(["Population", "Configuration", "Measure", "Macro mean", "Median", "IQR"], [
            (r["population"], r["configuration"], r["metric"], *(cell(r, key, 3) for key in ("macro_mean", "median", "IQR")))
            for r in macro]),
        "",
    ]
    if "TESTNN" in cohorts:
        gpt = observed["TESTNN", "GPT-Consensus"]
        jev = observed["TESTNN", "Jev-Consensus"]
        binary = observed["TESTNN", "Jev-Binary"]
        four_way = observed["TESTNN", "Jev-FourWay"]
        dependency = next(row for row in tables["dependence-summary"] if row["dataset"] == "TESTNN" and
                          row["configuration"] == "Jev-Consensus" and row["reference"] == "INCLUDE")
        theoretical = next(row for row in tables["analytical-results"] if row["dataset"] == "TESTNN" and
                           row["configuration"] == "Jev-Independence")
        lines.extend([
            "## TESTNN",
            "",
            f"Jev-Consensus excluded {jev['FN']} reference-INCLUDE articles, or {cell(jev, 'prefiltering_loss', 1, True)}, "
            f"compared with {binary['FN']} for Jev-Binary and {four_way['FN']} for Jev-FourWay. "
            f"Work Saved was {cell(jev, 'work_saved', 1, True)} under Jev-Consensus, "
            f"{cell(binary, 'work_saved', 1, True)} under Jev-Binary, and {cell(four_way, 'work_saved', 1, True)} under Jev-FourWay. "
            f"GPT-Consensus excluded {gpt['FN']} reference-INCLUDE articles, for "
            f"{cell(gpt, 'prefiltering_loss', 1, True)} evidence loss and {cell(gpt, 'work_saved', 1, True)} Work Saved.",
            "",
            f"The binary arm shared {jev['FN']} of the four-way arm's {four_way['FN']} false exclusions. "
            f"The exclusion indicators among reference-INCLUDE articles had phi {cell(dependency, 'exclusion_indicator_phi', 3)}. "
            f"The independence model predicts {cell(theoretical, 'FN', 2)} false negatives, showing the effect of "
            "correlated errors. At zero FN, neither single-arm frontier nor the consensus frontier saves any work.",
            "",
        ])
    lines.extend([
        "## Conditional independence",
        "",
        "Each analytical cell is an exact expected count computed using the recorded arm marginals and the feasible "
        "reference class totals. Each deviation is empirical minus analytical, evaluated under the same scenario. "
        "MCC of expected counts is a plug-in metric. The expected value of MCC would require a model for the joint "
        "distribution of random confusion matrices.",
        "",
        *table(["Review", "Consensus", "Δ FN", "Δ TN", "Δ Evidence loss", "Δ Work Saved", "Δ MCC"], [
            (r["dataset"], r["configuration"], cell(r, "FN", 2), cell(r, "TN", 2),
             cell(r, "prefiltering_loss", 2, True), cell(r, "work_saved", 2, True), cell(r, "MCC", 3))
            for r in tables["independence-deviations"]]),
        "",
        "A positive Δ FN indicates that conditional independence understates evidence loss. A positive Δ TN indicates "
        "more overlap in correct exclusions than the independence model predicts. The dependence CSV also gives overlap, "
        "complementary exclusions, the phi coefficient where defined, and agreement including and excluding joint UK.",
        "",
        "## Retrospective operating points",
        "",
        "The observed-score grid applies the existing Jev-Binary and Jev-FourWay exclusion conditions. It includes all gate pairs and "
        "retaining everyone. The table shows the largest achievable Work Saved at zero observed FN and at the two "
        "historical single-arm GPT FN budgets. Complete matched Work Saved and evidence-loss results are in the CSV.",
        "",
        *table(["Review", "Jev configuration", "Zero FN", "At GPT-COT FN", "At GPT-SELECTION FN"], budget_rows(tables)),
        "",
        *envelope_notes(tables, cohorts),
        "",
        "## Historical comparator and evidence limits",
        "",
        "The separately labeled BERNOULLI-GPT workbook reported three inconsistent thresholds across the source materials "
        "and stored a classified fraction labeled WS. The historical replay uses its original coding and includes a separate "
        "reconstruction of Work Saved. The GPT consensus evaluation uses the archived confidence-filtered outcomes and keeps "
        "the BEHAVE reference conflict and unidentified labels visible. Jev uses the original frozen reference snapshots. "
        "The comparison uses aggregate review metrics across model families. Historical article-level equivalence and "
        "reference-stage independence remain unverified. TRUSTSE includes development overlap.",
        "",
        "### Artifacts",
        "",
        "- [Complete metrics](comparative-metrics.csv) and [cross-review aggregates](micro-aggregates.csv)",
        "- [Work Saved and evidence loss plots](work-saved-evidence-loss.png), [matched operating points](matched-retrospective-comparisons.csv), and [robust matches against GPT](matched-historical-sensitivity-summary.csv)",
        "- [Historical confidence-weighted comparator](historical-confidence-weighted-comparator.csv) and [UK sensitivity](historical-uk-sensitivity.csv)",
        "- [Conditional dependence](dependence-summary.csv), [independence deviations](independence-deviations.csv), and [execution burden](execution-burden.csv)",
        "- [Methodology and historical provenance](methodology-and-provenance.md)",
        "",
    ])
    if tests:
        passed = tests["tests"] - tests["failures"] - tests["errors"] - tests["skipped"]
        lines.extend(["## Automated verification", "",
                      f"{passed} passed, {tests['failures']} failed, {tests['errors']} errors, and {tests['skipped']} skipped. "
                      "[JUnit results](automated-tests.xml)", ""])
    return "\n".join(lines)


def budget_rows(tables):
    lookups = {(r["dataset"], r["configuration"], r["target"]): r
               for r in tables["matched-retrospective-comparisons"]
               if r["target"] in ("zero_FN", "GPT-COT", "GPT-SELECTION")}
    for dataset, config, target in lookups:
        if target == "zero_FN":
            yield dataset, config, *(format_value(lookups[dataset, config, name]["max_work_saved_at_FN_budget"], 1, True)
                                    for name in ("zero_FN", "GPT-COT", "GPT-SELECTION"))


def envelope_notes(tables, cohorts):
    envelope = tables["retrospective-single-vs-consensus-envelope"]
    best_by_review = []
    crossings = 0
    for dataset in cohorts:
        rows = [row for row in envelope if row["dataset"] == dataset]
        best = max(rows, key=lambda row: (row["extra_exclusions_with_consensus"], -row["FN_budget"]))
        crossings += best["extra_exclusions_with_consensus"] > 0 and any(r["extra_exclusions_with_consensus"] < 0 for r in rows)
        delta = best["consensus_max_work_saved"] - best["best_single_max_work_saved"]
        best_by_review.append((dataset, best["FN_budget"], best["extra_exclusions_with_consensus"],
                               format_value(100 * delta, 1)))
    yield f"The retrospective curves cross in {crossings} of {len(cohorts)} reviews, with advantages shifting between consensus and the better single arm across FN budgets. The table gives the largest paired gain in each review."
    yield ""
    yield from table(["Review", "FN budget", "Extra exclusions", "Work Saved gain (percentage points)"], best_by_review)


def plots(curves, reviews):
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.figure import Figure
    from matplotlib.lines import Line2D

    rows = ceil(len(curves) / 2)
    figure = Figure(figsize=(12, 3.15 * rows + 0.7), layout="constrained")
    FigureCanvasAgg(figure)
    panels = list(figure.subplots(rows, 2, squeeze=False).flat)
    for panel, (dataset, results) in zip(panels, curves.items()):
        panel.set_title(dataset, loc="left", fontweight="bold")
        panel.set(xlabel="Prefiltering evidence loss (%)", ylabel="Work Saved (%)", xlim=(-1.5, 101.5), ylim=(-2.5, 102.5))
        panel.grid(alpha=0.2)
        for name, points in results.items():
            matrix = points[0].matrix
            ordered = sorted(frontier(points), key=lambda item: item[1])
            if matrix.positives:
                loss, saved = zip(*((100 * fn / matrix.positives, 100 * x / matrix.evaluated) for x, fn in ordered))
                panel.step(loss, saved, where="post", color=COLORS[name],
                           linewidth=2.1 if name == CONFIGS[5] else 1.1, alpha=0.85)
                panel.scatter(loss, saved, s=7, color=COLORS[name])
        for name, marker in zip(CONFIGS, ("s", "^", "D", "o", "o", "o")):
            coords = sorted({(100 * float(m.fn / m.positives), 100 * float((m.tn + m.fn) / m.evaluated))
                             for m in reviews[dataset][name] if m.positives})
            if coords:
                x, y = zip(*coords)
                panel.plot(x, y, color=COLORS[name], linewidth=2, zorder=4)
                center = len(x) // 2
                panel.scatter(x[center], y[center], marker=marker, s=35, color=COLORS[name], edgecolors="white", zorder=5)
        expected = sorted({(100 * float(m.fn / m.positives), 100 * float((m.tn + m.fn) / m.evaluated))
                           for m in reviews[dataset]["GPT-Independence"] if m.positives})
        if expected:
            ex, ey = zip(*expected)
            panel.plot(ex, ey, "--", color="#666666", linewidth=1.4)
            panel.scatter(ex[0], ey[0], marker="x", color="#666666", s=30)
    for panel in panels[len(curves):]:
        panel.axis("off")
    handles = [Line2D([0], [0], linewidth=0 if name.startswith("GPT") else 1.8, marker=marker,
                      color=COLORS[name], label=name) for name, marker in
               zip(CONFIGS, ("s", "^", "D", "o", "o", "o"))]
    handles.append(Line2D([0], [0], linestyle="--", marker="x", color="#666666", label="GPT independence"))
    figure.legend(handles=handles, loc="outside upper center", ncols=4, frameon=False)
    artifacts = {}
    for extension in ("png", "svg"):
        data = BytesIO()
        figure.savefig(data, format=extension, dpi=170, metadata={"Date": None} if extension == "svg" else {})
        artifacts[f"work-saved-evidence-loss.{extension}"] = data.getvalue()
    return artifacts
