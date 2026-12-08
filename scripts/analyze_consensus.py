"""Analyze frozen GPT and Jev consensus, using only persisted benchmark evidence."""

import argparse
import json
from collections import Counter, defaultdict
from fractions import Fraction
from pathlib import Path
from xml.etree import ElementTree

from jev_screening import consensus, evaluation, exclusion_policy
from jev_screening.screening import EXCLUDE, INCLUDE
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts import analyze_cross_slr as benchmark
from scripts.consensus_tables import (ANALYTICAL, CONFIGS, aggregates, bounds, envelope_comparison, exact_counts,
                                      matched_rows, matched_sensitivity, matrix_values, operating_rows)
from scripts.historical_outcomes import GOLD_BY_OUTCOME, historical_records
from scripts.prepare_cross_slr import ALIASES, read_rows

ROOT = Path("results/evaluation/11-bernoulli")
OUTCOME = {"TP": INCLUDE, "FP": INCLUDE, "TN": EXCLUDE, "FN": EXCLUDE, "UK": evaluation.UK}


def gpt_pairs(prompts):
    left, right = (prompts[name] for name in ("COT", "SELECTION"))
    if not left or left.keys() != right.keys():
        raise ValueError("Historical COT and SELECTION require the same article identifiers.")
    pairs = []
    for key in sorted(left):
        a, b = left[key], right[key]
        gold = {GOLD_BY_OUTCOME.get(a), GOLD_BY_OUTCOME.get(b)} - {None}
        if len(gold) == 1:
            reference = next(iter(gold))
            source = "both_definite_agree" if "UK" not in (a, b) else "one_definite"
        else:
            reference, source = None, "conflicting_definite_gold" if gold else "both_uk"
        pairs.append(consensus.Pair(key, OUTCOME[a], OUTCOME[b], reference, source))
    return pairs


def archived_arms(archive, archived):
    matrices = []
    for name in ("COT", "SELECTION"):
        counts = Counter(archive[name].values())
        row = next(row for row in archived if row["configuration"] == name and row["basis"] == "historical_archive")
        if any(row[code] != counts[code] for code in OUTCOME):
            raise ValueError(f"{name} article outcomes and the historical aggregate disagree.")
        matrices.append(evaluation.Confusion(counts["TP"], counts["TN"], counts["FP"], counts["FN"], 0, counts["UK"]))
    return tuple(matrices)


def jev_evidence(results):
    first, second = (results[name] for name in ("Jev-Binary", "Jev-FourWay"))
    arms = [arm[1] for arm in (first, second)]
    references = [{row.article_id: row.reference for row in arm} for arm in arms]
    if references[0] != references[1]:
        raise ValueError("Jev experiment reference snapshots disagree.")
    if (first[0]["score"], first[0]["threshold_exact"], second[0]["score"], second[0]["threshold_exact"]) != (
            exclusion_policy.PROBABILITY, "91/100", exclusion_policy.TOP_TWO, "23/50"):
        raise ValueError("Jev consensus requires the frozen Jev-Binary and Jev-FourWay policies.")
    scores = [result[0]["score"] for result in (first, second)]
    routed = [exclusion_policy.evaluate(arm, score, result[0]["threshold_exact"])
              for arm, score, result in zip(arms, scores, (first, second))]
    pairs = consensus.jev_pairs(references[0], [result.rows for result in routed])
    matrices = tuple(result.point.matrix for result in routed)
    gates = {key: result for key, result in zip(("left", "right"), routed)}
    curves = {name: [consensus.Point((point.point.threshold,), point.point.matrix)
                     for point in exclusion_policy.observed_points(arm, score)]
              for name, score, arm in zip(CONFIGS[3:5], scores, arms)}
    curves[CONFIGS[5]] = list(consensus.paired_points(references[0], arms, scores))
    return pairs, matrices, gates, curves


