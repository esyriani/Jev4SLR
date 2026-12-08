"""Offline comparisons and development operating points for Increment 6A."""

import csv
import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from itertools import product
from pathlib import Path

from jev_screening import evaluation as policy, evaluation_reports as reports, experiment_db as store, experiments, screening
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.operating_points import best_observed, no_prefiltering, nondominated, observed_points
from scripts.prefilter_trustse import CONFIGURATIONS, MANIFEST, SAMPLES, TREATMENTS, sample_provenance
from jev_screening.screening_analysis import ranking_diagnostics, compatible_builds, distribution, pool_confusion, returned_builds
from jev_screening.study_provenance import digest
from scripts.validate_trustse import DESCRIPTIVE

POINTS = ("native", *DESCRIPTIVE)
CONTRASTS = tuple((parent, child) for child, (parent, _, _) in TREATMENTS.items())
DELTAS = (*reports.PROBABILITY_FIELDS, "native_confidence", "derived_confidence")
TEXT = ("title", "abstract")


def _context(sample, config, result, point="native"):
    fields = (*reports.CONTEXT_FIELDS, *reports.POLICY_FIELDS, *reports.REFERENCE_PROVENANCE_FIELDS,
              "prompt_sha256", "experiment_input_sha256", "predictions_sha256")
    return {"sample": sample, "configuration": config, "analysis_point": point,
            **{field: result.summary[field] for field in fields},
            "returned_builds": "|".join(sorted(build or "unreported" for build in returned_builds(result)))}


def accepted_execution(db, manifest, output, *, sessions=()):
    durations = defaultdict(list)
    timing_file = output / "execution.jsonl"
    if timing_file.exists():
        for line in timing_file.read_text(encoding="utf-8").splitlines():
            record = json.loads(line)
            durations[record["experiment_id"]].append(record["wall_seconds"])
    for record in sessions:
        durations[record["experiment_id"]].append(record["wall_seconds"])
    summaries = []
    for name, plan in manifest["plans"].items():
        accepted = experiments.selected_attempts(db, name)
        if accepted.keys() != plan["request_sha256"].keys() or any(
                row["status"] != "ok" or row["http_status"] != 200 or not row["response_id"]
                or row["response_id"].startswith("mock-") or not row["response_json"]
                or digest(row["request_json"]) != plan["request_sha256"][key] for key, row in accepted.items()):
            raise ValueError(f"{name} needs 30 accepted live predictions matching the frozen requests. Check status and resume if needed.")
        attempts = db.execute("SELECT * FROM jev_attempts WHERE experiment_id=?", (name,)).fetchall()
        builds = {row["model_returned"] or "unreported" for row in accepted.values()}
        record = {"experiment_id": name, "parent_experiment": plan["parent_experiment"], "sample": plan["sample"],
                  "sample_id": plan["config"]["sample"], "backend": plan["config"]["backend"],
                  "prompt_sha256": plan["prompt_sha256"], "experiment_input_sha256": plan["experiment_input_sha256"],
                  "references_sha256": manifest["development_samples"][plan["sample"]]["references_sha256"],
                  "model_requested": plan["config"]["model"], "expected_returned_build": plan["expected_returned_build"],
                  "returned_builds": "|".join(sorted(builds)), "expected_build_matched": builds == {plan["expected_returned_build"]},
                  "providers": "|".join(sorted({row["provider"] or "unreported" for row in accepted.values()})),
                  "attempts": len(attempts), "accepted": len(accepted),
                  "failed_attempts": sum(row["status"] != "ok" for row in attempts),
                  "retries": sum(row["attempt"] > 1 for row in attempts),
                  "wall_seconds": sum(durations[name]) if durations[name] else None}
        record.update({f"http_latency_ms_{key}": value for key, value in distribution(
            row["latency_ms"] for row in accepted.values() if row["latency_ms"] is not None).items()})
        for field in ("input_tokens", "output_tokens", "cost_usd"):
            values = [Decimal(row[field]) for row in attempts if row[field] is not None]
            record.update({field: sum(values) if values else None, f"{field}_reported_attempts": len(values)})
        if not record["expected_build_matched"]:
            print(f"Warning: {name} returned {record['returned_builds']}; expected {plan['expected_returned_build']}.")
        summaries.append(record)
    return summaries


