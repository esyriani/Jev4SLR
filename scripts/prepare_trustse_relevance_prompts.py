"""Export the two controlled TRUSTSE relevance treatments from their saved parents."""

import argparse
import hashlib
import json
from pathlib import Path

from jev_screening import experiment_db as store, experiments
from jev_screening.datasets import protocol_diff
from jev_screening.storage import new_artifacts

SOURCE_PASSAGE = (
    "Software trustworthiness reflects the probability that a software product will experience a security failure "
    "at a given time. Security refers to preventing deliberate or accidental attacks. "
    "“Software security failure” describes a flaw discovered by its software provider or the security community. "
    "The study should focus exclusively on this topic."
)
REPLACEMENT = (
    "Software trust in the worldwide software ecosystem encompasses technical, organizational, and human factors "
    "that influence whether software products, systems, organizations, and actors are considered trustworthy. "
    "Security is one aspect of software trustworthiness, but it is not the only aspect.",
    "An article does not need to explicitly investigate software trust or trustworthiness to be relevant. "
    "Consider whether its findings, investigated factors, methods, or contributions could directly or indirectly "
    "help answer at least one of the research questions.",
)
VARIANTS = (
    ("Jev-Binary", "COT-REL", "trustse_COT_jev_rel.txt"),
    ("E03-MAYBE", "COT-4WAY-REL", "trustse_COT_jev_four_way_rel.txt"),
)


def broaden_relevance(parent: str) -> str:
    if parent.count(SOURCE_PASSAGE) != 1:
        raise ValueError("Expected exactly one copy of the reviewed TRUSTSE passage in the registered parent.")
    separator = "\r\n\r\n" if "\r\n" in parent else "\n\n"
    return parent.replace(SOURCE_PASSAGE, separator.join(REPLACEMENT), 1)


def prepare(database: Path, output: Path) -> list[dict]:
    files, lineage = {}, []
    with store.open_database(database, writable=False) as db:
        db.execute("BEGIN")
        for experiment_id, prompt_id, filename in VARIANTS:
            config = experiments.load_config(db, experiment_id)
            sample = store.sample_record(db, config.sample)
            parent = store.read_prompt(db, sample["dataset_id"], config.prompt)
            try:
                revised = broaden_relevance(parent["instructions"])
            except ValueError as exc:
                raise ValueError(f"{experiment_id} / {config.prompt}: {exc}") from exc
            content = revised.encode("utf-8")
            diff = protocol_diff(parent["instructions"], revised, parent["adapted_file"], filename)
            diff_name = Path(filename).with_suffix(".diff").name
            files[output / filename] = content
            files[output / diff_name] = diff.encode("utf-8")
            lineage.append({"experiment_parent": experiment_id, "prompt_parent": config.prompt,
                            "parent_filename": parent["adapted_file"], "parent_sha256": parent["adapted_sha256"],
                            "prompt": prompt_id, "filename": filename, "diff": diff_name,
                            "sha256": hashlib.sha256(content).hexdigest()})
    files[output / "trustse_relevance_lineage.json"] = (json.dumps(lineage, indent=2) + "\n").encode("utf-8")
    with new_artifacts(files):
        pass
    return lineage


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE)
    parser.add_argument("--output", type=Path, default=Path("data"))
    args = parser.parse_args(argv)
    try:
        for record in prepare(args.database, args.output):
            print(f"{record['prompt']}  {record['sha256']}")
    except (OSError, ValueError) as exc:
        parser.exit(1, f"Error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
