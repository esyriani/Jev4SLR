"""Analyze saved TRUSTSE development predictions and freeze the two 8C policies."""

import argparse
import csv
import json
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from jev_screening import evaluation, evaluation_reports, exclusion_policy as policy, experiment_db, screening_protocols
from jev_screening.operating_points import best_observed, nondominated
from jev_screening.reference_snapshots import fingerprint, load as load_snapshot
from jev_screening.screening_analysis import ranking_metrics
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts.audit_trustse_alignment import historical_confusion_matrices

RESULTS = Path("results/evaluation")
OUTPUT = RESULTS / "8c-trustse-exclusion-policy"
SAMPLES = ("D1", "D2")
CONFIGURATIONS = {"Jev-Binary": 2, "Jev-FourWay": 4}
PRELIMINARY = {
    ("Jev-Binary", policy.PROBABILITY): (5, 8, 12, 13),
    ("Jev-FourWay", policy.PROBABILITY): (4, 7, 8, 12),
    ("Jev-FourWay", "inclusion_exclusion_margin"): (4, 7, 8, 12),
    ("Jev-FourWay", policy.TOP_TWO): (5, 6, 8, 12),
    ("Jev-FourWay", "directional_margin"): (3, 8, 8, 8),
    ("Jev-FourWay", "non_exclusion_margin"): (4, 7, 8, 11),
}
CHECKED_FIELDS = (*evaluation_reports.PREDICTION_FIELDS, "derived_confidence", "reference_decision_raw", "reference_decision",
                  "screening_decision", "abstention_reason", "confusion_category")