def _load(database, output):
    manifest = json.loads((output / MANIFEST).read_text(encoding="utf-8"))
    data = {}
    with store.open_database(database, writable=False) as db:
        if sample_provenance(db, database.parent) != manifest["development_samples"]:
            raise ValueError("TRUSTSE sample provenance differs from the frozen plan.")
        execution = accepted_execution(db, manifest, output)
        for sample, (_, suffix) in SAMPLES.items():
            for config in CONFIGURATIONS:
                name = config + suffix
                controlled = any(config in pair for pair in CONTRASTS)
                for point in POINTS:
                    result = reports.evaluate(db, name, None if point == "native" else Decimal(point),
                                              include_text=point == "native", include_requests=controlled)
                    reports.require_complete([result])
                    fields = manifest["historical_fingerprints"].get(name)
                    if fields is None:
                        plan = manifest["plans"][name]
                        fields = {"experiment_input_sha256": plan["experiment_input_sha256"],
                                  "prompt_sha256": plan["prompt_sha256"],
                                  "references_sha256": manifest["development_samples"][sample]["references_sha256"]}
                    if any(result.summary[key] != value for key, value in fields.items()) or result.summary["backend"] != "openrouter":
                        raise ValueError(f"{name} predictions or provenance differ from the frozen evidence.")
                    data[sample, config, point] = result
                native, zero = (data[sample, config, point] for point in ("native", "0.0"))
                outcomes = lambda report: {r["article_id"]: (r["screening_decision"], r["abstention_reason"]) for r in report.articles}
                if outcomes(native) != outcomes(zero):
                    raise ValueError(f"{name} native and threshold-zero decisions differ.")
    return data, execution


def _pooled(data):
    pooled = {}
    for config in CONFIGURATIONS:
        for point in POINTS:
            left, right = (data[sample, config, point] for sample in SAMPLES)
            if not compatible_builds(left, right):
                print(f"Warning: excluding {config} from pooled results because returned builds differ.")
                break
            matrix = pool_confusion(left, right)
            summary = {**left.summary, "experiment_id": f"{left.summary['experiment_id']}|{right.summary['experiment_id']}",
                       **matrix.counts(), **policy.metrics(matrix)}
            for field in ("sample_id", "references_sha256", "experiment_input_sha256", "predictions_sha256"):
                summary[field] = f"{left.summary[field]}|{right.summary[field]}"
            for field in (*reports.SIZE_FIELDS, *reports.NATIVE_COUNTS.values(), *reports.ABSTENTION_FIELDS,
                          "N_confidence_discrepancies"):
                summary[field] = None if left.summary[field] is None else left.summary[field] + right.summary[field]
            pooled["pooled", config, point] = reports.Report(summary, left.articles + right.articles)
    return pooled


def _paired(data, tables):
    for sample in SAMPLES:
        for parent, treatment in CONTRASTS:
            for point in POINTS:
                left, right = (data[sample, config, point] for config in (parent, treatment))
                if not compatible_builds(left, right):
                    print(f"Warning: skipping {sample} {parent} vs {treatment} because returned builds differ.")
                    break
                paired = reports.compare(left, right, decision_formulation=True)
                context = {"sample": sample, "sample_id": left.summary["sample_id"], "analysis_point": point,
                           "parent_configuration": parent, "treatment_configuration": treatment,
                           "returned_builds": next(iter(returned_builds(left)))}
                metadata = {**context, **{key: paired.transitions[0][key] for key in (
                    *reports.TRANSITION_CONTEXT, "references_sha256", *reports.COMPARISON_FIELDS)}}
                tables["screening-transitions"].extend({**context, **row} for row in paired.transitions)
                tables["paired-summary"].append({**metadata, **paired.counts})
                text = {row["article_id"]: row for row in data[sample, parent, "native"].articles}
                rows = []
                for row in paired.articles:
                    deltas = {f"delta_{field}": Decimal(str(row[f"second_{field}"])) - Decimal(str(row[f"first_{field}"]))
                              if all(row[f"{side}_{field}"] is not None for side in ("first", "second")) else None for field in DELTAS}
                    enriched = {**context, **row, **deltas}
                    rows.append(enriched)
                    detail = {**enriched, **{key: text[row["article_id"]][key] for key in TEXT}}
                    if point == "native" and any(row[f"{side}_confusion_category"] in ("FN", "FP") for side in ("first", "second")):
                        tables["misclassified-articles"].append(detail)
                    if not row["screening_agreement"]:
                        tables["disagreements"].append(detail)
                    if point == "native" and row["first_native_choice"] != row["second_native_choice"]:
                        tables["native-changes"].append(detail)
                tables["paired-predictions"].extend(rows)
                for field in ("confusion_category", "native_choice") if point == "native" else ("confusion_category",):
                    counts = Counter((row["reference_decision"], row[f"first_{field}"], row[f"second_{field}"]) for row in rows)
                    labels = tuple(screening.choice_criteria(left.summary["choice_options"])) if field == "native_choice" else (
                        "TP", "TN", "FP", "FN", policy.UK)
                    table = "native-transitions" if field == "native_choice" else "confusion-transitions"
                    tables[table].extend({**metadata, "reference_decision": ref, f"first_{field}": old,
                                          f"second_{field}": new, "count": counts[ref, old, new]}
                                         for ref, old, new in product((screening.INCLUDE, screening.EXCLUDE), labels, labels))
                if point == "native":
                    for label in (screening.INCLUDE, screening.EXCLUDE):
                        for field in DELTAS:
                            deltas = [row[f"delta_{field}"] for row in rows if row["reference_decision"] == label
                                      and row[f"delta_{field}"] is not None]
                            if deltas:
                                tables["paired-probability-diagnostics"].append({**metadata, "reference_decision": label,
                                                                                "value": field, **distribution(deltas)})