def article_rows(dataset, config, pairs, fingerprints, gates=None, archives=None):
    routed = {key: {row.article.article_id: row for row in value.rows} for key, value in (gates or {}).items()}
    for p in pairs:
        sides = {}
        if gates:
            for key in ("left", "right"):
                row = routed[key][p.article_id]
                item = row.article
                sides |= {f"{key}_native_operational": item.decision, f"{key}_status": item.status,
                          f"{key}_score_exact": str(row.score) if row.score is not None else None,
                          f"{key}_route_reason": row.reason}
            for (key, labels) in (("left", (INCLUDE, EXCLUDE)),
                                  ("right", (INCLUDE, EXCLUDE, "MAYBE_INCLUDE", "MAYBE_EXCLUDE"))):
                probabilities = routed[key][p.article_id].article.probabilities
                sides.update({f"{key}_p_{label.lower()}": str(value) for label, value in zip(labels, probabilities)})
        if archives:
            sides |= {"left_archived_outcome": archives["COT"][p.article_id],
                      "right_archived_outcome": archives["SELECTION"][p.article_id]}
        yield {"dataset": dataset, "configuration": config, "article_id": p.article_id,
               "reference": p.reference, "reference_source": p.reference_source,
               "left_decision": p.left, "right_decision": p.right, "decision": p.decision,
               "confusion": evaluation.classify(p.reference, p.decision) if p.reference else (
                   evaluation.UK if p.decision == evaluation.UK else None),
               **fingerprints, **sides}


def family_tables(dataset, names, pairs, singles, known_positives, tables):
    a, b, combined, analytical = names
    record = defaultdict(list)
    total = len(pairs)
    statuses = Counter(p.reference_source for p in pairs)
    headline = {"dataset": dataset, "configuration": combined}
    agreements = Counter((p.left, p.right) for p in pairs)
    for (left, right), number in sorted(agreements.items()):
        tables["decision-pair-counts"].append(headline | {"left": left, "right": right, "count": number, "share": number / total})
    include, exclude, both_uk = (agreements[label, label] for label in (*consensus.LABELS, consensus.UK))
    tables["agreement"].append(headline | {"N": total, "agree_include": include, "agree_exclude": exclude,
        "agree_uk": both_uk, "agreement_rate": (include + exclude + both_uk) / total,
        "definite_agreement_rate": (include + exclude) / total,
        "opposite_definite_disagreements": agreements[INCLUDE, EXCLUDE] + agreements[EXCLUDE, INCLUDE],
        "disagreement_rate": 1 - (include + exclude + both_uk) / total,
        "unidentified_references": sum(p.reference is None for p in pairs),
        "both_uk_reference_unknown": statuses["both_uk"], "conflicting_reference": statuses["conflicting_definite_gold"]})

    diagnostics, deviations = defaultdict(list), []
    for index, (cells, arms, observed, unknown) in enumerate(consensus.scenarios(pairs, singles, known_positives), 1):
        expected = consensus.independence(*arms)
        context = headline | {"scenario": index, "N_positive": observed.positives,
                              "N_negative": observed.negatives}
        if unknown:
            tables["historical-uk-sensitivity"].append(context | {
                "unknown_include_allocation": " | ".join(f"{left}/{right}={n}" for (left, right), n in sorted(unknown.items())),
                "both_uk_include": unknown.get((consensus.UK, consensus.UK), 0),
                "conflicting_reference_include": sum(n for pair, n in unknown.items() if pair != (consensus.UK, consensus.UK)),
                **{f"{side}_UK_{label}": n for side, arm in zip(("COT", "SELECTION"), arms)
                   for label, n in (("POS", arm.uk_pos), ("NEG", arm.uk_neg))},
                "consensus_UK_POS": observed.uk_pos, "consensus_UK_NEG": observed.uk_neg})
        observed_values, expected_values = map(matrix_values, (observed, expected))
        tables["analytical-scenarios"].append(context | {"configuration": analytical} | expected_values | exact_counts(expected))
        tables["empirical-scenarios"].append(context | observed_values)
        delta = {metric: value - expected_values[metric] if value is not None and expected_values[metric] is not None else None
                 for metric, value in observed_values.items()}
        deviations.append(delta)
        tables["independence-deviation-scenarios"].append(context | delta)
        for gold in consensus.LABELS:
            summary = consensus.overlap(cells, gold)
            diagnostics[gold].append(summary)
            tables["dependence-scenarios"].append(context | {"reference": gold} | summary)
        for config, matrix in zip(names, (*arms, observed, expected)):
            record[config].append(matrix)
    if not record:
        raise ValueError(f"{dataset} / {combined} has no feasible reference allocation.")
    tables["independence-deviations"].append(headline | {"scenarios": len(deviations)} | bounds(deviations))
    for gold, values in diagnostics.items():
        tables["dependence-summary"].append(headline | {"reference": gold, "scenarios": len(values)} | bounds(values))
    for name, matrices in record.items():
        key = "analytical-results" if name == analytical else "comparative-metrics"
        basis = "conditional_independence" if name == analytical else (
            "archived_confidence_filtered" if name in CONFIGS[:2] else
            "observed_consensus" if name in (CONFIGS[2], CONFIGS[5]) else "frozen_jev_policy")
        tables[key].append({"dataset": dataset, "configuration": name, "scenarios": len(matrices),
                            "basis": basis, "requests_per_article": 1 if name in (a, b) else 2,
                            **bounds(matrix_values(m) for m in matrices)})
    return record


