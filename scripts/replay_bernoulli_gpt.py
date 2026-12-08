"""Replay the archived GPT confidence rule and identify the populations behind its summary."""

import argparse
from collections import Counter, defaultdict
from fractions import Fraction
from math import isclose
from pathlib import Path

from jev_screening.evaluation import Confusion, metrics
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts.historical_outcomes import GOLD_BY_OUTCOME, historical_records


WORKBOOK_RULES = ("score_050", "score_036", "gate7_050", "gate7_036")
SUMMARY_FIELDS = ("WS", "BAcc", "accuracy", "recall", "specificity", "NPV", "precision", "MCC")


def workbook_scores(confidences, decisions):
    first, selection, cot = (c * d for c, d in zip(confidences, decisions))
    weight = sum(confidences)
    return Fraction(first + selection + cot, weight), Fraction(selection + cot, weight)


def archived_decision(selection, cot, selection_confidence, cot_confidence, score, threshold):
    if selection == cot == 0:
        return int(min(selection_confidence, cot_confidence) < 7)
    return int(selection == cot or score >= threshold)


def recorded_matrix(population, recorded):
    """Recover definite counts only when the stored ratios identify a unique matrix."""
    ws, _, accuracy, recall, specificity, npv, precision, mcc = recorded
    classified = round(population * ws)
    if not isclose(classified, population * ws, rel_tol=0, abs_tol=1e-9):
        return None
    recall = Fraction(recall).limit_denominator(population)
    specificity = Fraction(specificity).limit_denominator(population)
    candidates = []
    for positives in range(1, classified):
        negatives = classified - positives
        tp, tn = positives * recall, negatives * specificity
        if tp.denominator != 1 or tn.denominator != 1:
            continue
        matrix = Confusion(int(tp), int(tn), int(negatives - tn), int(positives - tp))
        values = metrics(matrix)
        pairs = ((values["MCC"], mcc), (values["precision"], precision), (values["NPV"], npv),
                 ((tp + tn) / classified, accuracy))
        if all(a is not None and isclose(a, b, rel_tol=0, abs_tol=1e-10) for a, b in pairs):
            candidates.append(matrix)
    return candidates[0] if len(candidates) == 1 else None


def replay_rows(sheet, archive):
    memberships = defaultdict(set)
    for dataset, prompts in archive.items():
        for identifier in prompts["COT"].keys() & prompts["SELECTION"].keys():
            memberships[identifier].add(dataset)
    totals = defaultdict(Counter)
    counts = defaultdict(Counter)
    for row in sheet.iter_rows(min_row=2, values_only=True):
        _, identifier, c1, correct1, d1, cs, ds, cc, dc, gold, all_score, score, half, tuned, gate = row
        if len(memberships[identifier]) != 1:
            raise ValueError("A workbook identifier lacks a unique historical dataset.")
        dataset, = memberships[identifier]
        replay_all, replay_two = workbook_scores((c1, cs, cc), (d1, ds, dc))
        decisions = (int(replay_two >= Fraction("0.50")), int(replay_two >= Fraction("0.36")),
                     archived_decision(ds, dc, cs, cc, replay_two, Fraction("0.50")),
                     archived_decision(ds, dc, cs, cc, replay_two, Fraction("0.36")))
        replay_gold = d1 if correct1 else 1 - d1
        if ((replay_gold, *decisions[:3]) != (gold, half, tuned, gate)
                or not isclose(float(replay_all), all_score, abs_tol=1e-14)
                or not isclose(float(replay_two), score, abs_tol=1e-14)):
            raise ValueError(f"Formula replay disagrees with the workbook cache for {dataset}.")
        tally = totals[dataset]
        tally["replayed"] += 1
        tally["workbook_positive"] += gold
        tally["prompt_disagreements"] += ds != dc
        for prompt in ("COT", "SELECTION"):
            known = GOLD_BY_OUTCOME.get(archive[dataset][prompt][identifier])
            tally[f"{prompt}_known_references"] += known is not None
            tally[f"{prompt}_reference_conflicts"] += known is not None and (known == "INCLUDE") != gold
        for name, decision in zip(WORKBOOK_RULES, decisions):
            counts[dataset, name][gold, decision] += 1
    output = []
    for (dataset, name), count in sorted(counts.items()):
        matrix = Confusion(count[1, 1], count[0, 0], count[0, 1], count[1, 0])
        output.append({"dataset": dataset, "rule": name, **matrix.counts(), **metrics(matrix)})
    return output, [{"dataset": dataset, **tally} for dataset, tally in sorted(totals.items())]


def replay_summary(sheet, archive):
    rows = []
    for row in sheet.iter_rows(min_row=4, max_row=12, values_only=True):
        dataset = row[1]
        prompts = archive[dataset]
        population = len(prompts["COT"])
        if not population or prompts["COT"].keys() != prompts["SELECTION"].keys():
            raise ValueError(f"The historical outcome export has no common {dataset} population.")
        for offset, name in zip((2, 10, 18, 26), WORKBOOK_RULES):
            source = row[offset:offset + len(SUMMARY_FIELDS)]
            matrix = recorded_matrix(population, source)
            counts = matrix.counts() if matrix else {}
            recomputed = metrics(matrix) if matrix else {}
            rows.append({
                "dataset": dataset, "rule_label": name, "archived_N": population,
                **{f"archived_{field}": value for field, value in zip(SUMMARY_FIELDS, source)},
                "reconstruction": "unique" if matrix else "unavailable",
                **{field: counts.get(field) for field in ("N_classified", "TP", "TN", "FP", "FN")},
                "unclassified_references": population - matrix.classified if matrix else None,
                "recomputed_BAcc": recomputed.get("balanced_accuracy"),
                "recomputed_MCC": recomputed.get("MCC"),
                "definite_exclusion_fraction_of_archive": (matrix.tn + matrix.fn) / population if matrix else None,
            })
    return rows


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--workbook", type=Path, required=True)
    parser.add_argument("--historical", type=Path, default=Path("data/final_gpt4_data_parsed_2-30740.csv"))
    parser.add_argument("--output", type=Path, default=Path("results/evaluation/11-bernoulli/provenance"))
    args = parser.parse_args()
    try:
        from openpyxl import load_workbook
    except ImportError:
        parser.error("Install openpyxl to read the archived workbook.")
    archive = historical_records(args.historical)
    workbook = load_workbook(args.workbook, read_only=True, data_only=True, keep_links=False)
    try:
        replay, audit = replay_rows(workbook["data"], archive)
        summary = replay_summary(workbook["metrics"], archive)
    finally:
        workbook.close()
    tables = {"workbook-cache-replay": replay, "workbook-reference-audit": audit, "archived-metric-recovery": summary}
    files = {args.output / f"{name}.csv": csv_bytes(tuple(rows[0]), (row.values() for row in rows))
             for name, rows in tables.items()}
    files[args.output / "provenance.json"] = json_bytes({
        "sources": {path.name: digest(path.read_bytes()) for path in (args.workbook, args.historical)},
        "workbook_cache_rows_verified": sum(row["replayed"] for row in audit),
        "summary_matrix_rows_recovered": sum(row["reconstruction"] == "unique" for row in summary),
        "summary_reference_split": "Unavailable for unclassified records. The classified workbook labels are separate.",
    })
    with new_artifacts(files, directory=args.output):
        pass
    print(f"Historical workbook replay saved to {args.output}")


if __name__ == "__main__":
    main()