def load_development(database, study, verified_references):
    shortlist = study / "shortlist.json"
    document = json.loads(shortlist.read_bytes())
    path = study / document["prediction_csv"]
    if digest(path.read_bytes()) != document["prediction_csv_sha256"]:
        raise ValueError("The saved 8B development prediction export has changed.")
    with path.open(encoding="utf-8", newline="") as stream:
        baseline = {(row["experiment_id"], row["article_id"]): row for row in csv.DictReader(stream)}
    candidates = {item["configuration"]: item for item in document["selected_candidates"]}
    if candidates.keys() != CONFIGURATIONS.keys():
        raise ValueError("The 8B shortlist must contain exactly Jev-Binary and Jev-FourWay.")
    populations, metadata, membership, reference_files, normalization = {}, {}, {}, {}, {}
    with experiment_db.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        for config, count in CONFIGURATIONS.items():
            conditions = candidates[config]
            names = [item["experiment_id"] for item in conditions["evidence"]]
            if conditions["choice_options"] != count or names != [config, config + "-D2"]:
                raise ValueError(f"Unexpected 8B evidence for {config}.")
            for sample, evidence in zip(SAMPLES, conditions["evidence"]):
                experiment = evidence["experiment_id"]
                ref_path = verified_references / f"{experiment}.json"
                reference_files[experiment] = digest(ref_path.read_bytes())
                snapshot = load_snapshot(ref_path)
                report = evaluation_reports.evaluate(db, experiment, evaluation.DEFAULT_CONFIDENCE_THRESHOLD,
                                                     reference_snapshot=snapshot, reference_mode="reproduce",
                                                     include_requests=True)
                evaluation_reports.require_complete([report])
                summary = report.summary
                if (summary["backend"] != "openrouter" or summary["choice_options"] != count or summary["N"] != 30
                        or summary["N_positive"] != 15
                        or {row["model_returned"] for row in report.articles} != {evidence["returned_build"]}
                        or any(summary.get(field) != value for field, value in evidence.items() if field != "returned_build")):
                    raise ValueError(f"{experiment} provenance differs from the shortlist.")
                rows = report.articles
                for row in rows:
                    saved = baseline[experiment, row["article_id"]]
                    if any(saved[field] != ("" if row.get(field) is None else str(row[field])) for field in CHECKED_FIELDS):
                        raise ValueError(f"Existing zero-cutoff evaluation changed for {experiment}/{row['article_id']}.")
                records = [(ref.article.article_id, ref.content_sha256, ref.raw(snapshot.basis), ref.label)
                           for ref in snapshot.references]
                if sample in membership and records != membership[sample]:
                    raise ValueError("The candidates must use the same ordered article and reference evidence.")
                membership[sample] = records
                parsed = [policy.from_prediction(row, count) for row in rows]
                if any(item.status != "valid" or item.decision != row["screening_decision"] for item, row in zip(parsed, rows)):
                    raise ValueError("Exclusion routing diverges from the established zero-cutoff policy.")
                counts = Counter(str(sum(item.probabilities)) for item in parsed)
                normalization[experiment] = {"probability_sum_counts": dict(counts)}
                if count == 2:
                    normalization[experiment]["existing_margin_disagreements_on_definite_exclude"] = sum(
                        item.score(policy.CONFIDENCE) != Fraction(row["derived_confidence"])
                        for item, row in zip(parsed, rows) if item.decision == "EXCLUDE")
                prompt = experiment_db.read_prompt(db, snapshot.dataset_id, summary["prompt"])
                definition = screening_protocols.for_request(db, prompt, summary["primitive"], count)
                accepted = report.evidence.requests
                for payload in accepted.values():
                    question = json.loads(payload)["questions"]["screening"]
                    if (question["instructions"] != definition.instructions or
                            tuple(question["criteria"].items()) != tuple(definition.criteria.items())):
                        raise ValueError(f"{experiment} request evidence differs from the registered protocol.")
                artifact = {**evidence, "reference_snapshot_sha256": snapshot.sha256,
                            "request_hashes_sha256": fingerprint({key: digest(body) for key, body in accepted.items()})}
                if sample == "D1":
                    metadata[config] = {"dataset": summary["dataset"], "prompt": summary["prompt"], "choice_options": count,
                                        "primitive": definition.primitive, "backend": summary["backend"], "model": summary["model"],
                                        "returned_build": evidence["returned_build"], "prompt_sha256": summary["prompt_sha256"],
                                        "protocol_sha256": summary["protocol_sha256"],
                                        "native_outcomes": [{"identifier": o.identifier, "description": o.description}
                                                            for o in definition.outcomes],
                                        "development_experiments": []}
                else:
                    for field in ("model", "returned_build", "prompt_sha256", "protocol_sha256"):
                        if metadata[config][field] != evidence[field]:
                            raise ValueError(f"{config} differs across development splits on {field}.")
                metadata[config]["development_experiments"].append(artifact)
                populations[sample, config] = parsed
            populations["pooled", config] = populations["D1", config] + populations["D2", config]
    if len({record[0] for rows in membership.values() for record in rows}) != 60:
        raise ValueError("D1 and D2 must be disjoint.")
    provenance = {"shortlist_sha256": digest(shortlist.read_bytes()), "8b_predictions_sha256": document["prediction_csv_sha256"],
                  "verified_reference_file_sha256": reference_files, "population_sha256": fingerprint(membership),
                  "probability_normalization_audit": normalization,
                  "samples": {label: {"articles": len(rows), "ordered_membership_sha256": fingerprint([r[0] for r in rows]),
                                      "reference_and_content_sha256": fingerprint(rows)} for label, rows in membership.items()}}
    return populations, metadata, provenance


def _equivalence(articles, probability_points, options):
    alternate = policy.observed_points(articles, policy.CONFIDENCE)
    primary = [(result.point.threshold, result.excluded) for result in probability_points]
    expected = [(None if score is None else policy.confidence_equivalent(score, options), excluded)
                for score, excluded in primary]
    if [(result.point.threshold, result.excluded) for result in alternate] != expected:
        raise ValueError("The affine score transformation changed an exclusion set.")
    for item in articles:
        value = item.score(policy.PROBABILITY)
        if value is not None and item.score(policy.CONFIDENCE) != policy.confidence_equivalent(value, options):
            raise ValueError("The affine score transformation changed the ranking or a tie.")


