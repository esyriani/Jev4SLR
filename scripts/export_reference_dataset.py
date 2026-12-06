"""Export a dataset's article text and human screening labels from a PromptSR SQLite copy."""

import argparse
import csv
import sqlite3
import sys
from pathlib import Path

from jev_screening.datasets import ARTICLES_COLUMNS, REFERENCES_COLUMNS
from jev_screening.research import read_reference_rows, reference_label
from jev_screening.storage import csv_bytes, new_artifacts


def export_dataset(database: Path, dataset: str, output: Path) -> int:
    rows = read_reference_rows(database, dataset, "screening", with_text=True)
    if not rows:
        raise ValueError(f"Dataset {dataset!r} contains no articles.")
    articles = []
    references = []
    for article_id, row in rows.items():
        title, abstract = row["Title"], row["Abstract"]
        if not isinstance(title, str) or not title.strip():
            raise ValueError(f"Article {article_id!r} does not have a title.")
        if abstract is not None and not isinstance(abstract, str):
            raise ValueError(f"Article {article_id!r} has an invalid abstract.")
        articles.append((article_id, title, abstract or ""))
        references.append((article_id, reference_label(article_id, row["label"], "screening")))

    with new_artifacts({output / "articles.csv": csv_bytes(ARTICLES_COLUMNS, articles),
                        output / "references.csv": csv_bytes(REFERENCES_COLUMNS, references)}, directory=output):
        pass
    return len(articles)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", required=True, type=Path, help="existing PromptSR SQLite database")
    parser.add_argument("--dataset", required=True, help="dataset name from the database")
    parser.add_argument("--output", required=True, type=Path, help="new output directory")
    args = parser.parse_args(argv)
    if not args.dataset.strip():
        parser.error("--dataset must be a nonempty name")
    try:
        count = export_dataset(args.database, args.dataset, args.output)
    except FileExistsError:
        print(f"Error: output already exists at {args.output}. Choose a new directory.", file=sys.stderr)
        return 1
    except (OSError, ValueError, sqlite3.Error, csv.Error) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(f"Exported {count} {args.dataset} articles and their ScreenedDecision labels to {args.output}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
