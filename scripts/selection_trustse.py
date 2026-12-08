"""Freeze, execute, and report the Increment 8B TRUSTSE development study."""

import argparse
import json
from dataclasses import asdict, replace
from pathlib import Path

from jev_screening import evaluation_reports as reports, experiment_db as store, experiments, screening
from jev_screening.datasets import load_protocol, protocol_diff
from jev_screening.screening_analysis import returned_builds
from jev_screening.storage import new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts.prefilter_trustse import CONFIGURATIONS as PREVIOUS, EXPECTED_BUILD, MANIFEST, SAMPLES, sample_provenance

CONCURRENCY = 8
ORIGINAL_SHA256 = "2d109e2595734fc2a2b224fdec2a60f5ed71a620e6653032aa9e31b9f8649cbb"
FINAL_QUESTION = "Based on the above criteria, should the article be retained for full-text screening?\n"
FOUR_WAY_START = "Based on the criteria above, select exactly one of the four Choice outcomes:\n"
VARIANTS = {
    "E08": ("Jev-Binary", "SELECTION", "trustse_SELECTION_jev.txt"),
    "E09": ("E03-MAYBE", "SELECTION-4WAY", "trustse_SELECTION_jev_four_way.txt"),
}
CONFIGURATIONS = (*PREVIOUS, *VARIANTS)
PROVENANCE = ("experiment_input_sha256", "predictions_sha256", "references_sha256", "prompt_sha256")


def adapt_selection(original: str, four_way_cot: str) -> tuple[str, str]:
    if not original.endswith("\n" + FINAL_QUESTION):
        raise ValueError("The supplied SELECTION decision question differs from the archived source.")
    prefix, separator, ending = four_way_cot.partition(FOUR_WAY_START)
    if not prefix or not separator or not ending:
        raise ValueError("The archived COT four-way response instructions are missing.")
    return original, original.removesuffix(FINAL_QUESTION) + separator + ending


def verify_selection_request(parent, selection, before: str, after: str) -> None:
    left, right = json.loads(parent), json.loads(selection)
    for payload, expected in ((left, before), (right, after)):
        if (set(payload) != {"model", "state", "questions", "provider"}
                or set(payload["state"]) != {"title", "abstract"}
                or set(payload["questions"]) != {"screening"}
                or set(payload["questions"]["screening"]) != {"type", "instructions", "criteria"}
                or payload["questions"]["screening"].pop("instructions") != expected):
            raise ValueError("The stored request differs from the reviewed screening interface.")
    if left != right or json.dumps(left) != json.dumps(right):
        raise ValueError("The SELECTION request differs from COT beyond its instructions.")


def _baseline(db, samples):
    evidence, frozen = {}, {}
    for label, (_, suffix) in SAMPLES.items():
        for configuration in PREVIOUS:
            name = configuration + suffix
            report = reports.evaluate(db, name, include_requests=True)
            reports.require_complete([report])
            if (report.summary["backend"] != "openrouter" or returned_builds(report) != {EXPECTED_BUILD}
                    or report.summary["sample_id"] != samples[label]["sample_id"]
                    or report.summary["references_sha256"] != samples[label]["references_sha256"]
                    or [row["article_id"] for row in report.articles] != samples[label]["members"]):
                raise ValueError(f"{name} differs from the frozen live development evidence.")
            evidence[name] = report.evidence
            frozen[name] = {field: report.summary[field] for field in PROVENANCE}
    return evidence, frozen