def _diagnostic(articles, score, context):
    definite = [(value, item.reference == "EXCLUDE") for item in articles if (value := item.score(score)) is not None]
    return {**context, "conditional_population": "valid zero-cutoff EXCLUDE",
            "N_corpus": len(articles), "N_definite_EXCLUDE": len(definite),
            "min_score_exact": str(min(value for value, _ in definite)) if definite else None,
            "max_score_exact": str(max(value for value, _ in definite)) if definite else None,
            **ranking_metrics(definite)}


def analyze(populations):
    tables = defaultdict(list)
    by_key, transfers = {}, defaultdict(list)
    for (sample, config), articles in populations.items():
        count = CONFIGURATIONS[config]
        for score in policy.distinct_scores(count):
            key = sample, config, score
            points = policy.observed_points(articles, score)
            by_key[key] = points
            context = {"sample": sample, "configuration": config, "score": score, "formula": policy.FORMULAS[count][score]}
            diagnostic = _diagnostic(articles, score, context)
            tables["exclusion-score-diagnostics"].append(diagnostic | {"equivalent_to": None})
            if score == policy.PROBABILITY:
                _equivalence(articles, points, count)
                tables["exclusion-score-diagnostics"].append(
                    _diagnostic(articles, policy.CONFIDENCE, context | {"score": policy.CONFIDENCE,
                                                                       "formula": policy.FORMULAS[count][policy.CONFIDENCE]})
                    | {"equivalent_to": policy.PROBABILITY})
            frontier = set(nondominated([result.point for result in points], include_no_prefiltering=True))
            for result in points:
                row = context | result.metrics() | {"nondominated": result.point in frontier}
                tables["exact-operating-points"].append(row)
                if row["nondominated"]:
                    tables["pareto-operating-points"].append(row)
            if sample == "pooled":
                for cap, anticipated in enumerate(PRELIMINARY[config, score]):
                    point = best_observed([result.point for result in points], cap)
                    best = max(len(result.excluded) for result in points if result.point.matrix.fn <= cap)
                    if point is None or not point.excluded:
                        point = points[-1].point
                    if len(point.excluded) != best:
                        raise ValueError("The Pareto operating-point selection differs from full enumeration.")
                    row = next(result.metrics() for result in points if result.point == point)
                    tables["matched-fn-budgets"].append(
                        context | row | {"maximum_FN": cap, "observed_exclusions": best, "preliminary_exclusions": anticipated,
                                         "preliminary_verified": best == anticipated})
    for config, count in CONFIGURATIONS.items():
        for score in policy.distinct_scores(count):
            for source, target in (SAMPLES, SAMPLES[::-1]):
                chosen, outcome = policy.transfer(by_key[source, config, score], populations[target, config], score)
                transfers[config, score].append(outcome)
                fields = ("point_kind", "threshold_exact", "N_expected", "N_automatic_exclusions", "TN", "FN",
                          "work_saved", "prefiltering_loss", "excluded_article_ids")
                tables["threshold-transfer"].append({"configuration": config, "score": score, "training_sample": source,
                                                     "evaluation_sample": target,
                                                     **{f"{name}_{field}": result.metrics()[field]
                                                        for name, result in (("training", chosen), ("transfer", outcome))
                                                        for field in fields}})
    return tables, by_key, transfers


def select(by_key, transfers):
    primary = policy.best_zero_fn(by_key["pooled", "Jev-Binary", policy.PROBABILITY])
    probability = policy.best_zero_fn(by_key["pooled", "Jev-FourWay", policy.PROBABILITY])
    top_two = policy.best_zero_fn(by_key["pooled", "Jev-FourWay", policy.TOP_TWO])
    probability_transfers, top_two_transfers = (transfers["Jev-FourWay", score] for score in (policy.PROBABILITY, policy.TOP_TWO))
    baseline = [(len(result.excluded), result.point.matrix.fn) for result in probability_transfers]
    alternative = [(len(result.excluded), result.point.matrix.fn) for result in top_two_transfers]
    transfer_improved = (all(new_fn <= old_fn for (_, old_fn), (_, new_fn) in zip(baseline, alternative))
                         and (any(new_fn < old_fn for (_, old_fn), (_, new_fn) in zip(baseline, alternative))
                              or (all(new_n >= old_n for (old_n, _), (new_n, _) in zip(baseline, alternative))
                                  and alternative != baseline)))
    use_top_two = len(top_two.excluded) > len(probability.excluded) or transfer_improved
    return {"Jev-Binary": (policy.PROBABILITY, primary),
            "Jev-FourWay": (policy.TOP_TWO, top_two) if use_top_two else (policy.PROBABILITY, probability)}


