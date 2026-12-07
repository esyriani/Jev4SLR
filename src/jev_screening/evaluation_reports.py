"""Read stored experiments and report offline screening effectiveness."""

import json
import sqlite3
from collections import Counter
from dataclasses import asdict, dataclass, replace
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from statistics import mean, median

from . import evaluation as policy, exclusion_formulation, experiment_db as store, experiments, screening, screening_protocols
from .datasets import protocol_diff
from .research import DECISION_COLUMNS, REFERENCE_LABELS
from . import reference_snapshots as snapshots
from .reference_snapshots import fingerprint
from .study_provenance import digest
from .storage import csv_bytes, new_artifacts

EVALUATION_VERSION = "5"
CONTEXT_FIELDS = ("experiment_id", "dataset", "sample_id", "prompt", "model", "primitive", "backend", "choice_options")
SIZE_FIELDS = ("N_expected", "N", "N_unevaluated", "N_classified", "N_failed", "N_pending", "N_invalid",
               "N_missing_reference", "N_positive", "N_negative")
CONFUSION_FIELDS = ("TP", "TN", "FP", "FN", "UK", "UK_POS", "UK_NEG")
METRIC_FIELDS = ("MCC", "balanced_accuracy", "precision", "recall", "specificity", "NPV", "workload",
                 "abstention_rate", "coverage", "retention_recall", "negative_exclusion_rate", "workload_reduction",
                 "work_saved", "prefiltering_loss", "classification_loss", "correctly_excluded_fraction",
                 "exclusion_error_rate", "human_validation_fraction", "human_screening_fraction")
NATIVE_COUNTS = {label: f"N_native_{label}" for label in screening.FOUR_CHOICE_CRITERIA}
ABSTENTION_FIELDS = tuple(f"{code}{suffix}" for code in policy.ABSTENTION_REASONS.values()
                          for suffix in ("", "_POS", "_NEG"))
PROBABILITY_FIELDS = ("probability_include", "probability_exclude", "probability_maybe_include", "probability_maybe_exclude")
NATIVE_FIELDS = ("native_noul", "native_choice", "native_confidence")
PREDICTION_FIELDS = (*PROBABILITY_FIELDS, *NATIVE_FIELDS, "model_returned")
REFERENCE_PROVENANCE_FIELDS = ("reference_source", "references_sha256")
SNAPSHOT_FIELDS = ("reference_snapshot_sha256", "dataset_sha256", "sample_membership_sha256",
                   "documented_reference_stage", "reference_mode")
CORPUS_FIELDS = ("N_valid_predictions", "N_automatic_exclusions", "N_automatic_exclusions_without_reference",
                 "N_retained_without_valid_prediction", "execution_coverage", "corpus_work_saved", "corpus_workload")
REFERENCE_FIELDS = ("reference_decision", "reference_decision_raw", *REFERENCE_PROVENANCE_FIELDS)
POLICY_FIELDS = ("evaluation_policy", "confidence_threshold")
SUMMARY_FIELDS = (*CONTEXT_FIELDS, *POLICY_FIELDS, "evaluation_status", *SIZE_FIELDS,
                  *CONFUSION_FIELDS, *METRIC_FIELDS, *NATIVE_COUNTS.values(), *ABSTENTION_FIELDS,
                  "N_confidence_discrepancies", "confidence_tolerance", "evaluation_version", "prompt_sha256",
                  "experiment_input_sha256", "predictions_sha256", "evaluation_sha256", "protocol_sha256",
                  *REFERENCE_PROVENANCE_FIELDS, *SNAPSHOT_FIELDS, *CORPUS_FIELDS)
ARTICLE_FIELDS = (*CONTEXT_FIELDS, "article_id", *PREDICTION_FIELDS, "derived_confidence", *POLICY_FIELDS,
                  "native_confidence_gap", "confidence_discrepancy", "confidence_tolerance", *REFERENCE_FIELDS,
                  "binary_decision", "screening_decision", "abstention_reason", "confusion_category",
                  "selected_attempt", "attempt_count", "response_id", "execution_status", "evaluation_status", "error_message",
                  *SNAPSHOT_FIELDS, "valid_prediction", "operational_decision")
