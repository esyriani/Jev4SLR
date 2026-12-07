"""Select a balanced diagnostic sample from confusion outcomes or human decisions."""

import argparse
import csv
import hashlib
import json
import os
import platform
import random
import sqlite3
import sys
from pathlib import Path

from jev_screening import experiment_db, reference_snapshots as snapshots
from jev_screening.datasets import REFERENCES_COLUMNS, read_csv_snapshot
from jev_screening.research import DECISION_COLUMNS, REFERENCE_LABELS, connect, find_dataset, reference_label
from jev_screening.storage import csv_bytes, new_artifacts

CATEGORIES = ("TP", "TN", "FP", "FN", "UK")
CSV_FIELDS = ("Prompt", "Dataset", "Article", "Decision")
ALGORITHM_ID = "balanced-stratified-random-v1"


def read_population(source: Path, prompt: str, dataset: str) -> tuple[dict[str, list[str]], str]:
    """Filter source records and group unique article IDs, retaining the source digest."""
    decisions = {}
    with read_csv_snapshot(source) as (reader, digest):
        header = reader.fieldnames or []
        missing = [field for field in CSV_FIELDS if field not in header]
        if missing:
            raise ValueError(f"Missing required CSV columns: {', '.join(missing)}.")
        if len(header) != len(set(header)):
            raise ValueError("Input CSV contains duplicate column names.")

        for row in reader:
            if row["Prompt"] != prompt or row["Dataset"] != dataset:
                continue
            article = row["Article"]
            if not article or not article.strip():
                raise ValueError(f"Missing Article identifier on CSV line {reader.line_num}.")
            decision = row["Decision"]
            if decision not in CATEGORIES:
                raise ValueError(f"Invalid Decision {decision!r} on CSV line {reader.line_num}. "
                                 f"Expected one of {', '.join(CATEGORIES)}.")

            previous = decisions.setdefault(article, decision)
            if previous != decision:
                raise ValueError(f"Conflicting decisions for Article {article!r} on CSV line "
                                 f"{reader.line_num}: {previous} and {decision}.")

    if not decisions:
        raise ValueError(f"No articles match Prompt {prompt!r} and Dataset {dataset!r}. "
                         "Maximum available sample size is 0.")

    groups = {category: [] for category in CATEGORIES}
    for article, decision in decisions.items():
        groups[decision].append(article)
    return groups, digest


def read_reference_population(source: Path, dataset: str, basis: str, *,
                              require_complete_text: bool = False) -> tuple[dict[str, list[str]], dict]:
    with connect(source) as db:
        db.execute("BEGIN")
        dataset_id = find_dataset(db, dataset)["DatasetID"]
        rows = snapshots.dataset_articles(db, dataset_id)
    dataset_sha256 = snapshots.dataset_fingerprint(dataset_id, rows, snapshots.eligibility(basis, require_complete_text))
    groups = {category: [] for category in REFERENCE_LABELS.values()}
    eligible = []
    missing = 0
    incomplete_text = 0
    for article_id, row in rows.items():
        decision = getattr(row, basis)
        if decision is None or (isinstance(decision, str) and not decision.strip()):
            missing += 1
            continue
        label = reference_label(article_id, decision, basis)
        if require_complete_text and any(not (text or "").strip() for text in (row.title, row.abstract)):
            incomplete_text += 1
            continue
        groups[label].append(article_id)
        eligible.append([article_id, decision, *([row.title, row.abstract] if require_complete_text else [])])

    # Hash the SQLite snapshot in chunks so the database size does not drive memory use.
    digest = hashlib.sha256()
    with source.open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(chunk)
    metadata = {
        "source_sha256": digest.hexdigest(), "stratify_by": basis, "decision_column": DECISION_COLUMNS[basis],
        "unlabeled_articles": missing, "dataset_sha256": dataset_sha256,
        "source_population_sha256": hashlib.sha256(json.dumps(eligible, separators=(",", ":")).encode("ascii")).hexdigest(),
    }
    if require_complete_text:
        metadata.update(require_complete_text=True, incomplete_text_articles=incomplete_text)
    return groups, metadata