def historical_comparator(path, datasets):
    for row in read_rows(path):
        normalized = "ESM_2" if row["dataset"] == "ESM2" else row["dataset"]
        if normalized not in datasets:
            continue
        context = {"dataset": normalized, "configuration": "BERNOULLI-GPT",
                   "basis": "historical_workbook_summary", "archived_rule": row["rule_label"],
                   "archived_WS": row["archived_WS"], "archived_BAcc": row["archived_BAcc"],
                   "archived_MCC": row["archived_MCC"], "reference_basis": "workbook_summary_coding"}
        if row["reconstruction"] == "unique":
            classified = evaluation.Confusion(*(int(row[field]) for field in ("TP", "TN", "FP", "FN")))
            uk = int(row["unclassified_references"])
            possibilities = (evaluation.Confusion(classified.tp, classified.tn, classified.fp, classified.fn, uk_pos, uk - uk_pos)
                             for uk_pos in range(uk + 1))
            yield context | {"reconstruction": "unique_definite_counts", "scenarios": uk + 1} | bounds(map(matrix_values, possibilities))
        else:
            yield context | {"reconstruction": "unavailable"}


def serialize(value):
    return float(value) if isinstance(value, Fraction) else value


def table_bytes(rows):
    columns = tuple(dict.fromkeys(key for row in rows for key in row))
    return csv_bytes(columns, ([serialize(row.get(key)) for key in columns] for row in rows))