PAIRED_VALUES = ("experiment_id", *PREDICTION_FIELDS, "derived_confidence", "native_confidence_gap",
                 "confidence_discrepancy", *POLICY_FIELDS, "binary_decision", "screening_decision",
                 "abstention_reason", "confusion_category", "evaluation_status")
COMPARISON_FIELDS = ("comparison_mode", "first_prompt", "second_prompt", "first_prompt_sha256", "second_prompt_sha256")
PAIRED_FIELDS = ("article_id", "backend", *REFERENCE_FIELDS,
                 *(f"{side}_{field}" for side in ("first", "second") for field in PAIRED_VALUES),
                 "binary_agreement", "screening_agreement", *COMPARISON_FIELDS)
AGREEMENT_COUNTS = ("same_binary", "different_binary", "same_screening", "different_screening", "both_correct",
                    "both_incorrect", "only_first_correct", "only_second_correct", "both_uk", "only_first_uk",
                    "only_second_uk", "not_evaluated")
SCREENING_DECISIONS = (screening.INCLUDE, screening.EXCLUDE, policy.UK)
TRANSITION_CONTEXT = tuple(f"{side}_{field}" for side in ("first", "second")
                           for field in ("experiment_id", *POLICY_FIELDS))
TRANSITION_FIELDS = (*TRANSITION_CONTEXT, "references_sha256", "reference_decision", "first_screening_decision",
                     "second_screening_decision", "count", *COMPARISON_FIELDS)
DIAGNOSTIC_CONTEXT = ("experiment_id", "backend", "primitive", *POLICY_FIELDS, "references_sha256")
NATIVE_CATEGORY_FIELDS = (*DIAGNOSTIC_CONTEXT, "native_choice", "human_include", "human_exclude", "total",
                          "human_include_proportion")
CONFIDENCE_FIELDS = (*DIAGNOSTIC_CONTEXT, "group", "label", "count", "mean", "median", "minimum", "maximum")


@dataclass(frozen=True)
class RequestEvidence:
    config: experiments.Config
    instructions: str
    requests: dict[str, bytes]


@dataclass(frozen=True)
class Report:
    summary: dict
    articles: list[dict]
    evidence: RequestEvidence | None = None


@dataclass(frozen=True)
class Comparison:
    articles: list[dict]
    counts: dict[str, int | None]
    transitions: list[dict]
    prompt_diff: str | None = None


def _prediction(row: dict, threshold: Decimal | None) -> dict:
    if row["primitive"] == "noul":
        p = policy.probability(row["native_noul"], "native_noul")
        decision = policy.decide(p, threshold)
        return {"probability_include": p, "probability_exclude": policy.complement(p), **asdict(decision)}

    options = row["choice_options"]
    stored = {label: policy.probability(row[f"probability_{label.lower()}"], f"probability_{label.lower()}")
              for label in screening.choice_criteria(options)}
    choice = row["native_choice"]
    if options == 4:
        decision, confidence = policy.decide_categorical(choice, stored, threshold)
    else:
        distribution = screening.choice_probabilities(stored, options)
        if choice is not None:
            screening.selected_choice(choice, distribution)
        decision = policy.decide(distribution[screening.INCLUDE], threshold)
        confidence = Fraction(decision.derived_confidence)
    result = asdict(decision)
    if row["native_confidence"] is not None:
        native = policy.probability(row["native_confidence"], "native_confidence")
        gap = abs(Fraction(native) - confidence)
        tolerance = policy.confidence_tolerance(options)
        result.update(native_confidence_gap=policy.decimal_value(gap), confidence_discrepancy=gap > tolerance)
    return result


def _evaluate_article(article, attempt: sqlite3.Row | None, context: dict, threshold: Decimal | None,
                      *, include_text: bool) -> dict:
    raw = dict(attempt) if attempt is not None else {}
    reference_raw = article[DECISION_COLUMNS["screening"]]
    reference = REFERENCE_LABELS.get(reference_raw)
    status = raw.get("status", "pending")
    row = {**context, **{field: raw.get(field) for field in PREDICTION_FIELDS},
           "article_id": article["article_id"], "confidence_threshold": threshold,
           "reference_decision_raw": reference_raw, "reference_decision": reference, "execution_status": status,
           "selected_attempt": raw.get("attempt"), "attempt_count": raw.get("attempt_count", 0),
           "response_id": raw.get("response_id"), "valid_prediction": False, "operational_decision": "RETAIN"}
    if include_text:
        row.update(title=article["Title"], abstract=article["Abstract"])

    if status == "error":
        state, error = "failed", raw.get("error_message") or "Prediction attempt failed."
    elif status in ("pending", "running"):
        state, error = "pending", "No completed prediction."
    elif status == "ok":
        try:
            decision = _prediction(row, threshold)
        except ValueError as exc:
            state, error = "invalid", str(exc)
        else:
            state, error = "evaluated", None
            row.update(valid_prediction=True, operational_decision=(
                screening.EXCLUDE if decision["screening_decision"] == screening.EXCLUDE else "RETAIN"))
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