def plan(database: Path, output: Path) -> None:
    if output.exists():
        raise FileExistsError(output)
    source = database.parent / "trustse_SELECTION.txt"
    original, original_hash = load_protocol(source)
    if original_hash != ORIGINAL_SHA256:
        raise ValueError("The researcher-supplied SELECTION fingerprint changed.")
    with store.open_database(database) as db:
        samples = sample_provenance(db, database.parent)
        evidence, frozen = _baseline(db, samples)
        binary, four_way = adapt_selection(original, evidence["E03-MAYBE"].instructions)
        plans, variants, files, previews = {}, {}, {}, {}
        diffs = ["# Increment 8B SELECTION adaptations\n"]
        for (name, (parent, prompt, filename)), instructions in zip(VARIANTS.items(), (binary, four_way)):
            parent_evidence = evidence[parent]
            config = parent_evidence.config
            criteria = screening.choice_criteria(config.choice_options)
            adapted = output / filename
            adapter = output / f"{prompt}.json"
            files[adapted] = instructions.encode("utf-8")
            files[adapter] = json_bytes({"version": 1, "instructions": instructions, "primitive": "choice",
                                         "outcomes": [{"identifier": key, "description": value} for key, value in criteria.items()],
                                         "parent": config.prompt})
            adapted_diff = protocol_diff(original, instructions, source.name, filename)
            parent_diff = protocol_diff(parent_evidence.instructions, instructions, config.prompt, prompt)
            diffs.append(f"\n## {name} compared with the supplied source\n\n")
            diffs.append(f"~~~diff\n{adapted_diff}~~~\n" if adapted_diff else "The archived source is used byte for byte.\n")
            diffs.append(f"\n## {name} compared with {parent}\n\n~~~diff\n{parent_diff}~~~\n")
        with new_artifacts(files, directory=output):
            for name, (parent, prompt, filename) in VARIANTS.items():
                adapted = output / filename
                adapter = output / f"{prompt}.json"
                registered = store.register_prompt(db, "TRUSTSE", prompt, source, adapted, configuration=adapter)
                text, _ = load_protocol(adapted)
                parent_config = evidence[parent].config
                variants[prompt] = {"filename": filename, "adapted_sha256": registered, "source_sha256": original_hash,
                                    "parent_prompt": parent_config.prompt, "native_order": list(screening.choice_criteria(
                                        parent_config.choice_options))}
                for label, (_, suffix) in SAMPLES.items():
                    baseline = evidence[parent + suffix]
                    config = replace(baseline.config, name=name + suffix, prompt=prompt)
                    prepared = experiments.prepare(db, config)
                    if (list(prepared.requests) != samples[label]["members"] or
                            prepared.requests.keys() != baseline.requests.keys() or experiments.selected_attempts(db, config.name)):
                        raise ValueError(f"{config.name} does not have the expected membership or empty attempt history.")
                    for key, payload in prepared.requests.items():
                        verify_selection_request(baseline.requests[key], payload, baseline.instructions, text)
                    experiments.dry_run(db, prepared, concurrency=CONCURRENCY)
                    previews[output / f"dry-run-{config.name}.json"] = next(iter(prepared.requests.values()))
                    plans[config.name] = {"parent_experiment": baseline.config.name, "sample": label,
                                          "config": dict(asdict(config), threshold=str(config.threshold)),
                                          "expected_returned_build": EXPECTED_BUILD, "prompt_sha256": registered,
                                          "experiment_input_sha256": prepared.fingerprint,
                                          "request_sha256": {key: digest(body) for key, body in prepared.requests.items()}}
            manifest = {"increment": "8B", "development_samples": samples, "historical_fingerprints": frozen,
                        "prompts": variants, "plans": plans, "concurrency": CONCURRENCY, "created_utc": store.utc_now(),
                        "allowed_request_differences": ["questions.screening.instructions"], "state_fields": ["title", "abstract"]}
            with new_artifacts({**previews, output / MANIFEST: json_bytes(manifest),
                                output / "prompt-diffs.md": "".join(diffs).encode("utf-8")}):
                pass


def run(database: Path, output: Path) -> int:
    manifest = json.loads((output / MANIFEST).read_bytes())
    expected = [name + suffix for name in VARIANTS for _, suffix in SAMPLES.values()]
    if (manifest["increment"] != "8B" or manifest["concurrency"] != CONCURRENCY
            or list(manifest["plans"]) != expected):
        raise ValueError("Unexpected Increment 8B execution plan.")
    with store.open_database(database) as db:
        for name in expected:
            config = experiments.load_config(db, name)
            saved = manifest["plans"][name]
            prepared = experiments.prepare(db, config)
            if (prepared.fingerprint != saved["experiment_input_sha256"] or config.backend != "openrouter"
                    or {key: digest(body) for key, body in prepared.requests.items()} != saved["request_sha256"]):
                raise ValueError(f"The reviewed requests changed for {name}.")
            status = experiments.execute(db, database, config, concurrency=CONCURRENCY)
            accepted = experiments.selected_attempts(db, name)
            builds = {row["model_returned"] for row in accepted.values() if row["status"] == "ok"}
            if builds - {EXPECTED_BUILD}:
                raise ValueError(f"{name} returned {builds!r}. Stored evidence requires a model-build review.")
            if status:
                return status
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "run", "report"))
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    if args.phase == "plan":
        plan(args.database, args.output)
    elif args.phase == "run":
        return run(args.database, args.output)
    else:
        from scripts.trustse_selection_reports import report
        report(args.database, args.output)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