def _write_csv(rows):
    fields = tuple(dict.fromkeys(key for row in rows for key in row))
    return csv_bytes(fields, ([row.get(key) for key in fields] for row in rows))


def run(args):
    populations, metadata, provenance = load_development(args.database, args.study, args.references)
    tables, points, transfers = analyze(populations)
    selected = select(points, transfers)
    historical = historical_confusion_matrices(args.historical_matrices)
    tables["historical-gpt4-metrics"] = [{"prompt": prompt, "backend": "historical_gpt4_turbo", **matrix.counts(),
                                         **evaluation.metrics(matrix)} for prompt, matrix in historical.items()]
    alignment = json.loads((args.alignment / "reference-snapshot-manifest.json").read_bytes())
    population_file = args.alignment / "evaluation-populations.json"
    if digest(population_file.read_bytes()) != alignment["output_sha256"][population_file.name]:
        raise ValueError("The approved benchmark membership artifact changed.")
    benchmark = next(row for row in json.loads(population_file.read_bytes()) if row["population"] == "curation_eligible_candidate")
    if (benchmark["count"], benchmark["include"], benchmark["exclude"]) != (530, 109, 421):
        raise ValueError("The approved TRUSTSE curation population differs from the comparative plan.")
    if any((m.evaluated, m.positives, m.negatives) != (530, 109, 421) for m in historical.values()):
        raise ValueError("The archival operating points do not have the approved aggregate denominators.")
    frozen = []
    left, right = (selected[c][1] for c in CONFIGURATIONS)
    shared = sorted(left.excluded & right.excluded)
    overlap = {"intersection": shared, "Jev-Binary_only": sorted(left.excluded - right.excluded),
               "Jev-FourWay_only": sorted(right.excluded - left.excluded), "union": sorted(left.excluded | right.excluded)}
    for config, (score, result) in selected.items():
        options = CONFIGURATIONS[config]
        point = result.metrics()
        frozen.append({**metadata[config], "configuration": config, "score": score, "formula": policy.FORMULAS[options][score],
                       "threshold_exact": point["threshold_exact"],
                       "threshold_decimal": str(point["threshold"]) if point["threshold"] is not None else None,
                       "point_kind": point["point_kind"], "development_metrics": point,
                       "development_excluded_ids": sorted(result.excluded)})
        split_results = {sample: policy.evaluate(populations[sample, config], score, result.point.threshold) for sample in SAMPLES}
        if frozenset().union(*(part.excluded for part in split_results.values())) != result.excluded:
            raise ValueError("The frozen policy produced different exclusions when evaluated by development split.")
        tables["frozen-policy-effectiveness"].extend({"configuration": config, "score": score, "sample": sample, **part.metrics()}
                                                     for sample, part in {**split_results, "pooled": result}.items())
        for row in result.rows:
            tables["selected-exclusion-sets"].append({"configuration": config, "score": score,
                                                     "threshold_exact": point["threshold_exact"], "article_id": row.article.article_id,
                                                     "reference_decision": row.article.reference, "zero_cutoff_decision": row.article.decision,
                                                     "score_exact": str(row.score) if row.score is not None else None,
                                                     "route": row.route, "screening_decision": row.decision, "reason": row.reason,
                                                     "excluded": row.article.article_id in result.excluded,
                                                     "excluded_by_both": row.article.article_id in shared})
    manifest = {"version": 1, "policy": policy.POLICY_ID, "development_provenance": provenance, "policies": frozen,
                "development_exclusion_overlap": overlap,
                "rules": {"score_precision": "Exact rational arithmetic over stored decimal probabilities.",
                          "qualification": "Only the existing zero-cutoff EXCLUDE decision can be scored and automatically excluded.",
                          "binary_tie": "P(INCLUDE) >= 1/2 is INCLUDE.",
                          "four_way": "Preserve the native maximum category and retain both MAYBE categories as UK.",
                          "threshold": "Exclude only on score >= threshold. Null threshold is the explicit no-prefiltering policy.",
                          "include": "Retain definite INCLUDE for human validation at every threshold.",
                          "failure": "Failed, missing, pending, or invalid predictions go to human screening with a separate status."},
                "selection_procedure": {"primary": "Jev-Binary exclusion probability",
                                        "secondary": "Prefer Jev-FourWay top-two margin for higher pooled zero-FN savings or better transfer. "
                                                     "Transfer favors fewer FN without increases in either direction, then more "
                                                     "exclusions when FN counts agree.",
                                        "threshold": "Maximize pooled D1+D2 exclusions at zero FN. Ties choose the lowest observed "
                                                     "definite-EXCLUDE score. Use no prefiltering when no correct exclusion qualifies.",
                                        "threshold_transfer": "Select separately on D1 and D2, then apply the selected value to the other split.",
                                        "benchmark_predictions_used": False},
                "benchmark": {"N": 530, "include": 109, "exclude": 421,
                              "curation_dataset_sha256": alignment["candidate_curation_dataset_sha256"],
                              "ordered_eligible_membership_sha256": fingerprint(benchmark["membership"]),
                              "historical_article_equivalence_verified": False,
                              "historical_matrices_sha256": digest(args.historical_matrices.read_bytes()),
                              "reference": "Stored SLR paper? benchmark annotation.",
                              "development_overlap": "Disclose verified and ambiguous overlap using the 8A audit."}}
    manifest["policy_sha256"] = fingerprint(manifest)
    manifest["frozen_utc"] = experiment_db.utc_now()
    from scripts.trustse_exclusion_reports import plot_frontiers, write_narrative
    files = {f"{name}.csv": _write_csv(rows) for name, rows in tables.items()}
    files["frozen-policy-manifest.json"] = json_bytes(manifest)
    files["work-saved-evidence-loss.png"] = plot_frontiers(tables["pareto-operating-points"], selected)
    tests = None
    if args.test_results:
        result = args.test_results.read_bytes()
        tree = ElementTree.fromstring(result)
        suites = [tree] if tree.tag == "testsuite" else list(tree.findall("testsuite"))
        counts = {key: sum(int(suite.get(key, "0")) for suite in suites)
                  for key in ("tests", "failures", "errors", "skipped")}
        if not counts["tests"] or counts["failures"] or counts["errors"]:
            raise ValueError("The supplied automated test report does not show a passing suite.")
        tests = {"passed": counts["tests"] - counts["skipped"]}
        files["automated-tests.xml"] = result
    files.update({name: text.encode("utf-8") for name, text in write_narrative(tables, manifest, tests).items()})
    files["report-sha256.json"] = json_bytes({name: digest(data) for name, data in files.items()})
    with new_artifacts({args.output / name: data for name, data in files.items()}, directory=args.output):
        pass
    print(f"Saved {len(files)} offline 8C artifacts in {args.output}. No inference was executed.")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=experiment_db.DEFAULT_DATABASE)
    parser.add_argument("--study", type=Path, default=RESULTS / "8b-trustse-selection")
    parser.add_argument("--references", type=Path, default=RESULTS / "6c-prep/verified-references-v1")
    parser.add_argument("--alignment", type=Path, default=RESULTS / "8a-trustse-alignment")
    parser.add_argument("--historical-matrices", type=Path,
                        default=Path("data/reference/trustse-historical/confusion-matrices.csv"))
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--test-results", type=Path, help="optional passing pytest JUnit XML to archive")
    args = parser.parse_args(argv)
    if args.output.exists():
        parser.error("Choose a fresh output directory.")
    run(args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
