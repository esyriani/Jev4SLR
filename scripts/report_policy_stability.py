"""Export the four policy agreement measures from an archived repetition table."""

import argparse
import csv
from collections import defaultdict
from pathlib import Path
from statistics import mean

from jev_screening.stability import policy_agreement
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest

COHORT = ("parent_experiment", "backend", "model_returned", "references_sha256")
DECISIONS = ("screening_decision", "frozen_screening_decision")


def report(source: Path, output: Path, decision_field: str) -> None:
    with source.open(newline="", encoding="utf-8-sig") as file:
        reader = csv.DictReader(file)
        required = {*COHORT, decision_field, "experiment_id", "article_id", "native_choice", "evaluation_status",
                    "request_sha256"}
        if not required.issubset(reader.fieldnames or ()):
            raise ValueError("The archived file is missing required repetition evidence.")
        data = [row for row in reader if row["evaluation_status"] == "evaluated"]
    if not data:
        raise ValueError("The archived file has no evaluated repetitions.")
    grouped = defaultdict(dict)
    cohorts = defaultdict(set)
    for row in data:
        cohort = tuple(row[key] for key in COHORT)
        key = (*cohort, row["article_id"])
        peers = grouped[key]
        if row["experiment_id"] in peers or any(old["request_sha256"] != row["request_sha256"] for old in peers.values()):
            raise ValueError(f"Duplicate or incompatible repetition evidence for article {row['article_id']!r}.")
        peers[row["experiment_id"]] = row
        cohorts[cohort].add(row["experiment_id"])
    source_sha = digest(source.read_bytes())
    articles = []
    for (*cohort, article_id), peers in sorted(grouped.items()):
        measures = policy_agreement(row | {"screening_decision": row[decision_field]} for row in peers.values())
        expected = len(cohorts[tuple(cohort)])
        articles.append(dict(zip(COHORT, cohort), article_id=article_id, observed=len(peers), expected=expected,
                             decision_field=decision_field, source_sha256=source_sha, **measures))
    metrics = tuple(policy_agreement([]))
    summaries = []
    for cohort in sorted(cohorts):
        complete = [row for row in articles if tuple(row[key] for key in COHORT) == cohort
                    and row["observed"] == row["expected"]]
        summaries.append(dict(zip(COHORT, cohort), complete_articles=len(complete), decision_field=decision_field,
                              source_sha256=source_sha, **{
                                  key: mean(values) if (values := [row[key] for row in complete if row[key] is not None]) else None
                                  for key in metrics}))
    files = {}
    for filename, rows in (("articles.csv", articles), ("summary.csv", summaries)):
        fields = tuple(rows[0])
        files[output / filename] = csv_bytes(fields, ([row[key] for key in fields] for row in rows))
    with new_artifacts(files, directory=output):
        pass


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--decision-field", choices=DECISIONS, default=DECISIONS[0])
    args = parser.parse_args()
    report(args.input, args.output, args.decision_field)


if __name__ == "__main__":
    main()