def _verify_inference_state(name: str, selected: dict, references: dict[str, snapshots.Reference]) -> None:
    changed = []
    for key, attempt in selected.items():
        if attempt["status"] != "ok":
            continue
        try:
            state = json.loads(attempt["request_json"])["state"]
            article = references[key].article
            expected = {"title": article.title, "abstract": article.abstract}
            if "bibtex" in state:
                expected["bibtex"] = experiments.article_bibtex(article.bibtex)
            if state != expected:
                changed.append(key)
        except (ValueError, KeyError, TypeError):
            changed.append(key)
    if changed:
        raise ValueError(f"Article content differs from the accepted requests for {name!r}: {', '.join(sorted(changed))}.")


def prediction_fingerprint(selected: dict[str, sqlite3.Row]) -> str:
    return fingerprint({article_id: {key: value for key, value in dict(row).items() if key != "attempt_count"}
                        for article_id, row in selected.items()})


def _evaluation_references(name: str, sample: sqlite3.Row, articles: list, selected: dict, plan_sha: str,
                           original: snapshots.Snapshot | None, target: snapshots.Snapshot | None,
                           mode: str, include_text: bool) -> tuple[list, dict]:
    ordered_ids = [row["article_id"] for row in articles]
    if target is not None:
        if target.dataset_id != sample["dataset_id"]:
            raise ValueError("The reference snapshot belongs to a different dataset.")
        candidates = {row.article.article_id: row for row in target.references}
        absent = sorted(set(ordered_ids) - candidates.keys())
        if absent:
            raise ValueError(f"Reference snapshot is missing sample article IDs: {', '.join(absent)}.")
        if mode == "reproduce":
            if original is not None:
                if target.sha256 != original.sha256:
                    raise ValueError("Reproduction requires the original frozen snapshot. Use reevaluate for another snapshot.")
            else:
                raw = {key: candidates[key].raw(target.basis) for key in ordered_ids}
                if (target.source.get("verified_experiment") != name or target.source.get("experiment_input_sha256") != plan_sha
                        or target.source.get("verified_predictions_sha256") != prediction_fingerprint(selected)
                        or target.source.get("verified_references_sha256") != fingerprint(raw)):
                    raise ValueError("Historical reproduction requires an independently verified original reference snapshot.")
        elif original is not None:
            changed = [row.article.article_id for row in original.references
                       if candidates[row.article.article_id].content_sha256 != row.content_sha256]
            if changed:
                raise ValueError(f"Article content changed since the frozen sample: {', '.join(changed)}.")
        _verify_inference_state(name, selected, candidates)
        articles = [store.reference_row(candidates[key], target.basis, include_text=include_text) for key in ordered_ids]
    elif original is None and mode == "reproduce":
        raise ValueError("Historical references are unverified. Supply an independently verified reference snapshot.")
    frozen = target or original
    return articles, {
        "reference_source": f"Articles.{frozen.reference_column}" if frozen else "Articles.ScreenedDecision",
        "reference_snapshot_sha256": frozen.sha256 if frozen else None,
        "dataset_sha256": frozen.dataset_sha256 if frozen else None,
        "sample_membership_sha256": fingerprint(ordered_ids),
        "documented_reference_stage": frozen.documented_stage if frozen else "unverified",
        "reference_mode": mode if mode == "reevaluate" else "reproduce" if frozen else "legacy_current_unverified",
    }


