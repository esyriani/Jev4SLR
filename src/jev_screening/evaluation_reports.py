"""Read stored experiments and report offline screening effectiveness."""

import hashlib
import json
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path

from . import evaluation as policy, experiment_db as store, experiments, screening
from .research import DECISION_COLUMNS, REFERENCE_LABELS
from .storage import csv_bytes, new_artifacts

EVALUATION_VERSION = "2"
CONTEXT_FIELDS = ("experiment_id", "dataset", "sample_id", "prompt", "model", "primitive", "backend", "choice_options")
SIZE_FIELDS = ("N_expected", "N", "N_unevaluated", "N_classified", "N_failed", "N_pending", "N_invalid",
               "N_missing_reference")
CONFUSION_FIELDS = ("TP", "TN", "FP", "FN", "UK", "UK_POS", "UK_NEG")
METRIC_FIELDS = ("MCC", "balanced_accuracy", "precision", "recall", "specificity", "NPV", "workload",
                 "abstention_rate", "coverage")
PROBABILITY_FIELDS = ("probability_include", "probability_exclude", "probability_maybe_include", "probability_maybe_exclude")
NATIVE_FIELDS = ("native_noul", "native_choice", "native_confidence")
PREDICTION_FIELDS = (*PROBABILITY_FIELDS, *NATIVE_FIELDS, "model_returned")
REFERENCE_PROVENANCE_FIELDS = ("reference_source", "references_sha256")
REFERENCE_FIELDS = ("reference_decision", "reference_decision_raw", *REFERENCE_PROVENANCE_FIELDS)
SUMMARY_FIELDS = (*CONTEXT_FIELDS, "confidence_threshold", "evaluation_status", *SIZE_FIELDS,
                  *CONFUSION_FIELDS, *METRIC_FIELDS, "N_confidence_discrepancies", "evaluation_version",
                  "experiment_input_sha256", "predictions_sha256", *REFERENCE_PROVENANCE_FIELDS)
ARTICLE_FIELDS = (*CONTEXT_FIELDS, "article_id", *PREDICTION_FIELDS, "derived_confidence", "confidence_threshold",
                  "native_confidence_gap", "confidence_discrepancy", *REFERENCE_FIELDS, "binary_decision",
                  "screening_decision", "confusion_category", "selected_attempt", "attempt_count", "response_id",
                  "execution_status", "evaluation_status", "error_message")
PAIRED_VALUES = ("experiment_id", "probability_include", "derived_confidence", "native_choice", "binary_decision",
                 "screening_decision", "confusion_category", "evaluation_status")
PAIRED_FIELDS = ("article_id", "backend", *REFERENCE_FIELDS,
                 *(f"{side}_{field}" for side in ("first", "second") for field in PAIRED_VALUES),
                 "binary_agreement", "screening_agreement")
AGREEMENT_COUNTS = ("same_binary", "different_binary", "same_screening", "different_screening", "both_correct",
                    "both_incorrect", "only_first_correct", "only_second_correct", "both_uk", "only_first_uk",
                    "only_second_uk", "not_evaluated")


@dataclass(frozen=True)
class Report:
    summary: dict
    articles: list[dict]


@dataclass(frozen=True)
class Comparison:
    articles: list[dict]
    counts: dict[str, int]


def _fingerprint(value) -> str:
    canonical = json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("ascii")).hexdigest()


def _prediction(row: dict, primitive: str, threshold: Decimal) -> dict:
    if primitive == "noul":
        p = policy.probability(row["native_noul"], "native_noul")
        decision = policy.decide(p, threshold)
        return {"probability_include": p, "probability_exclude": policy.complement(p), **asdict(decision)}

    stored = {label: policy.probability(row[f"probability_{label.lower()}"], f"probability_{label.lower()}")
              for label in screening.CHOICE_CRITERIA}
    distribution = screening.choice_probabilities(stored, 2)
    choice = row["native_choice"]
    if choice is not None:
        screening.selected_choice(choice, distribution)
    decision = policy.decide(distribution[screening.INCLUDE], threshold)
    result = asdict(decision)
    if row["native_confidence"] is not None:
        native = policy.probability(row["native_confidence"], "native_confidence")
        gap = policy.difference(native, decision.derived_confidence)
        result.update(native_confidence_gap=gap, confidence_discrepancy=gap > policy.CONFIDENCE_ROUNDING_TOLERANCE)
    return result