def diagnose(sample, config, result, tables):
    context = _context(sample, config, result)
    rows = result.articles
    native, confidence = reports._diagnostics([result])
    for row in native:
        tables["native-categories"].append({**context, **row, "native_share": row["total"] / len(rows)})
    for row in confidence:
        tables["confidence-diagnostics"].append({**context, **row, "value": "derived_confidence"})
    for category, value in product(("TP", "TN", "FP", "FN", policy.UK), ("native_confidence", "native_confidence_gap")):
        values = [Decimal(str(row[value])) for row in rows if row["confusion_category"] == category and row.get(value) is not None]
        tables["confidence-diagnostics"].append({**context, "group": "confusion_category", "label": category,
                                                 "value": value, **distribution(values)})
    for category, value in product(("TN", "FN"), ("derived_confidence", "native_confidence", "probability_exclude")):
        values = [Decimal(str(row[value])) for row in rows if row["native_choice"] == screening.EXCLUDE
                  and row["confusion_category"] == category and row[value] is not None]
        tables["confidence-diagnostics"].append({**context, "group": "native_EXCLUDE", "label": category,
                                                 "value": value, **distribution(values)})
        counts = Counter(values)
        tables["exclusion-confidence-distributions"].extend({**context, "confusion_category": category, "value": value,
                                                              "confidence_or_probability": score, "count": counts[score]}
                                                             for score in sorted(counts))
    for label, field in product((screening.INCLUDE, screening.EXCLUDE), reports.PROBABILITY_FIELDS):
        values = [Decimal(str(row[field])) for row in rows if row["reference_decision"] == label and row[field] is not None]
        if values:
            tables["probability-diagnostics"].append({**context, "reference_decision": label, "value": field,
                                                       **distribution(values)})
    tables["ranking-diagnostics"].extend({**context, **row} for row in ranking_diagnostics(rows, result.summary["choice_options"]))