def export(args):
    if args.output.exists():
        raise FileExistsError(args.output)
    cohorts = json.loads(args.cohorts.read_text(encoding="utf-8")) if args.cohorts else benchmark.COHORTS | benchmark.TRANSFER_COHORTS
    archive = historical_records(args.historical)
    csv_fingerprint = digest(args.historical.read_bytes())
    tables, persisted, per_review, curve_groups = defaultdict(list), {}, {}, {}
    response_ids = set()
    for dataset, cohort in cohorts.items():
        path = args.trustse if dataset == "TRUSTSE" else args.root / dataset
        jev, evidence = benchmark.load_results(path, dataset, response_ids, tuple(cohort))
        archived, _, historical_hash = benchmark.history(path, dataset, cohort)
        archived_prompts = archive[ALIASES.get(dataset.lower(), dataset)]
        singles = archived_arms(archived_prompts, archived)
        if dataset != "TRUSTSE" and json.loads((path / "historical-outcomes-audit.json").read_bytes())["source_sha256"] != csv_fingerprint:
            raise ValueError(f"{dataset} historical outcomes differ from the reviewed CSV.")
        gpt = gpt_pairs(archived_prompts)
        jev_rows, jev_singles, gates, curves = jev_evidence(jev)
        historical_positives = {row["N_positive"] for row in archived
                                if row["basis"] == "historical_archive" and row["N_positive"] is not None}
        if len(historical_positives) > 1:
            raise ValueError(f"{dataset} single-arm archive population labels disagree.")
        shared = {"dataset": dataset, "requests_per_article": 2}
        tables["execution-burden"].append(shared | {"configuration": CONFIGS[2], "N": len(gpt),
                                                   "initial_requests_implied": 2 * len(gpt)})
        execution_counts = {key: sum(jev[name][3][key] for name in ("Jev-Binary", "Jev-FourWay"))
                            if all(jev[name][3][key] is not None for name in ("Jev-Binary", "Jev-FourWay")) else None
                            for key in ("attempts", "retries", "input_tokens", "output_tokens", "cost_usd", "session_wall_seconds")}
        tables["execution-burden"].append(shared | {"configuration": CONFIGS[5], "N": len(jev_rows),
                                                    "initial_requests_implied": 2 * len(jev_rows), **execution_counts})
        history = family_tables(dataset, (*CONFIGS[:3], ANALYTICAL[0]), gpt, singles,
                                next(iter(historical_positives), None), tables)
        current = family_tables(dataset, (*CONFIGS[3:], ANALYTICAL[1]), jev_rows, jev_singles, cohort[1], tables)
        tables["article-level-consensus"].extend(article_rows(
            dataset, CONFIGS[2], gpt, {"historical_outcomes_sha256": csv_fingerprint}, archives=archived_prompts))
        fingerprints = {f"{side}_reference_snapshot_sha256": evidence["experiments"][key]["reference_snapshot_sha256"]
                        for side, key in zip(("left", "right"), ("Jev-Binary", "Jev-FourWay"))}
        tables["article-level-consensus"].extend(article_rows(dataset, CONFIGS[5], jev_rows, fingerprints, gates=gates))
        tables["retrospective-operating-points"].extend(operating_rows(dataset, curves))
        tables["matched-retrospective-comparisons"].extend(matched_rows(dataset, curves, history | current))
        tables["retrospective-single-vs-consensus-envelope"].extend(envelope_comparison(dataset, curves))
        curve_groups[dataset] = curves
        per_review[dataset] = history | current
        persisted[dataset] = evidence | {"historical_source_sha256": historical_hash}
        print(f"{dataset} evaluated {len(gpt)} GPT and {len(jev_rows)} Jev article pairs.", flush=True)
    if len({value["policy_sha256"] for value in persisted.values()}) != 1:
        raise ValueError("The reviews do not share the same frozen policy manifest.")
    tables["micro-aggregates"], tables["macro-median-iqr"] = aggregates(per_review)
    tables["pareto-frontiers"] = [row for row in tables["retrospective-operating-points"] if row["pareto"]]
    tables["matched-historical-sensitivity-summary"] = list(matched_sensitivity(tables["matched-retrospective-comparisons"]))
    if args.historical_replay:
        tables["historical-confidence-weighted-comparator"].extend(historical_comparator(args.historical_replay, cohorts))
    files = {f"{name}.csv": table_bytes(rows) for name, rows in tables.items() if rows}
    from scripts.consensus_report import plots, report
    files |= plots(curve_groups, per_review)
    test_results = None
    if args.test_results:
        files["automated-tests.xml"] = args.test_results.read_bytes()
        root = ElementTree.fromstring(files["automated-tests.xml"])
        suites = [root] if root.tag == "testsuite" else list(root.findall("testsuite"))
        test_results = {key: sum(int(suite.get(key, 0)) for suite in suites)
                        for key in ("tests", "failures", "errors", "skipped")}
    files["completion-report.md"] = report(tables, cohorts, len(response_ids), test_results).encode("utf-8")
    methodology = Path(__file__).resolve().parents[1] / "docs" / "experiments" / "11-bernoulli.md"
    files["methodology-and-provenance.md"] = methodology.read_bytes()
    files["analysis-provenance.json"] = json_bytes({
        "datasets": persisted, "unique_accepted_jev_responses": len(response_ids),
        "historical_outcomes_sha256": csv_fingerprint,
        "historical_replay_summary_sha256": digest(args.historical_replay.read_bytes()) if args.historical_replay else None,
    })
    files["artifact-sha256.json"] = json_bytes({name: digest(data) for name, data in files.items()})
    with new_artifacts({args.output / name: data for name, data in files.items()}, directory=args.output):
        pass
    print(f"Verified {len(response_ids)} accepted Jev responses; saved {len(files)} artifacts to {args.output}.")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=benchmark.benchmark.ROOT)
    parser.add_argument("--trustse", type=Path, default=benchmark.trustse.OUTPUT)
    parser.add_argument("--historical", type=Path, default=Path("data/final_gpt4_data_parsed_2-30740.csv"))
    parser.add_argument("--historical-replay", type=Path, default=ROOT / "provenance" / "archived-metric-recovery.csv")
    parser.add_argument("--cohorts", type=Path, help="Optional JSON map from review names to [N, INCLUDE, EXCLUDE].")
    parser.add_argument("--output", type=Path, default=ROOT / "comparison")
    parser.add_argument("--test-results", type=Path)
    export(parser.parse_args())


if __name__ == "__main__":
    main()