def _evaluate_article(article: sqlite3.Row, attempt: sqlite3.Row | None, context: dict, threshold: Decimal,
                      *, include_text: bool) -> dict:
    raw = dict(attempt) if attempt is not None else {}
    reference_raw = article[DECISION_COLUMNS["screening"]]
    reference = REFERENCE_LABELS.get(reference_raw)
    status = raw.get("status", "pending")
    row = {**context, **{field: raw.get(field) for field in PREDICTION_FIELDS},
           "article_id": article["article_id"], "confidence_threshold": threshold,
           "reference_decision_raw": reference_raw, "reference_decision": reference, "execution_status": status,
           "selected_attempt": raw.get("attempt"), "attempt_count": raw.get("attempt_count", 0),
           "response_id": raw.get("response_id")}
    if include_text:
        row.update(title=article["Title"], abstract=article["Abstract"])

    if status == "error":
        state, error = "failed", raw.get("error_message") or "Prediction attempt failed."
    elif status in ("pending", "running"):
        state, error = "pending", "No completed prediction."
    elif status == "ok":
        try:
            decision = _prediction(row, context["primitive"], threshold)
        except ValueError as exc:
            state, error = "invalid", str(exc)
        else:
            state, error = "evaluated", None
            if reference is not None:
                category = policy.classify(reference, decision["screening_decision"])
                row.update(decision, confusion_category=category)
    else:
        state, error = "invalid", "Unrecognized prediction execution status."
    if reference is None:
        missing = "Human screening reference is missing or invalid."
        state = "missing_reference" if state == "evaluated" else state
        error = f"{error} {missing}" if error else missing
    return {**row, "evaluation_status": state, "error_message": error}


def evaluate(db: sqlite3.Connection, name: str, threshold: Decimal, *, include_text: bool = False) -> Report:
    threshold = policy.probability(threshold, "confidence_threshold")
    config = experiments.load_config(db, name)
    if config.primitive == "choice" and config.choice_options != 2:
        raise ValueError(f"Experiment {name!r} uses four-way Choice. Its effectiveness policy is deferred to Increment 5.")
    articles = store.sample_references(db, config.sample, include_text=include_text)
    sample = store.sample_record(db, config.sample)
    if len(articles) != json.loads(sample["metadata_json"])["actual_size"]:
        raise ValueError(f"Sample {config.sample!r} has an invalid membership count.")
    reference_column = DECISION_COLUMNS["screening"]
    references = {article["article_id"]: article[reference_column] for article in articles}
    selected = experiments.selected_attempts(db, name)
    if selected.keys() - references.keys():
        raise ValueError(f"Experiment {name!r} has predictions outside its sample.")
    context = dict(experiment_id=name, dataset=config.dataset, sample_id=config.sample, prompt=config.prompt,
                   model=config.model, primitive=config.primitive, backend=config.backend, choice_options=config.choice_options,
                   reference_source=f"Articles.{reference_column}", references_sha256=_fingerprint(references))
    rows = [_evaluate_article(article, selected.get(article["article_id"]), context, threshold,
                              include_text=include_text) for article in articles]
    categories = Counter(row.get("confusion_category") for row in rows)
    uk_pos = sum(row.get("confusion_category") == policy.UK and row["reference_decision"] == screening.INCLUDE for row in rows)
    matrix = policy.Confusion(categories["TP"], categories["TN"], categories["FP"], categories["FN"],
                              uk_pos, categories[policy.UK] - uk_pos)
    states = Counter(row["evaluation_status"] for row in rows)
    fingerprint = db.execute("SELECT input_sha256 FROM jev_experiments WHERE experiment_id = ?", (name,)).fetchone()[0]
    summary = {
        **context, "confidence_threshold": threshold,
        "evaluation_status": "complete" if matrix.evaluated == len(rows) else "partial",
        "N_expected": len(rows), **matrix.counts(), "N_unevaluated": len(rows) - matrix.evaluated,
        "N_failed": states["failed"], "N_pending": states["pending"],
        "N_invalid": states["invalid"], "N_missing_reference": sum(row["reference_decision"] is None for row in rows),
        **policy.metrics(matrix), "N_confidence_discrepancies": sum(row.get("confidence_discrepancy", False) for row in rows),
        "evaluation_version": EVALUATION_VERSION, "experiment_input_sha256": fingerprint,
        "predictions_sha256": _fingerprint({article_id: {key: value for key, value in dict(row).items()
                                                        if key != "attempt_count"}
                                            for article_id, row in selected.items()}),
    }
    return Report(summary, rows)


