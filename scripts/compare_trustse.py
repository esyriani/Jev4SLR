"""Plan and resume the authorized Increment 9 TRUSTSE benchmark."""

import argparse
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import replace
from fractions import Fraction
from pathlib import Path
from tempfile import TemporaryDirectory

from jev_screening import experiment_db as store, experiments, exclusion_policy, reference_snapshots as refs, screening_protocols
from jev_screening.comparative_alignment import doi_key, title_key
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts.audit_trustse_alignment import csv_rows, read_corpus

RESULTS = Path("results/evaluation")
OUTPUT = RESULTS / "9-trustse-comparison"
FROZEN = "frozen-policy-manifest.json"
MANIFEST = "configuration-manifest.json"
DATABASE = "benchmark.sqlite"
SAMPLE = "trustse-curation-complete-530"
CONCURRENCY = 8
EXPECTED = {"Jev-Binary": (2, exclusion_policy.PROBABILITY, Fraction(91, 100)),
            "Jev-FourWay": (4, exclusion_policy.TOP_TWO, Fraction(23, 50))}


def frozen_policy(path):
    policy = json.loads(path.read_bytes())
    identity = {key: value for key, value in policy.items() if key not in ("frozen_utc", "policy_sha256")}
    choices = {row["configuration"]: row for row in policy["policies"]}
    if (refs.fingerprint(identity) != policy["policy_sha256"] or policy["policy"] != exclusion_policy.POLICY_ID
            or len(policy["policies"]) != len(EXPECTED) or choices.keys() != EXPECTED.keys()):
        raise ValueError("The 8C frozen policy manifest differs from the approved policy.")
    for name, (count, score, threshold) in EXPECTED.items():
        entry = choices[name]
        if (entry["choice_options"] != count or entry["score"] != score or Fraction(entry["threshold_exact"]) != threshold
                or entry["formula"] != exclusion_policy.FORMULAS[count][score] or entry["backend"] != "openrouter"):
            raise ValueError(f"{name} does not match the authorized frozen configuration.")
    return policy, choices


def _check_artifact(path, hashes, key=None):
    observed = digest(path.read_bytes())
    if hashes[key or path.name] != observed:
        raise ValueError(f"The archived artifact {path.name} differs from its fingerprint.")
    return observed


def cohort(curation, alignment, frozen):
    archive = json.loads((alignment / "reference-snapshot-manifest.json").read_bytes())
    snapshot_path = alignment / "curation-reference-snapshot.json"
    population_path = alignment / "evaluation-populations.json"
    _check_artifact(snapshot_path, archive["output_sha256"])
    _check_artifact(population_path, archive["output_sha256"])
    snapshot = refs.load(snapshot_path)
    source_sha = _check_artifact(curation, snapshot.source, "source_file_sha256")
    records, _, _ = read_corpus(curation)
    source = {r.article_id: r for r in records.values()}
    articles = {key: refs.Article(key, r.title, r.abstract, r.bibtex, r.screening, r.final) for key, r in source.items()}
    labels = {entry.article.article_id: entry.label for entry in snapshot.references}
    approved = next(row for row in json.loads(population_path.read_bytes()) if row["population"] == "curation_eligible_candidate")
    ordered = approved["membership"]
    expected = frozen["benchmark"]
    if (len(articles) != len(records) or articles != {row.article.article_id: row.article for row in snapshot.references}
            or refs.dataset_fingerprint(snapshot.dataset_id, articles, snapshot.rules) != expected["curation_dataset_sha256"]
            or snapshot.rules != refs.eligibility("screening", True)
            or refs.fingerprint(ordered) != expected["ordered_eligible_membership_sha256"]
            or set(ordered) != {key for key, row in source.items() if row.eligible}
            or len(ordered) != expected["N"]
            or Counter(labels[key] for key in ordered) != {"INCLUDE": expected["include"], "EXCLUDE": expected["exclude"]}
            or (len(ordered), expected["include"], expected["exclude"]) != (530, 109, 421)):
        raise ValueError("The curation article evidence does not match the frozen complete-text benchmark.")
    return snapshot, source, labels, ordered, source_sha, archive