def exclude_sample(source: Path, sample_id: str, dataset: str, provenance: dict,
                   groups: dict[str, list[str]]) -> dict:
    with experiment_db.open_database(source, writable=False) as db:
        db.execute("BEGIN")
        previous = experiment_db.sample_record(db, sample_id)
        metadata = json.loads(previous["metadata_json"])
        members = experiment_db.sample_references(db, sample_id)
    if (previous["dataset"].casefold() != dataset.casefold()
            or metadata["stratify_by"] != provenance["stratify_by"]
            or bool(metadata.get("require_complete_text")) != bool(provenance.get("require_complete_text"))):
        raise ValueError("Excluded sample must use the same dataset, reference column, and complete-text filter.")
    if "dataset_sha256" in metadata and metadata["dataset_sha256"] != provenance["dataset_sha256"]:
        raise ValueError("Excluded sample was drawn from a different logical dataset snapshot.")
    ids = {row["article_id"] for row in members}
    if len(ids) != metadata["actual_size"] or not ids <= {key for group in groups.values() for key in group}:
        raise ValueError("Excluded sample does not have the expected eligible membership.")
    provenance.update(excluded_sample_id=sample_id, excluded_article_ids=sorted(ids),
                      eligible_counts_before_exclusion={category: len(group) for category, group in groups.items()})
    return {category: [key for key in group if key not in ids] for category, group in groups.items()}


def allocate_sample(available: dict[str, int], size: int, rng: random.Random) -> dict[str, int]:
    """Assign each slot to a least-filled category with spare capacity."""
    if size <= 0:
        raise ValueError("Sample size must be a positive integer.")
    maximum = sum(available.values())
    if size > maximum:
        raise ValueError(f"Requested sample size {size} exceeds the maximum available sample size "
                         f"of {maximum} unique articles.")

    selected = dict.fromkeys(available, 0)
    for _ in range(size):
        remaining = [category for category in available if selected[category] < available[category]]
        smallest = min(selected[category] for category in remaining)
        tied = [category for category in remaining if selected[category] == smallest]
        selected[rng.choice(tied)] += 1
    return selected


def select_articles(groups: dict[str, list[str]], allocation: dict[str, int],
                    rng: random.Random) -> list[tuple[str, str]]:
    sample = []
    for category, candidates in groups.items():
        articles = rng.sample(sorted(candidates), allocation[category])
        sample.extend((article, category) for article in articles)
    rng.shuffle(sample)
    return sample


