"""Consolidate the eight TRUSTSE configurations from accepted evidence only."""

import io
import json
from collections import Counter, defaultdict
from decimal import Decimal
from pathlib import Path

from jev_screening import evaluation as policy, evaluation_reports as reports, experiment_db as store
from jev_screening.execution_log import log_path
from jev_screening.screening_analysis import pool_confusion, ranking_metrics, returned_builds
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts.selection_trustse import CONFIGURATIONS, CONCURRENCY, EXPECTED_BUILD, MANIFEST, PROVENANCE, SAMPLES, VARIANTS
from scripts.trustse_prefiltering_reports import accepted_execution, diagnose, operating

PAIRS = (("Jev-Binary", "E03-MAYBE"), ("E04", "E05"), ("E06", "Jev-FourWay"), ("E08", "E09"))
STAGES = (*SAMPLES, "pooled")
ADDITIVE = (*reports.SIZE_FIELDS, *reports.NATIVE_COUNTS.values(), *reports.ABSTENTION_FIELDS, "N_confidence_discrepancies",
            *reports.CORPUS_FIELDS[:4])


def _pool(first, second):
    matrix = pool_confusion(first, second)
    summary = {**first.summary, **matrix.counts(), **policy.metrics(matrix)}
    for field in ("experiment_id", "sample_id", "references_sha256", "experiment_input_sha256", "predictions_sha256",
                  "sample_membership_sha256", "reference_snapshot_sha256", "dataset_sha256", "evaluation_sha256"):
        summary[field] = "|".join(str(part.summary[field] or "") for part in (first, second))
    for field in ADDITIVE:
        values = [part.summary[field] for part in (first, second)]
        summary[field] = sum(values) if all(value is not None for value in values) else None
    expected = summary["N_expected"]
    summary.update(execution_coverage=summary["N_valid_predictions"] / expected,
                   corpus_work_saved=summary["N_automatic_exclusions"] / expected,
                   corpus_workload=(expected - summary["N_automatic_exclusions"]) / expected)
    return reports.Report(summary, first.articles + second.articles)


def _load(database, output):
    manifest = json.loads((output / MANIFEST).read_bytes())
    with log_path(database).open(encoding="utf-8") as stream:
        events = [entry for line in stream if (entry := json.loads(line))["experiment_id"] in manifest["plans"]]
    sessions = [entry for entry in events if entry["event"] == "session_finished"]
    if ({entry["experiment_id"] for entry in sessions} != manifest["plans"].keys()
            or any(entry["backend"] != "openrouter" or entry["configured_concurrency"] != CONCURRENCY for entry in events)):
        raise ValueError("The live telemetry differs from the researcher's concurrency or backend controls.")
    native = {}
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        execution = accepted_execution(db, manifest, output, sessions=sessions)
        for row in execution:
            if not row["expected_build_matched"]:
                raise ValueError(f"{row['experiment_id']} requires a model-build review before comparisons.")
        for sample, (_, suffix) in SAMPLES.items():
            saved = manifest["development_samples"][sample]
            for config in CONFIGURATIONS:
                name = config + suffix
                result = reports.evaluate(db, name, include_text=True, include_requests=True)
                reports.require_complete([result])
                fingerprints = manifest["historical_fingerprints"].get(name) or {
                    field: manifest["plans"][name][field] for field in ("prompt_sha256", "experiment_input_sha256")}
                if (result.summary["backend"] != "openrouter" or returned_builds(result) != {EXPECTED_BUILD}
                        or any(result.summary[field] != value for field, value in fingerprints.items())
                        or result.summary["references_sha256"] != saved["references_sha256"]
                        or [row["article_id"] for row in result.articles] != saved["members"]):
                    raise ValueError(f"{name} differs from the frozen development evidence.")
                native[sample, config] = result
        controlled = []
        for sample in SAMPLES:
            for config, (parent, _, _) in VARIANTS.items():
                left, right = (native[sample, candidate] for candidate in (parent, config))
                paired = reports.compare(left, right, prompt_comparison=True)
                controlled.append({"sample": sample, "parent": parent, "configuration": config, **paired.counts})
    for config in CONFIGURATIONS:
        native["pooled", config] = _pool(*(native[sample, config] for sample in SAMPLES))
    return native, execution, events, controlled


def budget_dominance(rows):
    """Use a common retain-all fallback when an observed threshold is infeasible."""
    saved = defaultdict(dict)
    for row in rows:
        saved[row["configuration"]][row["maximum_FN"]] = row["TN"] + row["FN"] if row["feasible"] else 0
    result = []
    for config, points in saved.items():
        for other, candidate in saved.items():
            if (points.keys() == candidate.keys() and all(candidate[cap] >= count for cap, count in points.items())
                    and any(candidate[cap] > count for cap, count in points.items())):
                result.append({"dominated": config, "dominates": other,
                               "strictly_better_FN_budgets": "|".join(str(cap) for cap in points if candidate[cap] > points[cap])})
    return result


def _errors(sample, configuration, result, tables):
    for score, field in (("P(EXCLUDE)", "probability_exclude"), ("native confidence", "native_confidence"),
                         ("derived confidence", "derived_confidence")):
        observations = [(Decimal(row[field]), row["reference_decision"] == "EXCLUDE") for row in result.articles
                        if row["native_choice"] == "EXCLUDE" and row[field] is not None]
        tables["exclusion-confidence-discrimination"].append({"sample": sample, "configuration": configuration,
                                                               "score": score, **ranking_metrics(observations)})
    if sample != "pooled":
        tables["development-predictions"].extend({"sample": sample, "configuration": configuration, **row}
                                                for row in result.articles)
        tables["native-errors"].extend({"sample": sample, "configuration": configuration, **row}
                                       for row in result.articles if row["confusion_category"] in ("FP", "FN"))