def compare(first: Report, second: Report) -> Comparison:
    experiments.require_same_backend(report.summary["backend"] for report in (first, second))
    first_rows = {row["article_id"]: row for row in first.articles}
    second_rows = {row["article_id"]: row for row in second.articles}
    if first_rows.keys() != second_rows.keys():
        raise ValueError("Paired comparison requires exactly the same article IDs.")
    counts = dict.fromkeys(AGREEMENT_COUNTS, 0)
    rows = []
    for article_id, left in first_rows.items():
        right = second_rows[article_id]
        references = {field: left[field] for field in REFERENCE_FIELDS}
        if any(value != right[field] for field, value in references.items()):
            raise ValueError(f"Paired comparison found incompatible human references for article {article_id!r}.")
        row = {"article_id": article_id, "backend": first.summary["backend"], **references}
        for side, article in (("first", left), ("second", right)):
            row.update({f"{side}_{field}": article.get(field) for field in PAIRED_VALUES})
        if left["evaluation_status"] == right["evaluation_status"] == "evaluated":
            left_decision, right_decision = left["screening_decision"], right["screening_decision"]
            binary_agreement = left["binary_decision"] == right["binary_decision"]
            screening_agreement = left_decision == right_decision
            row.update(binary_agreement=binary_agreement, screening_agreement=screening_agreement)
            counts["same_binary" if binary_agreement else "different_binary"] += 1
            counts["same_screening" if screening_agreement else "different_screening"] += 1
            if left_decision == right_decision == policy.UK:
                counts["both_uk"] += 1
            elif left_decision == policy.UK:
                counts["only_first_uk"] += 1
            elif right_decision == policy.UK:
                counts["only_second_uk"] += 1
            else:
                left_correct = left_decision == left["reference_decision"]
                right_correct = right_decision == right["reference_decision"]
                key = {(True, True): "both_correct", (False, False): "both_incorrect",
                       (True, False): "only_first_correct", (False, True): "only_second_correct"}
                counts[key[left_correct, right_correct]] += 1
        else:
            counts["not_evaluated"] += 1
        rows.append(row)
    return Comparison(rows, counts)


def _require_complete(reports: list[Report]) -> None:
    incomplete = []
    for report in reports:
        row = report.summary
        if row["evaluation_status"] == "partial":
            incomplete.append(f"{row['experiment_id']}: {row['N']}/{row['N_expected']} evaluated, "
                              f"{row['N_unevaluated']} distinct unevaluated articles "
                              f"({row['N_failed']} failed, {row['N_pending']} pending, {row['N_invalid']} invalid, "
                              f"{row['N_missing_reference']} missing or invalid references, counts may overlap)")
    if incomplete:
        raise ValueError("Incomplete experiments. Use --allow-partial for a diagnostic report. " + ". ".join(incomplete))


def _print_report(reports: list[Report], paired: Comparison | None) -> None:
    summaries = [report.summary for report in reports]
    fields = (*CONTEXT_FIELDS[1:], "confidence_threshold", "evaluation_status", *SIZE_FIELDS, *CONFUSION_FIELDS,
              *METRIC_FIELDS, "N_confidence_discrepancies")
    widths = [max(16, *(len(str(summary[field])) for field in CONTEXT_FIELDS)) for summary in summaries]
    print(f"{'Measure':<27}" + "  " + "  ".join(f"{row['experiment_id']:>{width}}" for row, width in zip(summaries, widths)))
    for field in fields:
        values = [summary[field] for summary in summaries]
        formatted = ["N/A" if value is None else f"{value:.4f}" if isinstance(value, float) else str(value)
                     for value in values]
        print(f"{field:<27}" + "  " + "  ".join(f"{value:>{width}}" for value, width in zip(formatted, widths)))
    if any(summary["backend"] == "mock" for summary in summaries):
        print("MockJev scores are synthetic workflow checks.")
    if any(summary["N_confidence_discrepancies"] for summary in summaries):
        print(f"Warning: Binary Choice confidence differences above {policy.CONFIDENCE_ROUNDING_TOLERANCE} "
              "are diagnostic. Native values are preserved.")
    if any(summary["evaluation_status"] == "partial" for summary in summaries):
        print("Partial evaluation. N_unevaluated counts distinct articles. N_missing_reference can overlap "
              "with failures, pending attempts, and invalid predictions. Each column uses its own valid population.")
    if paired:
        print("\nPaired counts")
        for key, value in paired.counts.items():
            print(f"  {key}: {value}")


def _export(output: Path, reports: list[Report], paired: Comparison | None, *, include_text: bool) -> None:
    tables = {
        "summary.csv": (SUMMARY_FIELDS, [report.summary for report in reports]),
        "articles.csv": (ARTICLE_FIELDS + (("title", "abstract") if include_text else ()),
                         [article for report in reports for article in report.articles]),
    }
    if paired:
        tables["paired.csv"] = (PAIRED_FIELDS, paired.articles)
    files = {output / name: b"\xef\xbb\xbf" + csv_bytes(fields, ([row.get(field) for field in fields] for row in rows))
             for name, (fields, rows) in tables.items()}
    with new_artifacts(files, directory=output):
        pass


def report(database: Path, names: list[str], threshold: Decimal, *, paired: bool, allow_partial: bool,
           include_text: bool, output: Path | None) -> None:
    if len(names) != len(set(names)):
        raise ValueError("Select each experiment once.")
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        reports = [evaluate(db, name, threshold, include_text=include_text) for name in names]
    experiments.require_same_backend(item.summary["backend"] for item in reports)
    if not allow_partial:
        _require_complete(reports)
    comparison = compare(*reports) if paired else None
    if output is not None:
        _export(output, reports, comparison, include_text=include_text)
    _print_report(reports, comparison)
    if output is not None:
        print(f"\nSaved evaluation CSVs in {output}.")
