"""Prepare or report the four frozen Increment 6A experiments offline."""

import argparse
import json
import sqlite3
from dataclasses import asdict, replace
from pathlib import Path

from jev_screening import evaluation_reports as reports, exclusion_formulation as formulation, experiment_db as store, experiments, screening
from jev_screening.datasets import REFERENCES_COLUMNS, load_protocol, protocol_diff
from jev_screening.research import REFERENCE_LABELS
from jev_screening.reference_snapshots import fingerprint
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts.validate_trustse import D1, D2

SAMPLES = {"D1": (D1, ""), "D2": (D2, "-D2")}
CONFIGURATIONS = ("Jev-Binary", "E03-MAYBE", "E04", "E05", "E06", "Jev-FourWay")
TREATMENTS = {
    "E06": ("Jev-Binary", formulation.BINARY_PROMPT, "trustse_COT_jev_excl.txt"),
    "Jev-FourWay": ("E03-MAYBE", formulation.FOUR_WAY_PROMPT, "trustse_COT_jev_four_way_excl.txt"),
}
EXPECTED_BUILD = "typesafe/jev-1.14-20261014"
MANIFEST = "configuration-manifest.json"


def sample_provenance(db, data: Path) -> dict:
    result = {}
    for label, (sample_id, _) in SAMPLES.items():
        record = store.sample_record(db, sample_id)
        metadata = json.loads(record["metadata_json"])
        rows = store.sample_references(db, sample_id, include_text=True)
        if (record["dataset"].casefold() != "trustse" or len(rows) != 30
                or metadata["seed"] != (42 if label == "D1" else 43)
                or metadata["decision_column"] != "ScreenedDecision" or not metadata["require_complete_text"]
                or store.sample_composition(db, sample_id) != {"INCLUDE": 15, "EXCLUDE": 15}
                or any(not (row["Title"] or "").strip() or not (row["Abstract"] or "").strip() for row in rows)):
            raise ValueError(f"{label} does not match the saved TRUSTSE sample requirements.")
        encoded = csv_bytes(REFERENCES_COLUMNS, ((row["article_id"], REFERENCE_LABELS[row["ScreenedDecision"]]) for row in rows))
        sample_file = data / "samples" / (sample_id + ".csv")
        sha = digest(encoded)
        if encoded != sample_file.read_bytes() or (label == "D2" and sha != metadata["sample_sha256"]):
            raise ValueError(f"{label} membership or labels do not match the saved sample artifact.")
        result[label] = {"sample_id": sample_id, "sample_sha256": sha,
                         "members": [row["article_id"] for row in rows],
                         "references_sha256": fingerprint({row["article_id"]: row["ScreenedDecision"] for row in rows})}
    if set(result["D1"]["members"]) & set(result["D2"]["members"]):
        raise ValueError("The two TRUSTSE development samples must be disjoint.")
    return result


def verify_treated_request(before: bytes, after: bytes, parent, variant, old_prompt: str, new_prompt: str, article_id: str) -> None:
    old = reports._without_instructions(before, old_prompt, article_id, expected_criteria=screening.choice_criteria(parent.choice_options))
    new = reports._without_instructions(after, new_prompt, article_id, expected_criteria=formulation.native_criteria(
        variant.prompt, variant.primitive, variant.choice_options))
    if (set(new) != {"model", "state", "questions", "provider"} or set(new["state"]) != {"title", "abstract"}
            or set(new["questions"]) != {screening.QUESTION_ID} or set(new["questions"][screening.QUESTION_ID]) != {"type"}
            or new != old or json.dumps(new) != json.dumps(old)):
        raise ValueError(f"Unintended request difference for {article_id!r}.")