def operating(native, tables, *, contrasts=CONTRASTS):
    matched = {}
    for (sample, config), result in native.items():
        context = _context(sample, config, result)
        context.update(analysis_point="exact_threshold", confidence_threshold=None,
                       evaluation_policy="binary" if result.summary["choice_options"] == 2 else "confidence_categorical")
        points = observed_points(result.articles)
        frontier = nondominated(points)
        reference = no_prefiltering(result.articles)
        retains_all = any(not point.excluded for point in points)
        tables["work-saved-evidence-loss"].extend({**context, **point.metrics(), "nondominated": point in frontier,
                                                   "all_retained_achievable_with_threshold": retains_all}
                                                  for point in [*points, reference])
        tables["pareto-operating-points"].extend({**context, **point.metrics()} for point in frontier)
        if sample != "pooled":
            continue
        for cap in range(4):
            point = best_observed(points, cap)
            matched[config, cap] = point
            tables["matched-evidence-loss-operating-points"].append({**context, "maximum_FN": cap, "feasible": point is not None,
                                                                     **(point.metrics() if point else {})})
    for parent, treatment in contrasts:
        originals = native.get(("pooled", parent)), native.get(("pooled", treatment))
        if None in originals or not compatible_builds(*originals):
            continue
        for cap in range(4):
            left, right = matched[parent, cap], matched[treatment, cap]
            row = {"sample": "pooled", "maximum_FN": cap, "first_configuration": parent, "second_configuration": treatment,
                   "first_feasible": left is not None, "second_feasible": right is not None,
                   **{f"{side}_{key}": result.summary[key] for side, result in zip(("first", "second"), originals)
                      for key in ("experiment_id", "sample_id", "prompt_sha256", "references_sha256")},
                   "returned_builds": next(iter(returned_builds(originals[0])))}
            if left and right:
                shared, shared_correct = left.excluded & right.excluded, left.correct_exclusions & right.correct_exclusions
                row.update(first_threshold_exact=str(left.threshold), second_threshold_exact=str(right.threshold),
                           first_FN=left.matrix.fn, second_FN=right.matrix.fn,
                           first_excluded=len(left.excluded), second_excluded=len(right.excluded),
                           overlap=len(shared), correct_overlap=len(shared_correct))
                for side, point in (("first", left), ("second", right)):
                    for key, members in (("excluded", point.excluded), ("unique_excluded", point.excluded - shared),
                                         ("correct_exclusions", point.correct_exclusions),
                                         ("unique_correct_exclusions", point.correct_exclusions - shared_correct)):
                        row[f"{side}_{key}_ids"] = "|".join(sorted(members))
            tables["matched-exclusion-sets"].append(row)


def report(database: Path, output: Path) -> None:
    data, execution = _load(database, output)
    pooled = _pooled(data)
    tables = defaultdict(list, {"execution-summary": execution})
    _paired(data, tables)
    native = {}
    for (sample, config, point), result in (data | pooled).items():
        context = _context(sample, config, result, point)
        tables["pooled-D1-D2" if sample == "pooled" else "summary-D1-D2"].append({**context, **result.summary})
        if point == "native":
            native[sample, config] = result
            diagnose(sample, config, result, tables)
        if sample != "pooled" and config in TREATMENTS:
            tables["predictions-6a"].extend({**context, **row} for row in result.articles)
    operating(native, tables)
    for label in ("native-changes", "disagreements", "misclassified-articles"):
        tables.setdefault(label, [])
    paired_columns = (*reports.PAIRED_FIELDS, *TEXT)
    artifacts = {}
    for name, rows in tables.items():
        columns = tuple(dict.fromkeys(key for row in rows for key in row)) or paired_columns
        artifacts[output / f"{name}.csv"] = csv_bytes(columns, ((row.get(key) for key in columns) for row in rows))
    with new_artifacts(artifacts):
        pass
    print(f"Verified {sum(row['accepted'] for row in execution)} accepted live predictions and exported {len(artifacts)} tables to {output}.")