def capture_verified_reference(db: sqlite3.Connection, name: str, artifact: Path, expected_sha: str) -> snapshots.Snapshot:
    config = experiments.load_config(db, name)
    sample = store.sample_record(db, config.sample)
    if store.experiment_snapshot(sample, name) is not None:
        raise ValueError("This experiment already has a frozen reference snapshot.")
    ids = [row["article_id"] for row in store.sample_references(db, config.sample)]
    selected = experiments.selected_attempts(db, name)
    if {key for key, row in selected.items() if row["status"] == "ok"} != set(ids):
        raise ValueError("Historical capture requires accepted request evidence for every sample article.")
    plan_sha = db.execute("SELECT input_sha256 FROM jev_experiments WHERE experiment_id=?", (name,)).fetchone()[0]
    predictions_sha = prediction_fingerprint(selected)
    raw, artifact_sha = snapshots.verify_artifact(
        artifact, name, ids, expected_sha, plan_sha256=plan_sha, predictions_sha256=predictions_sha,
        request_hashes={key: digest(row["request_json"]) for key, row in selected.items()})
    saved = json.loads(sample["metadata_json"])
    provenance = {"verified_experiment": name, "experiment_input_sha256": plan_sha, "verified_references_sha256": expected_sha,
                  "verified_predictions_sha256": predictions_sha,
                  "archive": artifact.name, "archive_sha256": artifact_sha, "verified_content_scope": "accepted_request_state"}
    dataset = {"DatasetID": sample["dataset_id"], "Name": sample["dataset"]}
    articles = {}
    for key in ids:
        try:
            state = json.loads(selected[key]["request_json"])["state"]
            articles[key] = snapshots.Article(key, state["title"], state["abstract"], state.get("bibtex"), raw[key], None)
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise ValueError(f"Invalid accepted request state for article {key!r}.") from exc
    rules = snapshots.eligibility(saved["stratify_by"], bool(saved.get("require_complete_text"))) | {"scope": "verified_sample"}
    frozen = snapshots.capture(dataset, articles, rules, ids=ids, source=provenance)
    _verify_inference_state(name, selected, {ref.article.article_id: ref for ref in frozen.references})
    return frozen