def print_summary(metadata: dict, output: Path, metadata_path: Path) -> None:
    if "prompt" in metadata:
        print(f"Prompt: {metadata['prompt']}")
    else:
        print(f"Ground truth: {metadata['decision_column']}")
    print(f"Dataset: {metadata['dataset']}")
    print(f"Requested sample size: {metadata['requested_size']}")
    print(f"Random seed: {metadata['seed']}")
    available = metadata["available_counts"]
    selected = metadata["selected_counts"]
    print(f"\n{'Category':<10}{'Available':>12}{'Selected':>12}")
    for category in available:
        print(f"{category:<10}{available[category]:>12}{selected[category]:>12}")
    print("-" * 34)
    print(f"{'Total':<10}{sum(available.values()):>12}{metadata['actual_size']:>12}")

    largest = max(selected.values())
    for category, count in available.items():
        if count == 0:
            print(f"Warning: {category} has no available articles.")
        elif selected[category] == count and count < largest - 1:
            print(f"Warning: {category} was exhausted after {count} articles. "
                  "Remaining slots went to other categories.")
    if metadata.get("unlabeled_articles", 0):
        print(f"Skipped {metadata['unlabeled_articles']} articles with a missing {metadata['decision_column']}.")
    if metadata.get("incomplete_text_articles", 0):
        print(f"Skipped {metadata['incomplete_text_articles']} articles without a title or abstract.")
    if "sample_id" in metadata:
        print(f"Persisted sample ID: {metadata['sample_id']}")
    print(f"\nSample saved to {output}")
    print(f"Metadata saved to {metadata_path}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", required=True, type=Path, help="confusion CSV or PromptSR SQLite database")
    parser.add_argument("--stratify-by", choices=("confusion", *DECISION_COLUMNS), default="confusion",
                        help="sample by confusion outcome or human decision (default: %(default)s)")
    parser.add_argument("--prompt", help="prompt identifier for confusion sampling")
    parser.add_argument("--dataset", required=True, help="dataset identifier to match")
    parser.add_argument("--size", required=True, type=int, help="number of unique articles")
    parser.add_argument("--seed", type=int, default=42, help="random seed (default: %(default)s)")
    parser.add_argument("--output", required=True, type=Path, help="new sample CSV path")
    parser.add_argument("--sample-id", help="persist a ground-truth sample under this ID in SQLite")
    parser.add_argument("--exclude-sample", help="exclude the article IDs of an existing matching SQLite sample")
    parser.add_argument("--require-complete-text", action="store_true",
                        help="limit ground-truth sampling to articles with both a title and an abstract")
    parser.add_argument("--dataset-version", help="documented upstream version for a ground-truth sample")
    parser.add_argument("--documented-screening-stage", help="screening-stage provenance for the stored reference labels")
    args = parser.parse_args(argv)

    if args.size <= 0:
        parser.error("--size must be a positive integer")
    confusion = args.stratify_by == "confusion"
    if confusion and not (args.prompt or "").strip():
        parser.error("--prompt must be a nonempty identifier for confusion sampling")
    if not confusion and args.prompt is not None:
        parser.error("--prompt is only supported for confusion sampling")
    if confusion and (args.sample_id is not None or args.require_complete_text or args.exclude_sample is not None
                      or args.dataset_version is not None or args.documented_screening_stage is not None):
        parser.error("--sample-id, --exclude-sample and --require-complete-text require screening or final sampling")
    if args.sample_id is not None and not args.sample_id.strip():
        parser.error("--sample-id must contain text")
    if not args.dataset.strip():
        parser.error("--dataset must be a nonempty identifier")

    try:
        if confusion:
            groups, digest = read_population(args.input, args.prompt, args.dataset)
            provenance = {"source_sha256": digest, "prompt": args.prompt}
        else:
            groups, provenance = read_reference_population(args.input, args.dataset, args.stratify_by,
                                                           require_complete_text=args.require_complete_text)
            if args.exclude_sample is not None:
                groups = exclude_sample(args.input, args.exclude_sample, args.dataset, provenance, groups)
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        print(f"Error reading input {args.input}: {exc}", file=sys.stderr)
        return 1

    try:
        available = {category: len(articles) for category, articles in groups.items()}
        rng = random.Random(args.seed)
        allocation = allocate_sample(available, args.size, rng)
        sample = select_articles(groups, allocation, rng)
        metadata = {
            "source_filename": args.input.name,
            **provenance,
            "dataset": args.dataset,
            "requested_size": args.size,
            "actual_size": len(sample),
            "seed": args.seed,
            "available_counts": available,
            "selected_counts": allocation,
            "algorithm": ALGORITHM_ID,
            "python_version": platform.python_version(),
        }
        if confusion:
            columns = CSV_FIELDS
            rows = ((args.prompt, args.dataset, article, category) for article, category in sample)
        else:
            columns = REFERENCES_COLUMNS
            rows = sample
            metadata["sample_membership_sha256"] = snapshots.fingerprint([key for key, _ in sample])
            if args.dataset_version:
                metadata["dataset_version"] = args.dataset_version
            if args.documented_screening_stage:
                metadata["documented_screening_stage"] = args.documented_screening_stage
        metadata_path = args.output.with_suffix(".json")
        if args.output == metadata_path:
            raise ValueError("The sample CSV and companion JSON must have different paths.")
        if args.sample_id is not None:
            metadata["sample_id"] = args.sample_id
        contents = csv_bytes(columns, rows)
        if args.exclude_sample is not None:
            metadata.update(membership=[dict(article_id=key, reference_decision=label) for key, label in sample],
                            sample_sha256=hashlib.sha256(contents).hexdigest())
        json_bytes = (json.dumps(metadata, indent=2, ensure_ascii=False) + "\n").replace("\n", os.linesep).encode("utf-8")
        with new_artifacts({args.output: contents, metadata_path: json_bytes}):
            if args.sample_id is not None:
                with experiment_db.open_database(args.input) as db, experiment_db.transaction(db):
                    experiment_db.register_sample(db, args.sample_id, sample, metadata)
    except FileExistsError as exc:
        print(f"Error: output already exists at {exc.filename}. Choose a new sample path.", file=sys.stderr)
        return 1
    except (OSError, ValueError, csv.Error, sqlite3.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

    print_summary(metadata, args.output, metadata_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