def development_overlap(db, choices, ordered, source, alignment, archive):
    path = alignment / "development-data-overlap.csv"
    sha = _check_artifact(path, archive["output_sha256"])
    sample_ids = {row["sample_id"] for entry in choices.values() for row in entry["development_experiments"]}
    development = {}
    for sample in sorted(sample_ids):
        for row in store.sample_references(db, sample, include_text=True):
            key = row["article_id"]
            doi = db.execute("SELECT DOI FROM Articles WHERE Key=?", (key,)).fetchone()[0]
            development[key] = (title_key(row["Title"]), doi_key(doi))
    _, rows = csv_rows(path)
    records = defaultdict(dict)
    identified = set()
    for row in rows:
        if row["comparison"] != "public_curation_to_revised" or row["status"] not in ("matched", "ambiguous"):
            continue
        key, old = row["source_article_id"], row["revised_article_id"]
        if key not in source or old not in development:
            raise ValueError("The 8A overlap evidence differs from the frozen development or curation records.")
        records[key][old] = f"8A {row['status']} by {row['method']}"
        identified.add(old)
    if identified != development.keys():
        raise ValueError("The 8A mapping does not cover every frozen development record.")
    for key in ordered:
        current = source[key]
        for old, (title, doi) in development.items():
            if ((title and title == title_key(current.title)) or (doi and doi == doi_key(current.doi))):
                records[key].setdefault(old, "shared exact normalized title or DOI")
    overlap = {key: records[key] for key in ordered if records.get(key)}
    rows = [{"article_id": key, "development_overlap": key in overlap,
             "revised_development_ids": "|".join(sorted(overlap.get(key, {}))),
             "evidence": "|".join(overlap.get(key, {}).values())} for key in ordered]
    return rows, sha


def _prompts(db, choices):
    payloads, authorized = {}, {}
    for name, entry in choices.items():
        parent = entry["development_experiments"][0]["experiment_id"]
        config = experiments.load_config(db, parent)
        sample = store.sample_record(db, config.sample)
        row = store.read_prompt(db, sample["dataset_id"], config.prompt)
        protocol = screening_protocols.for_request(db, row, config.primitive, config.choice_options)
        outcome_definitions = [{"identifier": item.identifier, "description": item.description} for item in protocol.outcomes]
        expected = (entry["model"], entry["prompt"], entry["primitive"], entry["choice_options"], entry["backend"])
        if ((config.model, config.prompt, config.primitive, config.choice_options, config.backend) != expected
                or row["adapted_sha256"] != entry["prompt_sha256"] or protocol.sha256 != entry["protocol_sha256"]
                or outcome_definitions != entry["native_outcomes"]):
            raise ValueError(f"The registered source protocol for {name} differs from its frozen configuration.")
        filenames = []
        for filename, content, sha in ((row["original_file"], row["original_text"], row["original_sha256"]),
                                       (row["adapted_file"], row["instructions"], row["adapted_sha256"])):
            if Path(filename).name != filename or digest(content.encode("utf-8")) != sha:
                raise ValueError(f"The frozen prompt bytes failed validation for {name}.")
            if payloads.setdefault(filename, content.encode("utf-8")) != content.encode("utf-8"):
                raise ValueError("Two frozen prompt files use the same name with different contents.")
            filenames.append(filename)
        authorized[name] = (replace(config, name=name + "-TRUSTSE-530", sample=SAMPLE, dataset="TRUSTSE"), *filenames)
    return payloads, authorized


def verify_request(body, expected, article, instructions):
    payload = json.loads(body)
    criteria = [(row["identifier"], row["description"]) for row in expected["native_outcomes"]]
    question = payload.get("questions", {}).get("screening", {})
    if (set(payload) != {"model", "state", "questions", "provider"} or payload["model"] != expected["model"]
            or payload["state"] != {"title": article.title, "abstract": article.abstract}
            or payload["provider"] != {"allow_fallbacks": False} or set(payload["questions"]) != {"screening"}
            or set(question) != {"type", "instructions", "criteria"} or question["type"] != expected["primitive"]
            or question["instructions"] != instructions or list(question["criteria"].items()) != criteria):
        raise ValueError(f"{article.article_id} request differs from the frozen protocol or article-only state.")