def evaluate(db: sqlite3.Connection, name: str, threshold: Decimal | None = None, *, include_text: bool = False,
             include_requests: bool = False, reference_snapshot: snapshots.Snapshot | None = None,
             reference_mode: str = "auto") -> Report:
    if reference_mode not in ("auto", "reproduce", "reevaluate") or (
            reference_mode == "reevaluate" and reference_snapshot is None) or (
            reference_mode == "auto" and reference_snapshot is not None):
        raise ValueError("Choose an explicit reference operation when supplying a snapshot.")
    config = experiments.load_config(db, name)
    four_way = config.primitive == "choice" and config.choice_options == 4
    if threshold is None and not four_way:
        threshold = policy.DEFAULT_CONFIDENCE_THRESHOLD
    if threshold is not None:
        threshold = policy.probability(threshold, "confidence_threshold")
    evaluation_policy = ("native_categorical" if threshold is None else "confidence_categorical") if four_way else "binary"
    tolerance = policy.decimal_value(policy.confidence_tolerance(config.choice_options)) if config.primitive == "choice" else None
    sample = store.sample_record(db, config.sample)
    articles, original = store.references_with_snapshot(db, sample, include_text=include_text, experiment=name)
    if len(articles) != json.loads(sample["metadata_json"])["actual_size"]:
        raise ValueError(f"Sample {config.sample!r} has an invalid membership count.")
    reference_column = DECISION_COLUMNS["screening"]
    selected = experiments.selected_attempts(db, name)
    if selected.keys() - {article["article_id"] for article in articles}:
        raise ValueError(f"Experiment {name!r} has predictions outside its sample.")
    plan_sha = db.execute("SELECT input_sha256 FROM jev_experiments WHERE experiment_id = ?", (name,)).fetchone()[0]
    articles, provenance = _evaluation_references(name, sample, articles, selected, plan_sha, original, reference_snapshot,
                                                  reference_mode, include_text)
    references = {article["article_id"]: article[reference_column] for article in articles}
    context = dict(experiment_id=name, dataset=config.dataset, sample_id=config.sample, prompt=config.prompt,
                   model=config.model, primitive=config.primitive, backend=config.backend, choice_options=config.choice_options,
                   evaluation_policy=evaluation_policy, confidence_tolerance=tolerance,
                   references_sha256=fingerprint(references), **provenance)
    rows = [_evaluate_article(article, selected.get(article["article_id"]), context, threshold,
                              include_text=include_text) for article in articles]
    categories = Counter(row.get("confusion_category") for row in rows)
    uk_pos = sum(row.get("confusion_category") == policy.UK and row["reference_decision"] == screening.INCLUDE for row in rows)
    matrix = policy.Confusion(categories["TP"], categories["TN"], categories["FP"], categories["FN"],
                              uk_pos, categories[policy.UK] - uk_pos)
    abstentions = Counter((row["abstention_reason"], row["reference_decision"])
                          for row in rows if row.get("confusion_category") == policy.UK)
    native = Counter(row["native_choice"] for row in rows if row["evaluation_status"] == "evaluated")
    states = Counter(row["evaluation_status"] for row in rows)
    prompt = store.read_prompt(db, sample["dataset_id"], config.prompt)
    protocol = screening_protocols.for_request(db, prompt, config.primitive, config.choice_options)
    valid = sum(row["valid_prediction"] for row in rows)
    exclusions = [row for row in rows if row["operational_decision"] == screening.EXCLUDE]
    total = len(rows)
    corpus_metrics = {"N_valid_predictions": valid, "N_automatic_exclusions": len(exclusions),
                      "N_automatic_exclusions_without_reference": sum(row["reference_decision"] is None for row in exclusions),
                      "N_retained_without_valid_prediction": total - valid,
                      "execution_coverage": valid / total if total else None,
                      "corpus_work_saved": len(exclusions) / total if total else None,
                      "corpus_workload": (total - len(exclusions)) / total if total else None}
    summary = {
        **context, "confidence_threshold": threshold,
        "evaluation_status": "complete" if matrix.evaluated == len(rows) else "partial",
        "N_expected": len(rows), **matrix.counts(), "N_unevaluated": len(rows) - matrix.evaluated,
        "N_failed": states["failed"], "N_pending": states["pending"],
        "N_invalid": states["invalid"], "N_missing_reference": sum(row["reference_decision"] is None for row in rows),
        **policy.metrics(matrix), "N_confidence_discrepancies": sum(row.get("confidence_discrepancy", False) for row in rows),
        "prompt_sha256": prompt["adapted_sha256"],
        "evaluation_version": EVALUATION_VERSION, "experiment_input_sha256": plan_sha, "protocol_sha256": protocol.sha256,
        **corpus_metrics,
        "predictions_sha256": prediction_fingerprint(selected),
    }
    summary["evaluation_sha256"] = fingerprint({
        key: summary[key] for key in ("predictions_sha256", "references_sha256", "reference_snapshot_sha256",
                                      "evaluation_version", *POLICY_FIELDS)})
    choices = screening.choice_criteria(config.choice_options) if config.primitive == "choice" else ()
    summary.update({field: native[label] if label in choices else None for label, field in NATIVE_COUNTS.items()})
    for reason, code in policy.ABSTENTION_REASONS.items():
        positive, negative = (abstentions[reason, label] for label in (screening.INCLUDE, screening.EXCLUDE))
        summary.update({code: positive + negative, f"{code}_POS": positive, f"{code}_NEG": negative})
    evidence = None
    if include_requests:
        evidence = RequestEvidence(config, prompt["instructions"], {
            article_id: row["request_json"] for article_id, row in selected.items() if row["status"] == "ok"
        })
    return Report(summary, rows, evidence)


def _without_instructions(request: bytes, instructions: str, article_id: str, *,
                          expected_criteria: dict[str, str] | None = None) -> dict:
    try:
        payload = json.loads(request, parse_float=Decimal)
        question = payload["questions"][screening.QUESTION_ID]
        actual = question.pop("instructions")
    except (ValueError, KeyError, TypeError, AttributeError) as exc:
        raise ValueError(f"Invalid stored screening request for article {article_id!r}.") from exc
    if actual != instructions:
        raise ValueError(f"Stored request instructions differ from the registered prompt for article {article_id!r}.")
    if expected_criteria is not None:
        criteria = question.pop("criteria", None)
        if not isinstance(criteria, dict) or tuple(criteria.items()) != tuple(expected_criteria.items()):
            raise ValueError(f"Decision formulation has incompatible native criteria or ordering for article {article_id!r}.")
    return payload