def plot(output: Path) -> None:
    import matplotlib

    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.lines import Line2D
    from matplotlib.ticker import MaxNLocator, PercentFormatter

    grid = defaultdict(list)
    for filename in ("summary-D1-D2.csv", "pooled-D1-D2.csv"):
        with (output / filename).open(encoding="utf-8", newline="") as source:
            for row in csv.DictReader(source):
                if row["analysis_point"] in DESCRIPTIVE:
                    grid[row["sample"], row["configuration"]].append(row)

    visual = {"Jev-Binary": ("#17647b", "o", "--"), "E06": ("#17647b", "o", "-"),
              "E03-MAYBE": ("#a84d29", "s", "--"), "Jev-FourWay": ("#a84d29", "s", "-")}
    views = (("prefiltering_loss", "work_saved", "Evidence loss", "Work Saved"),
             ("retention_recall", "work_saved", "Retention recall", "Work Saved"),
             ("prefiltering_loss", "negative_exclusion_rate", "Evidence loss", "Negative exclusion rate"),
             ("work_saved", "NPV", "Work Saved", "NPV"), ("coverage", "MCC", "Coverage", "MCC"))

    def draw(axis, x_values, y_values, name):
        color, marker, line = visual[name]
        axis.plot(x_values, y_values, color=color, marker=marker, linestyle=line, linewidth=1.75,
                  markersize=5, markerfacecolor=color if line == "-" else "white", alpha=0.94)

    def format_axis(axis, x_label, y_label):
        axis.set(xlabel=x_label, ylabel=y_label)
        axis.spines[["top", "right"]].set_visible(False)
        axis.grid(color="#dce4eb", linewidth=0.65)
        axis.set_axisbelow(True)
        for props, label in ((axis.xaxis, x_label), (axis.yaxis, y_label)):
            props.set_major_locator(MaxNLocator(nbins=4))
            if label != "MCC":
                props.set_major_formatter(PercentFormatter(1, decimals=0))

    def legend(figure):
        items = [Line2D([], [], color=color, marker=marker, linestyle=style, label=name,
                        markerfacecolor=color if style == "-" else "white") for name, (color, marker, style) in visual.items()]
        figure.legend(handles=items, loc="upper center", bbox_to_anchor=(0.5, 0.94), ncol=4, frameon=False)

    def encode(figure):
        with io.BytesIO() as image:
            figure.savefig(image, format="png", dpi=180, facecolor="white")
            plt.close(figure)
            return image.getvalue()

    figure, axes = plt.subplots(3, 5, figsize=(17.5, 9.8))
    for index, sample in enumerate((*SAMPLES, "pooled")):
        for column, (x, y, x_label, y_label) in enumerate(views):
            axis = axes[index, column]
            for name in visual:
                rows = grid[sample, name]
                draw(axis, [float(row[x]) if row[x] else float("nan") for row in rows],
                     [float(row[y]) if row[y] else float("nan") for row in rows], name)
            if column == 0:
                axis.set_title("Pooled · 60 articles" if sample == "pooled" else f"{sample} · 30 articles", loc="left", fontweight="bold")
            format_axis(axis, x_label, y_label)
    figure.suptitle("TRUSTSE prefiltering at six prespecified confidence thresholds", x=0.052, ha="left", fontsize=19, fontweight="bold")
    figure.text(0.052, 0.025, "Thresholds 0.0, 0.2, 0.4, 0.6, 0.8 and 0.9. Undefined points are omitted. All samples are development evidence.")
    legend(figure)
    figure.subplots_adjust(left=0.058, right=0.984, top=0.859, bottom=0.093, wspace=0.42, hspace=0.50)
    grid_plot = encode(figure)

    with (output / "work-saved-evidence-loss.csv").open(encoding="utf-8", newline="") as source:
        curves = defaultdict(list)
        for row in csv.DictReader(source):
            if row["point_kind"] == "confidence_threshold" and row["distinct_outcome"] == "True":
                curves[row["sample"], row["configuration"]].append(row)
    figure, axes = plt.subplots(1, 3, figsize=(12.8, 5.2))
    for axis, sample in zip(axes, (*SAMPLES, "pooled")):
        for name, (color, marker, style) in visual.items():
            rows = curves[sample, name]
            for frontier in (False, True):
                values = [(float(row["prefiltering_loss"]), float(row["work_saved"]))
                          for row in rows if (row["nondominated"] == "True") == frontier]
                x, y = zip(*sorted(values)) if values else ([], [])
                axis.plot(x, y, linestyle=style if frontier else "none", color=color, marker=marker,
                          markersize=5 if frontier else 3, alpha=1 if frontier else 0.26,
                          markerfacecolor=color if style == "-" else "white")
        axis.scatter([0], [0], c="#374151", marker="+", s=80, zorder=6)
        axis.set_title("Pooled · 60 articles" if sample == "pooled" else f"{sample} · 30 articles", loc="left", fontweight="bold")
        format_axis(axis, "Evidence loss", "Work Saved")
    figure.suptitle("TRUSTSE exact observed prefiltering tradeoffs", x=0.063, ha="left", fontsize=18, fontweight="bold")
    legend(figure)
    figure.text(0.063, 0.032, "Lines connect nondominated points. Faint points are other achievable outcomes. + retains all articles.")
    figure.subplots_adjust(left=0.07, right=0.987, top=0.79, bottom=0.16, wspace=0.36)
    with new_artifacts({output / "prespecified-threshold-tradeoffs.png": grid_plot,
                        output / "exact-work-saved-tradeoffs.png": encode(figure)}):
        pass