def plan(args):
    if args.output.exists():
        raise FileExistsError(args.output)
    frozen, choices = frozen_policy(args.policy)
    snapshot, source, labels, ordered, source_sha, archive = cohort(args.curation, args.alignment, frozen)
    _check_artifact(args.historical, frozen["benchmark"], "historical_matrices_sha256")
    with store.open_database(args.database, writable=False) as old:
        old.execute("BEGIN")
        payloads, authorized = _prompts(old, choices)
        overlap, overlap_sha = development_overlap(old, choices, ordered, source, args.alignment, archive)
    with TemporaryDirectory(prefix="jev-trustse9-preflight-") as directory:
        work = Path(directory)
        dbpath = work / DATABASE
        for filename, body in payloads.items():
            (work / filename).write_bytes(body)
        with closing(sqlite3.connect(dbpath)) as db, db:
            db.executescript("""CREATE TABLE Dataset (DatasetID TEXT PRIMARY KEY, Name TEXT NOT NULL);
                CREATE TABLE Articles (Key TEXT PRIMARY KEY, DatasetID TEXT NOT NULL REFERENCES Dataset(DatasetID),
                    Title TEXT, Abstract TEXT, Bibtex TEXT, ScreenedDecision TEXT, FinalDecision TEXT);""")
            db.execute("INSERT INTO Dataset VALUES (?,?)", (snapshot.dataset_id, snapshot.dataset))
            db.executemany("INSERT INTO Articles VALUES (?,?,?,?,?,?,?)",
                           ((a.article_id, snapshot.dataset_id, a.title, a.abstract, a.bibtex, a.screening, a.final)
                            for a in (row.article for row in snapshot.references)))
        plans, files = {}, {}
        with store.open_database(dbpath) as db:
            with store.transaction(db):
                store.register_sample(db, SAMPLE, [(key, labels[key]) for key in ordered],
                                      {"dataset": snapshot.dataset, "stratify_by": "screening", "actual_size": len(ordered),
                                       "require_complete_text": True, "dataset_sha256": snapshot.dataset_sha256,
                                       "source_filename": args.curation.name, "source_sha256": source_sha,
                                       "documented_screening_stage": frozen["benchmark"]["reference"] + " Stage unresolved."})
            for configuration, (config, source_file, adapted_file) in authorized.items():
                expected = choices[configuration]
                store.register_prompt(db, config.dataset, config.prompt, work / source_file, work / adapted_file)
                prepared = experiments.prepare(db, config)
                if list(prepared.requests) != ordered:
                    raise ValueError("The registered experiment differs from the reviewed cohort order.")
                text = payloads[adapted_file].decode("utf-8")
                for key, body in prepared.requests.items():
                    verify_request(body, expected, source[key], text)
                experiments.dry_run(db, prepared, concurrency=CONCURRENCY)
                plans[configuration] = {"experiment_id": config.name, "experiment_input_sha256": prepared.fingerprint,
                                        "request_sha256": {key: digest(body) for key, body in prepared.requests.items()},
                                        "timeout_seconds": config.timeout, "max_attempts": config.max_attempts}
                files[f"dry-run-{configuration}.json"] = next(iter(prepared.requests.values()))
            reference = store.sample_snapshot(store.sample_record(db, SAMPLE))
        files[DATABASE] = dbpath.read_bytes()
    overlap_fields = tuple(overlap[0])
    files["development-overlap.csv"] = csv_bytes(overlap_fields, (row.values() for row in overlap))
    files["reference-snapshot.json"] = json_bytes(reference.document())
    files[FROZEN] = args.policy.read_bytes()
    files["historical-confusion-matrices.csv"] = args.historical.read_bytes()
    files.update({f"prompts/{name}": body for name, body in payloads.items()})
    manifest = {"study": "9", "created_utc": store.utc_now(), "policy_sha256": frozen["policy_sha256"],
                "curation_sha256": source_sha, "dataset_sha256": snapshot.dataset_sha256, "sample_id": SAMPLE,
                "membership_sha256": refs.fingerprint(ordered), "reference_snapshot_sha256": reference.sha256,
                "development_overlap_source_sha256": overlap_sha, "concurrency": CONCURRENCY, "plans": plans,
                "immutable_files": {name: digest(body) for name, body in files.items() if name != DATABASE}}
    manifest["plan_sha256"] = refs.fingerprint(manifest)
    with new_artifacts({args.output / name: body for name, body in files.items()} | {args.output / MANIFEST: json_bytes(manifest)},
                       directory=args.output):
        pass