def _prompt_difference(first: Report, second: Report, article_ids: set[str], *, decision_formulation: bool = False) -> str:
    left, right = first.evidence, second.evidence
    if left is None or right is None or left.requests.keys() != article_ids or right.requests.keys() != article_ids:
        raise ValueError("Prompt comparison requires accepted request evidence for every article.")
    if left.config.primitive != right.config.primitive or left.config.choice_options != right.config.choice_options:
        raise ValueError("Prompt comparison requires the same primitive and number of Choice options.")
    if replace(left.config, name=right.config.name, prompt=right.config.prompt) != right.config:
        raise ValueError("Prompt comparison requires matching saved experiment settings apart from the prompt and experiment ID.")
    if first.summary["prompt_sha256"] == second.summary["prompt_sha256"]:
        raise ValueError("Prompt comparison requires two different prompt fingerprints.")
    original, revised = None, None
    if decision_formulation:
        if (exclusion_formulation.PARENT_PROMPTS.get(right.config.prompt) != left.config.prompt
                or right.instructions != exclusion_formulation.transform(left.instructions, right.config.prompt)):
            raise ValueError("The decision formulation must be the exact registered TRUSTSE treatment of its parent.")
        original = screening.choice_criteria(left.config.choice_options)
        revised = exclusion_formulation.native_criteria(right.config.prompt, right.config.primitive, right.config.choice_options)
    for article_id in left.requests:
        before = _without_instructions(left.requests[article_id], left.instructions, article_id, expected_criteria=original)
        after = _without_instructions(right.requests[article_id], right.instructions, article_id, expected_criteria=revised)
        # Keep the order of native options and all other fields in the emitted payload.
        if before != after or json.dumps(before, default=str) != json.dumps(after, default=str):
            scope = "the authorized decision formulation" if decision_formulation else "instructions"
            raise ValueError(f"Prompt comparison found a request difference beyond {scope} for article {article_id!r}. "
                             "Check article text, native criteria, and other inference parameters.")
    difference = protocol_diff(left.instructions, right.instructions, left.config.prompt, right.config.prompt)
    if decision_formulation:
        difference += "\nNative Choice descriptions\n" + protocol_diff(
            json.dumps(original, indent=2) + "\n", json.dumps(revised, indent=2) + "\n",
            left.config.prompt + " criteria", right.config.prompt + " criteria")
    return difference