def plan(database: Path, output: Path) -> None:
    if output.exists():
        raise ValueError(f"Output already exists at {output}.")
    data = database.parent
    frozen, prompts, plans, diffs = {}, {}, {}, ["# Increment 6A prompt and native description diffs\n"]
    with store.open_database(database) as db:
        samples = sample_provenance(db, data)
        for sample_label, (_, suffix) in SAMPLES.items():
            for model in CONFIGURATIONS[:4]:
                name = model + suffix
                report = reports.evaluate(db, name, include_requests=True)
                reports.require_complete([report])
                if (report.summary["references_sha256"] != samples[sample_label]["references_sha256"]
                        or report.summary["sample_id"] != samples[sample_label]["sample_id"]
                        or report.summary["backend"] != "openrouter"
                        or {row["model_returned"] for row in report.articles} != {EXPECTED_BUILD}):
                    raise ValueError(f"{name} does not match the expected frozen sample and live build.")
                fields = ("experiment_input_sha256", "predictions_sha256", "references_sha256", "prompt_sha256")
                frozen[name] = {field: report.summary[field] for field in fields}
        for treatment, (parent_id, prompt_id, filename) in TREATMENTS.items():
            parent = experiments.load_config(db, parent_id)
            sample = store.sample_record(db, parent.sample)
            row = store.read_prompt(db, sample["dataset_id"], parent.prompt)
            if parent.prompt != formulation.PARENT_PROMPTS[prompt_id]:
                raise ValueError(f"Unexpected parent prompt for {treatment}.")
            source = data / row["adapted_file"]
            text, sha = load_protocol(source)
            if sha != row["adapted_sha256"] or text != row["instructions"]:
                raise ValueError(f"The source file for {parent_id} differs from the registered prompt.")
            revised = formulation.transform(text, prompt_id)
            adapted = data / filename
            encoded = revised.encode("utf-8")
            if adapted.exists():
                if adapted.read_bytes() != encoded:
                    raise ValueError(f"Existing prompt file differs from the reviewed treatment: {adapted}")
            else:
                with new_artifacts({adapted: encoded}):
                    pass
            final_hash = store.register_prompt(db, parent.dataset, prompt_id, source, adapted)
            old_criteria = screening.choice_criteria(parent.choice_options)
            criteria = formulation.native_criteria(prompt_id, parent.primitive, parent.choice_options)
            prompts[prompt_id] = {"parent_prompt": parent.prompt, "parent_sha256": sha, "sha256": final_hash,
                                  "filename": filename, "native_criteria": criteria, "parent_native_criteria": old_criteria,
                                  "modified_passages": ["task formulation", "step 4 final decision", "native definition text"],
                                  "motivation": "Require sufficient evidence before removing an article from human screening."}
            diff = protocol_diff(text, revised, source.name, filename)
            criteria_diff = protocol_diff(json.dumps(old_criteria, indent=2) + "\n", json.dumps(criteria, indent=2) + "\n",
                                          parent.prompt + " criteria", prompt_id + " criteria")
            diffs.append(f"\n## {prompt_id}\n\n```diff\n{diff}{criteria_diff}```\n")
            for sample_label, (_, suffix) in SAMPLES.items():
                before = experiments.load_config(db, parent_id + suffix)
                if replace(before, name=parent.name, sample=parent.sample) != parent:
                    raise ValueError(f"Inference configuration differs across samples for {parent_id}.")
                config = replace(before, name=treatment + suffix, prompt=prompt_id)
                proposed = experiments.prepare(db, config)
                accepted = experiments.selected_attempts(db, before.name)
                if (list(proposed.requests) != samples[sample_label]["members"] or proposed.requests.keys() != accepted.keys()
                        or experiments.selected_attempts(db, config.name)):
                    raise ValueError(f"{config.name} does not have the expected dry-run membership or state.")
                for key, request in proposed.requests.items():
                    verify_treated_request(accepted[key]["request_json"], request, before, config, text, revised, key)
                plans[config.name] = {"parent_experiment": before.name, "sample": sample_label,
                                      "config": dict(asdict(config), threshold=str(config.threshold)),
                                      "expected_returned_build": EXPECTED_BUILD, "prompt_sha256": final_hash,
                                      "experiment_input_sha256": proposed.fingerprint,
                                      "request_sha256": {key: digest(value) for key, value in proposed.requests.items()}}
                experiments.dry_run(db, proposed)
    manifest = {"increment": "6A", "development_samples": samples, "historical_fingerprints": frozen,
                "prompts": prompts, "plans": plans, "planned_utc": store.utc_now(),
                "allowed_request_differences": ["questions.screening.instructions", "questions.screening.criteria values"],
                "state_fields": ["title", "abstract"]}
    with new_artifacts({output / MANIFEST: json_bytes(manifest), output / "prompt-diffs.md": "".join(diffs).encode("utf-8")},
                       directory=output):
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "report", "plot"))
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        if args.phase == "plan":
            plan(args.database, args.output)
        elif args.phase == "report":
            from scripts.trustse_prefiltering_reports import report
            report(args.database, args.output)
        else:
            from scripts.trustse_prefiltering_reports import plot
            plot(args.output)
    except (OSError, ValueError, sqlite3.Error) as exc:
        parser.exit(1, f"Error: {exc}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