def load_plan(output):
    manifest = json.loads((output / MANIFEST).read_bytes())
    frozen, choices = frozen_policy(output / FROZEN)
    if (refs.fingerprint({k: v for k, v in manifest.items() if k != "plan_sha256"}) != manifest["plan_sha256"]
            or manifest["study"] != "9" or manifest["policy_sha256"] != frozen["policy_sha256"]
            or manifest["concurrency"] != CONCURRENCY or manifest["plans"].keys() != choices.keys()):
        raise ValueError("The saved benchmark plan differs from its fingerprint or frozen policies.")
    for name in manifest["immutable_files"]:
        _check_artifact(output / name, manifest["immutable_files"], name)
    return manifest, choices


def run(output):
    manifest, choices = load_plan(output)
    path = output / DATABASE
    failed = False
    with store.open_database(path) as db:
        for name, policy in choices.items():
            saved = manifest["plans"][name]
            config = experiments.load_config(db, saved["experiment_id"])
            prepared = experiments.prepare(db, config)
            if (config.backend != "openrouter" or prepared.fingerprint != saved["experiment_input_sha256"]
                    or {key: digest(body) for key, body in prepared.requests.items()} != saved["request_sha256"]):
                raise ValueError(f"{name} request fingerprint verification failed.")
            known = experiments.selected_attempts(db, config.name)
            builds = {row["model_returned"] for row in known.values() if row["status"] == "ok"}
            if builds - {policy["returned_build"]}:
                raise ValueError(f"{name} has accepted evidence from an unexpected build. Review before resuming.")
            unexpected = set()

            def check_build(_key, _attempt, outcome):
                build = outcome.exchange.metadata.get("model_returned")
                if outcome.error is None and build != policy["returned_build"]:
                    unexpected.add(build)
                    # The existing scheduler drains dispatched attempts on this interruption.
                    raise KeyboardInterrupt

            status = experiments.execute(db, path, config, concurrency=CONCURRENCY, on_attempt=check_build)
            if unexpected:
                raise ValueError(f"{name} returned a different build: {unexpected!r}. Dispatch stopped.")
            terminal = experiments.selected_attempts(db, config.name)
            if status == 130 or any(row["http_status"] in (401, 402, 403) for row in terminal.values()):
                return status or 1
            failed = failed or bool(status)
    return int(failed)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("plan", "run", "report"))
    parser.add_argument("--output", type=Path, default=OUTPUT)
    parser.add_argument("--database", type=Path, default=store.DEFAULT_DATABASE,
                        help="private development database used only for the plan")
    parser.add_argument("--policy", type=Path, default=RESULTS / "8c-trustse-exclusion-policy" / FROZEN)
    parser.add_argument("--alignment", type=Path, default=RESULTS / "8a-trustse-alignment")
    parser.add_argument("--curation", type=Path, default=Path("data/reference/trustse-curation/TrustSE.tsv"))
    parser.add_argument("--historical", type=Path, default=Path("data/reference/trustse-historical/confusion-matrices.csv"))
    parser.add_argument("--test-results", type=Path, help="passing pytest JUnit XML to archive with the report")
    args = parser.parse_args(argv)
    if args.phase == "plan":
        plan(args)
    elif args.phase == "run":
        return run(args.output)
    else:
        from scripts.trustse_comparative_reports import report
        report(args.output, args.test_results)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