def compare(first: Report, second: Report, *, prompt_comparison: bool = False, decision_formulation: bool = False) -> Comparison:
    if prompt_comparison and decision_formulation:
        raise ValueError("Select one controlled comparison mode.")
    controlled = prompt_comparison or decision_formulation
    experiments.require_same_backend(report.summary["backend"] for report in (first, second))
    fields = ("dataset", "model") if controlled else ("dataset", "model", "prompt", "prompt_sha256")
    if controlled:
        if any(report.summary["evaluation_status"] != "complete" for report in (first, second)):
            raise ValueError("Controlled prompt comparison requires two complete evaluations.")
        fields += POLICY_FIELDS + REFERENCE_PROVENANCE_FIELDS
    for field in fields:
        if first.summary.get(field) != second.summary.get(field):
            raise ValueError(f"Paired comparison requires matching {field}.")
    first_builds, second_builds = (
        {row.get("model_returned") or None for row in report.articles if row["evaluation_status"] == "evaluated"}
        for report in (first, second)
    )
    if not controlled:
        first_builds.discard(None)
        second_builds.discard(None)
    if ((first_builds and second_builds) or controlled) and (
        first_builds != second_builds or len(first_builds) != 1 or None in first_builds
    ):
        raise ValueError("Paired comparison requires a common returned model build. Review cross-build results separately.")
    first_rows = {row["article_id"]: row for row in first.articles}
    second_rows = {row["article_id"]: row for row in second.articles}
    if first_rows.keys() != second_rows.keys():
        raise ValueError("Paired comparison requires exactly the same article IDs.")
    diff = None
    if controlled:
        diff = _prompt_difference(first, second, set(first_rows), decision_formulation=decision_formulation)
    mode = "decision_formulation" if decision_formulation else "prompt" if prompt_comparison else "primitive"
    provenance = {"comparison_mode": mode,
                  **{f"{side}_{field}": report.summary.get(field)
                     for side, report in (("first", first), ("second", second)) for field in ("prompt", "prompt_sha256")}}
    counts = dict.fromkeys(AGREEMENT_COUNTS, 0)
    binary_applicable = all(report.summary.get("choice_options") != 4 for report in (first, second))
    if not binary_applicable:
        counts.update(same_binary=None, different_binary=None)
    transitions = Counter()
    rows = []
    for article_id, left in first_rows.items():
        right = second_rows[article_id]
        references = {field: left[field] for field in REFERENCE_FIELDS}
        if any(value != right[field] for field, value in references.items()):
            raise ValueError(f"Paired comparison found incompatible human references for article {article_id!r}.")
        row = {"article_id": article_id, "backend": first.summary["backend"], **references, **provenance}
        for side, article in (("first", left), ("second", right)):
            row.update({f"{side}_{field}": article.get(field) for field in PAIRED_VALUES})
        if left["evaluation_status"] == right["evaluation_status"] == "evaluated":
            left_decision, right_decision = left["screening_decision"], right["screening_decision"]
            transitions[left["reference_decision"], left_decision, right_decision] += 1
            if binary_applicable:
                binary_agreement = left["binary_decision"] == right["binary_decision"]
                row["binary_agreement"] = binary_agreement
                counts["same_binary" if binary_agreement else "different_binary"] += 1
            screening_agreement = left_decision == right_decision
            row["screening_agreement"] = screening_agreement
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
    context = {f"{side}_{field}": report.summary.get(field)
               for side, report in (("first", first), ("second", second))
               for field in ("experiment_id", *POLICY_FIELDS)}
    matrices = [
        {**context, **provenance, "references_sha256": first.summary.get("references_sha256"),
         "reference_decision": reference, "first_screening_decision": before,
         "second_screening_decision": after, "count": transitions[reference, before, after]}
        for reference in (screening.INCLUDE, screening.EXCLUDE)
        for before in SCREENING_DECISIONS for after in SCREENING_DECISIONS
    ]
    return Comparison(rows, counts, matrices, diff)


def _diagnostics(reports: list[Report]) -> tuple[list[dict], list[dict]]:
    native_categories = []
    confidence = []
    for report in reports:
        context = {field: report.summary[field] for field in DIAGNOSTIC_CONTEXT}
        rows = [row for row in report.articles if row["evaluation_status"] == "evaluated"]
        if report.summary["primitive"] == "choice":
            counts = Counter((row["native_choice"], row["reference_decision"]) for row in rows)
            for label in screening.choice_criteria(report.summary["choice_options"]):
                pos, neg = (counts[label, ref] for ref in (screening.INCLUDE, screening.EXCLUDE))
                native_categories.append({**context, "native_choice": label, "human_include": pos, "human_exclude": neg,
                                          "total": pos + neg, "human_include_proportion": pos / (pos + neg) if pos + neg else None})
        groups = [("reference_decision", (screening.INCLUDE, screening.EXCLUDE)),
                  ("confusion_category", ("TP", "TN", "FP", "FN", policy.UK))]
        if report.summary["choice_options"] == 4:
            groups.append(("native_choice", screening.FOUR_CHOICE_CRITERIA))
        values = {("all", "all"): [row["derived_confidence"] for row in rows]}
        values.update({(field, label): [row["derived_confidence"] for row in rows if row[field] == label]
                       for field, labels in groups for label in labels})
        for (group, label), margins in values.items():
            stats = (mean(margins), median(margins), min(margins), max(margins)) if margins else (None,) * 4
            confidence.append({**context, "group": group, "label": label, "count": len(margins),
                               **dict(zip(CONFIDENCE_FIELDS[-4:], stats))})
    return native_categories, confidence