def _compare_pairs(native, tables):
    for sample in STAGES:
        for a, b in PAIRS:
            left, right = ({row["article_id"]: row for row in native[sample, config].articles} for config in (a, b))
            if left.keys() != right.keys():
                raise ValueError("A representation comparison requires the same article membership.")
            counts = Counter()
            for key, first in left.items():
                second = right[key]
                if first["reference_decision_raw"] != second["reference_decision_raw"]:
                    raise ValueError(f"The paired reference differs for {key}.")
                old, new = first["screening_decision"], second["screening_decision"]
                counts[first["reference_decision"], old, new] += 1
                if old != new:
                    tables["representation-disagreements"].append({
                        "sample": sample, "article_id": key, "reference": first["reference_decision"], "title": first["title"],
                        "binary_configuration": a, "four_way_configuration": b, "binary_decision": old, "four_way_decision": new,
                        "binary_native_choice": first["native_choice"], "four_way_native_choice": second["native_choice"]})
            tables["representation-transitions"].extend(
                {"sample": sample, "binary_configuration": a, "four_way_configuration": b, "reference": reference,
                 "binary_decision": old, "four_way_decision": new, "count": count}
                for (reference, old, new), count in sorted(counts.items()))


def _plot(points):
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    from matplotlib.ticker import PercentFormatter

    colors = ("#087e8b", "#087e8b", "#97552d", "#97552d", "#3a6d37", "#3a6d37", "#784f91", "#784f91")
    figure, axes = plt.subplots(1, 3, figsize=(15.4, 5.4), sharex=True, sharey=True)
    for sample, axis in zip(STAGES, axes):
        for index, (config, color) in enumerate(zip(CONFIGURATIONS, colors)):
            selected = sorted((row for row in points if row["sample"] == sample and row["configuration"] == config),
                              key=lambda row: (row["prefiltering_loss"], row["work_saved"]))
            xs = [point["prefiltering_loss"] for point in selected]
            ys = [point["work_saved"] for point in selected]
            axis.plot(xs, ys, "o-" if index % 2 == 0 else "s--", label=config, color=color, linewidth=1.55, markersize=3.5)
        axis.set_title(f"{sample.capitalize()} · {60 if sample == 'pooled' else 30} articles", loc="left", fontweight="bold")
        axis.set_xlabel("Evidence loss")
        axis.set(xlim=(-.015, .8), ylim=(-.015, .9))
        axis.xaxis.set_major_formatter(PercentFormatter(1))
        axis.yaxis.set_major_formatter(PercentFormatter(1))
        axis.spines[["top", "right"]].set_visible(False)
        axis.grid(color="#dce4eb", alpha=.75)
    axes[0].set_ylabel("Work Saved")
    figure.suptitle("TRUSTSE development prefiltering frontiers", x=.07, ha="left", fontsize=17, fontweight="bold")
    handles, labels = axes[0].get_legend_handles_labels()
    figure.legend(handles, labels, ncols=8, loc="upper center", bbox_to_anchor=(.53, .91), frameon=False)
    figure.text(.07, .04, "Retrospective points at exact observed confidence boundaries. Lines connect observed points.")
    figure.subplots_adjust(left=.07, right=.985, top=.79, bottom=.16, wspace=.15)
    with io.BytesIO() as buffer:
        figure.savefig(buffer, format="png", dpi=180, facecolor="white")
        plt.close(figure)
        return buffer.getvalue()


def report(database: Path, output: Path):
    native, execution, events, controlled = _load(database, output)
    tables = defaultdict(list, {"execution-summary": execution, "selection-versus-cot": controlled})
    for (sample, config), result in native.items():
        tables["native-effectiveness"].append({"sample": sample, "configuration": config, **result.summary,
                                               "returned_build": EXPECTED_BUILD})
        diagnose(sample, config, result, tables)
        _errors(sample, config, result, tables)
    _compare_pairs(native, tables)
    contrasts = tuple(dict.fromkeys((*PAIRS, *(("Jev-Binary", config) for config in CONFIGURATIONS[1:]))))
    operating(native, tables, contrasts=contrasts)
    tables["budget-dominance"] = budget_dominance(tables["matched-evidence-loss-operating-points"])
    tables["native-errors"].sort(key=lambda row: (row["confusion_category"], -row["derived_confidence"],
                                                  row["article_id"], row["configuration"]))
    files = {}
    for name, rows in tables.items():
        fields = tuple(dict.fromkeys(key for row in rows for key in row))
        files[f"{name}.csv"] = csv_bytes(fields, ([row.get(key) for key in fields] for row in rows))
    files["work-saved-evidence-loss.png"] = _plot(tables["pareto-operating-points"])
    files["selection-execution.jsonl"] = "".join(json.dumps(entry) + "\n" for entry in events).encode("utf-8")
    files["report-sha256.json"] = json_bytes({name: digest(data) for name, data in files.items()})
    with new_artifacts({output / name: data for name, data in files.items()}):
        pass
    print(f"Consolidated {len(tables['development-predictions'])} accepted development predictions in {output}.")
