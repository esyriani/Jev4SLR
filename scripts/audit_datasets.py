"""Inventory local datasets and compare their populations with public release artifacts."""

import argparse
import csv
import io
import json
from collections import Counter, defaultdict
from contextlib import ExitStack
from pathlib import Path
from zipfile import ZipFile

from jev_screening import experiment_db as store, reference_snapshots as snapshots
from jev_screening.research import REFERENCE_LABELS, connect
from jev_screening.storage import csv_bytes, new_artifacts

RELEASE = "https://doi.org/10.5281/zenodo.20434525"
RELEASE_LABELS = {"Include": "INCLUDE", "Exclude": "EXCLUDE", **REFERENCE_LABELS}


def normalized(value):
    return (value or "").strip().casefold()


def content_key(*fields):
    return tuple((value or "").replace("\r\n", "\n").replace("\r", "\n") for value in fields)


def duplicates(values):
    counts = Counter(value for value in values if value)
    return sum(n - 1 for n in counts.values() if n > 1)


def historical_ids(path):
    grouped = defaultdict(lambda: defaultdict(set))
    if path is not None:
        with path.open(newline="", encoding="utf-8-sig") as stream:
            for row in csv.DictReader(stream):
                grouped[row["Dataset"].casefold()][row["Prompt"]].add(row["Article"])
    return grouped


def inventory(db, historical, public: ZipFile | None, prompts: ZipFile | None, publications: dict) -> list[dict]:
    names = db.execute("SELECT DatasetID, Name FROM Dataset ORDER BY Name").fetchall()
    registered = defaultdict(list)
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='jev_prompts' AND type='table'").fetchone():
        for dataset_id, prompt_name, original_file in db.execute(
                "SELECT dataset_id, prompt_id, original_file FROM jev_prompts ORDER BY prompt_id"):
            registered[dataset_id].append(f"{prompt_name}: {original_file}")
    fields = {row[1] for row in db.execute("PRAGMA table_info(Articles)")}
    metadata_sql = ", ".join(field if field in fields else "NULL" for field in ("Key", "DOI"))
    public_files = set(public.namelist()) if public is not None else set()
    prompt_files = set(prompts.namelist()) if prompts is not None else set()
    details = []
    for dataset_id, name in names:
        records = snapshots.dataset_articles(db, dataset_id)
        dois = dict(db.execute(f"SELECT {metadata_sql} FROM Articles WHERE DatasetID=?", (dataset_id,)))
        rows = list(records.values())
        raw_screening = Counter(row.screening for row in rows)
        raw_final = Counter(row.final for row in rows)
        standardized = Counter(RELEASE_LABELS.get(row.screening) for row in rows)
        usable = [row for row in rows if normalized(row.title) and normalized(row.abstract)]
        eligible = Counter(REFERENCE_LABELS.get(row.screening) for row in usable)
        counts = {
            "total_articles": len(rows), "include": standardized["INCLUDE"], "exclude": standardized["EXCLUDE"],
            "include_prevalence": standardized["INCLUDE"] / len(rows) if rows else None,
            "strict_include": raw_screening["Included"], "strict_exclude": raw_screening["Excluded"],
            "missing_titles": sum(not normalized(row.title) for row in rows),
            "missing_abstracts": sum(not normalized(row.abstract) for row in rows),
            "screening_missing": sum(n for value, n in raw_screening.items() if not normalized(value)),
            "screening_unsupported": sum(n for value, n in raw_screening.items() if normalized(value) and value not in REFERENCE_LABELS),
            "final_missing": sum(n for value, n in raw_final.items() if not normalized(value)),
            "final_unsupported": sum(n for value, n in raw_final.items() if normalized(value) and value not in REFERENCE_LABELS),
            "exact_screening_final_agreement": sum(row.screening == row.final for row in rows),
            "both_decisions_present": sum(bool(normalized(row.screening) and normalized(row.final)) for row in rows),
            "duplicate_ids": duplicates(row.article_id for row in rows),
            "duplicate_titles": duplicates(normalized(row.title) for row in rows),
            "duplicate_dois": duplicates(normalized(value) for value in dois.values()),
            "complete_text": len(usable), "eligible_include": eligible["INCLUDE"], "eligible_exclude": eligible["EXCLUDE"],
            "complete_text_eligible": eligible["INCLUDE"] + eligible["EXCLUDE"],
        }
        released = f"srbench/{name.casefold()}.csv"
        source = {}
        if released in public_files:
            with io.TextIOWrapper(public.open(released), encoding="utf-8-sig", newline="") as file:
                raw = list(csv.DictReader(file, delimiter="\t"))
            keys = ("title", "abstract", "doi", "bibtex", "decision", "final_decision")
            published = Counter(content_key(*(row[key] for key in keys)) for row in raw)
            local = Counter(content_key(row.title, row.abstract, dois[row.article_id], row.bibtex, row.screening, row.final)
                            for row in rows)
            source = {"release_rows": len(raw), "release_content_matches": (published & local).total(),
                      "release_unique_keys": len({row["key"] for row in raw})}
        prompt = f"promptsr/examples/srbench/{name.casefold()}.json"
        archived = historical.get(name.casefold(), {})
        details.append({"dataset": name, "dataset_id": dataset_id, **counts, **source,
                        "publication": publications.get(name.casefold(), ""),
                        "public_release": RELEASE if released in public_files else None,
                        "registered_original_files": " | ".join(registered[dataset_id]),
                        "public_prompt_template_configuration": prompt if prompt in prompt_files else None,
                        "reference_stage": "unverified for the local import",
                        "screening_label_counts": json.dumps({str(k): n for k, n in raw_screening.items()}, sort_keys=True),
                        "final_label_counts": json.dumps({str(k): n for k, n in raw_final.items()}, sort_keys=True),
                        "historical_articles_by_prompt": json.dumps({key: len(ids) for key, ids in archived.items()}, sort_keys=True),
                        "historical_exact_id_overlap": json.dumps(
                            {key: len(ids & records.keys()) for key, ids in archived.items()}, sort_keys=True)})
    return details


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE)
    parser.add_argument("--historical", type=Path)
    parser.add_argument("--srbench-archive", type=Path)
    parser.add_argument("--promptsr-archive", type=Path)
    parser.add_argument("--publication-catalog", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    publications = json.loads(args.publication_catalog.read_bytes()) if args.publication_catalog else {}
    with ExitStack() as stack:
        db = stack.enter_context(connect(args.database))
        db.execute("BEGIN")
        public = stack.enter_context(ZipFile(args.srbench_archive)) if args.srbench_archive else None
        prompts = stack.enter_context(ZipFile(args.promptsr_archive)) if args.promptsr_archive else None
        rows = inventory(db, historical_ids(args.historical), public, prompts, publications)
    fields = tuple(dict.fromkeys(key for row in rows for key in row))
    with new_artifacts({args.output: csv_bytes(fields, ([row.get(key) for key in fields] for row in rows))}):
        pass
    print(f"Inventoried {len(rows)} datasets at {args.output}.")


if __name__ == "__main__":
    main()