def require_complete(reports: list[Report]) -> None:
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
    fields = (*CONTEXT_FIELDS[1:], *POLICY_FIELDS, "evaluation_status", *SIZE_FIELDS, *CONFUSION_FIELDS,
              *METRIC_FIELDS, *CORPUS_FIELDS, "MI", "ME", "LOW_CONF_INCLUDE", "LOW_CONF_EXCLUDE",
              "N_confidence_discrepancies")
    widths = [max(16, *(len(str(summary[field])) for field in (*CONTEXT_FIELDS, "evaluation_policy"))) for summary in summaries]
    print(f"{'Measure':<27}" + "  " + "  ".join(f"{row['experiment_id']:>{width}}" for row, width in zip(summaries, widths)))
    for field in fields:
        values = [summary[field] for summary in summaries]
        formatted = ["N/A" if value is None else f"{value:.4f}" if isinstance(value, float) else str(value)
                     for value in values]
        print(f"{field:<27}" + "  " + "  ".join(f"{value:>{width}}" for value, width in zip(formatted, widths)))
    if any(summary["backend"] == "mock" for summary in summaries):
        print("MockJev scores are synthetic workflow checks.")
    if any(summary["reference_mode"] == "legacy_current_unverified" for summary in summaries):
        print("Historical compatibility mode uses current research labels. Use reproduce with verified evidence for original references.")
    for row in summaries:
        if row["N_confidence_discrepancies"]:
            choice = "Binary Choice" if row["choice_options"] == 2 else "Four-way Choice"
            print(f"Warning: {choice} confidence differences above {row['confidence_tolerance']:.6g} "
                  f"in {row['experiment_id']} are diagnostic. Native values are preserved.")
    if any(summary["evaluation_status"] == "partial" for summary in summaries):
        print("Partial evaluation. N_unevaluated counts distinct articles. N_missing_reference can overlap "
              "with failures, pending attempts, and invalid predictions. Each column uses its own valid population.")
    if paired:
        if paired.prompt_diff is not None:
            print("\nControlled comparison. Verified changes in the saved requests.")
            print(paired.prompt_diff, end="\n")
        print("\nPaired counts")
        for key, value in paired.counts.items():
            print(f"  {key}: {'N/A' if value is None else value}")


def _export(output: Path, reports: list[Report], paired: Comparison | None, *, include_text: bool) -> None:
    native_categories, confidence = _diagnostics(reports)
    text_fields = ("title", "abstract") if include_text else ()
    tables = {
        "summary.csv": (SUMMARY_FIELDS, [report.summary for report in reports]),
        "articles.csv": (ARTICLE_FIELDS + text_fields,
                         [article for report in reports for article in report.articles]),
        "native-categories.csv": (NATIVE_CATEGORY_FIELDS, native_categories),
        "confidence.csv": (CONFIDENCE_FIELDS, confidence),
    }
    if paired:
        tables["paired.csv"] = (PAIRED_FIELDS, paired.articles)
        tables["transitions.csv"] = (TRANSITION_FIELDS, paired.transitions)
        text_by_id = {row["article_id"]: {field: row[field] for field in text_fields} for row in reports[0].articles}
        tables["baseline-errors.csv"] = (PAIRED_FIELDS + text_fields,
                                         [{**row, **text_by_id[row["article_id"]]} for row in paired.articles
                                          if row["first_confusion_category"] in ("FP", "FN")])
    files = {output / name: b"\xef\xbb\xbf" + csv_bytes(fields, ([row.get(field) for field in fields] for row in rows))
             for name, (fields, rows) in tables.items()}
    if paired and paired.prompt_diff is not None:
        files[output / "prompt-diff.txt"] = paired.prompt_diff.encode("utf-8")
    with new_artifacts(files, directory=output):
        pass


def report(database: Path, names: list[str], threshold: Decimal | None, *, paired: bool, allow_partial: bool,
           include_text: bool, output: Path | None, prompt_comparison: bool = False, decision_formulation: bool = False,
           reference_snapshot: snapshots.Snapshot | None = None, reference_mode: str = "auto") -> None:
    if len(names) != len(set(names)):
        raise ValueError("Select each experiment once.")
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        reports = [evaluate(db, name, threshold, include_text=include_text,
                            include_requests=prompt_comparison or decision_formulation,
                            reference_snapshot=reference_snapshot, reference_mode=reference_mode)
                   for name in names]
    experiments.require_same_backend(item.summary["backend"] for item in reports)
    if not allow_partial:
        require_complete(reports)
    comparison = compare(*reports, prompt_comparison=prompt_comparison, decision_formulation=decision_formulation) if paired else None
    if output is not None:
        _export(output, reports, comparison, include_text=include_text)
    _print_report(reports, comparison)
    if output is not None:
        print(f"\nSaved evaluation CSVs in {output}.")
