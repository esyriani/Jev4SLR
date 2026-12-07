"""Prepare an offline cross-SLR benchmark candidate and review the source populations."""

import argparse
import csv
import json
import sqlite3
from collections import Counter, defaultdict
from contextlib import closing
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from jev_screening import evaluation, experiment_db as store, experiments, reference_snapshots as refs
from jev_screening.research import REFERENCE_LABELS
from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts import compare_trustse as trustse
from scripts.cross_slr_benchmark import ROOT, validate

SENT = Path("data/reference/behave-curation")
BASED_ON = Path("docs/experiments/10-behave-protocol")
GOLD_BY_OUTCOME = {"TP": "INCLUDE", "FN": "INCLUDE", "TN": "EXCLUDE", "FP": "EXCLUDE"}
ALIASES = {"esm_2": "ESM2", "gamese": "GAMESEFINAL"}
LOCAL_FIELDS = ("total_articles", "include", "exclude", "include_prevalence", "complete_text",
                "eligible_include", "eligible_exclude", "complete_text_eligible", "reference_stage",
                "registered_original_files", "public_prompt_template_configuration")


def read_rows(path, delimiter=","):
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=delimiter))


def read_population(path):
    articles = {}
    for row in read_rows(path, "\t"):
        key = row["key"]
        if not key.strip() or key in articles:
            raise ValueError(f"{path} has a blank or duplicate record identifier.")
        articles[key] = refs.Article(key, row["title"], row["abstract"], row.get("bibtex"),
                                     row["screened_decision"], row.get("final_decision"))
    return articles


def eligible_articles(articles):
    return {key: REFERENCE_LABELS[row.screening] for key, row in articles.items()
            if (row.title or "").strip() and (row.abstract or "").strip() and row.screening in REFERENCE_LABELS}


def historical_records(path):
    datasets = defaultdict(lambda: defaultdict(dict))
    for row in read_rows(path):
        prompt = row["Prompt"]
        if prompt not in ("COT", "SELECTION"):
            continue
        articles = datasets[row["Dataset"]][prompt]
        key, decision = row["Article"], row["Decision"]
        if not key.strip() or key in articles or decision not in (GOLD_BY_OUTCOME.keys() | {"UK"}):
            raise ValueError(f"Invalid historical record in {row['Dataset']} / {prompt}.")
        articles[key] = decision
    return datasets


def historical_summary(prompts):
    a, b = (prompts.get(key, {}) for key in ("COT", "SELECTION"))
    in_common = a.keys() & b.keys()
    opposite = sum(1 for key in in_common
                   if (left := GOLD_BY_OUTCOME.get(a[key])) and (right := GOLD_BY_OUTCOME.get(b[key])) and left != right)
    return {"COT_n": len(a), "SELECTION_n": len(b), "historical_id_sets_match": a.keys() == b.keys() if prompts else None,
            "historical_conflicting_gold": opposite if prompts else None,
            "historical_both_uk": sum(a[key] == b[key] == "UK" for key in in_common) if prompts else None,
            "points": {name: dict(Counter(outcomes.values())) for name, outcomes in prompts.items()}}


def aggregate_baselines(points, include, exclude):
    """Keep observed historical metrics separate from curation-denominator estimates."""
    requires_gold_totals = ("UK_POS", "UK_NEG", "N_positive", "N_negative", "retention_recall",
                            "negative_exclusion_rate", "prefiltering_loss")
    records = []
    for prompt, counts in points.items():
        tp, tn, fp, fn, uk = (counts[key] for key in ("TP", "TN", "FP", "FN", "UK"))
        uk_pos, uk_neg = include - tp - fn, exclude - tn - fp
        if min(uk_pos, uk_neg) < 0 or uk_pos + uk_neg != uk:
            raise ValueError(f"{prompt} archive counts are incompatible with the proposed class totals.")
        matrix = evaluation.Confusion(tp, tn, fp, fn, uk_pos, uk_neg)
        metrics = {**matrix.counts(), **evaluation.metrics(matrix)}
        records.extend([
            {"prompt": prompt, "basis": "historical_archive",
             **{key: None if key in requires_gold_totals else value for key, value in metrics.items()}},
            {"prompt": prompt, "basis": "conditional_on_curation_class_totals", **metrics},
        ])
    return records


def inventory(local_path, outcome_path, submitted):
    history = historical_records(outcome_path)
    sources = {path.stem.upper(): path for path in submitted.glob("*.tsv") if not path.name.startswith("Curated-")}
    rows = []
    local_rows = read_rows(local_path)
    historical_names = {ALIASES.get(row["dataset"].lower(), row["dataset"].upper()) for row in local_rows}
    all_rows = local_rows + [{"dataset": name} for name in sorted(history.keys() - historical_names)]
    for local in all_rows:
        name = local["dataset"].upper()
        historical = ALIASES.get(name.lower(), name)
        source = sources.get(name)
        source_counts = {}
        if source:
            articles = read_population(source)
            labels = Counter(eligible_articles(articles).values())
            source_counts = dict(submitted_name=source.name, submitted_sha256=digest(source.read_bytes()),
                                 submitted_total=len(articles), submitted_eligible=sum(labels.values()),
                                 submitted_include=labels["INCLUDE"], submitted_exclude=labels["EXCLUDE"],
                                 submitted_eligible_prevalence=labels["INCLUDE"] / sum(labels.values()) if labels else None)
        summary = historical_summary(history.get(historical, {}))
        curation_n = source_counts.get("submitted_eligible")
        local_n = int(local["complete_text_eligible"]) if "complete_text_eligible" in local else None
        denominator = summary["COT_n"]
        if name == "TRUSTSE":
            decision = "Reuse approved Increment 9 cohort and predictions."
        elif name == "BEHAVE":
            decision = "Use the original submitted complete-text cohort. Historical UK split remains unverified."
        elif not denominator:
            decision = "Excluded. No historical COT and SELECTION operating points in the study export."
        elif name == "GAMESE":
            decision = "Excluded. Historical GameSEFinal stage differs from the available complete-text populations."
        elif curation_n != denominator:
            decision = "Excluded. No verified original eligible population with both historical denominators."
        elif summary["historical_conflicting_gold"]:
            decision = "Excluded. Historical gold indications differ between prompts and require review."
        else:
            decision = "Deferred. Original eligible count matches. Gold, protocol and researcher scope review required."
        rows.append({
            "dataset": name, "historical_name": historical if denominator else None,
            **{key: local.get(key) for key in LOCAL_FIELDS},
            **source_counts,
            **{key: value for key, value in summary.items() if key not in ("points", "conflicts")},
            "historical_definite_count_sources": "PromptSR outcome archive" if denominator else None,
            "eligible_population_count_match": ("original submitted" if curation_n == denominator else
                                                "local SQLite" if local_n == denominator else "none") if denominator else None,
            "disposition": decision,
        })
    return rows


def _estimate(completed, cases, build):
    with store.open_database(completed / trustse.DATABASE, writable=False) as db:
        trust_manifest, policies = trustse.load_plan(completed)
        trust_manifest["dataset"] = "TRUSTSE"
        trust_cases = validate(db, trust_manifest, policies, completed)
    estimates = []
    for row in read_rows(completed / "execution-summary.csv"):
        key = row["configuration"]
        n = len(cases[key])
        multiplier = Decimal(n) / int(row["accepted"])
        byte_ratio = Decimal(sum(map(len, cases[key].values()))) / sum(map(len, trust_cases[key].requests.values()))
        inputs = int(row["input_tokens"])
        outputs = int(row["output_tokens"])
        token_ratio = (inputs * byte_ratio + outputs * multiplier) / (inputs + outputs)
        estimates.append({"configuration": key, "eligible_articles": n, "initial_requests": n,
                          "seconds_at_concurrency_8": round(Decimal(row["session_wall_seconds"]) * multiplier, 2),
                          "input_tokens": round(inputs * byte_ratio), "output_tokens": round(outputs * multiplier),
                          "cost_usd": round(Decimal(row["cost_usd"]) * token_ratio, 6),
                          "returned_build_expected": build})
    return estimates


def prepare(dataset, source, completed, output, protocols, stage, blockers, evidence):
    """Freeze an isolated source snapshot and its exact request hashes."""
    if output.exists():
        raise FileExistsError(output)
    frozen, policies = trustse.frozen_policy(completed / trustse.FROZEN)
    archived, _ = trustse.load_plan(completed)
    population = read_population(source)
    eligible = eligible_articles(population)
    labels = Counter(eligible.values())
    sample = f"{dataset.lower()}-curation-complete-{len(eligible)}"
    source_bytes = source.read_bytes()
    files = {trustse.FROZEN: (completed / trustse.FROZEN).read_bytes(),
             f"source/{source.name}": source_bytes, **evidence}
    cases, plans = {}, {}
    with TemporaryDirectory(prefix="jev-cross-slr-plan-") as temp:
        work = Path(temp)
        path = work / trustse.DATABASE
        with closing(sqlite3.connect(path)) as db, db:
            db.executescript("""CREATE TABLE Dataset (DatasetID TEXT PRIMARY KEY, Name TEXT NOT NULL);
                CREATE TABLE Articles (Key TEXT PRIMARY KEY, DatasetID TEXT NOT NULL REFERENCES Dataset(DatasetID),
                    Title TEXT, Abstract TEXT, Bibtex TEXT, ScreenedDecision TEXT, FinalDecision TEXT);""")
            db.execute("INSERT INTO Dataset VALUES (?, ?)", (dataset, dataset))
            db.executemany("INSERT INTO Articles VALUES (?, ?, ?, ?, ?, ?, ?)",
                           ((a.article_id, dataset, a.title, a.abstract, a.bibtex, a.screening, a.final)
                            for a in population.values()))
        with store.open_database(completed / trustse.DATABASE, writable=False) as baseline:
            configs = {name: experiments.load_config(baseline, archived["plans"][name]["experiment_id"]) for name in policies}
        with store.open_database(path) as db:
            with store.transaction(db):
                store.register_sample(db, sample, list(eligible.items()),
                                      {"dataset": dataset, "stratify_by": "screening", "actual_size": len(eligible),
                                       "require_complete_text": True, "source_filename": source.name,
                                       "source_sha256": digest(source_bytes), "documented_screening_stage": stage})
            snapshot = store.sample_snapshot(store.sample_record(db, sample))
            for key, policy in policies.items():
                original, adapted = protocols[key]
                store.register_prompt(db, dataset, policy["prompt"], original, adapted)
                config = replace(configs[key], name=f"{key}-{dataset}-{len(eligible)}", sample=sample, dataset=dataset)
                prepared = experiments.prepare(db, config)
                cases[key] = prepared.requests
                experiments.dry_run(db, prepared, concurrency=trustse.CONCURRENCY)
                for file in (original, adapted):
                    files[f"prompts/{file.name}"] = file.read_bytes()
                files[f"dry-run-{key}.json"] = next(iter(prepared.requests.values()))
                plans[key] = {"experiment_id": config.name, "experiment_input_sha256": prepared.fingerprint,
                              "adapted_prompt_sha256": digest(adapted.read_bytes()),
                              "request_sha256": {article: digest(body) for article, body in prepared.requests.items()}}
        database = path.read_bytes()
    estimates = _estimate(completed, cases, next(iter(policies.values()))["returned_build"])
    files.update({"reference-snapshot.json": json_bytes(snapshot.document()),
                  "estimates.csv": csv_bytes(tuple(estimates[0]), (row.values() for row in estimates))})
    manifest = {"study": "10", "dataset": dataset, "created_utc": store.utc_now(), "blockers": blockers,
                "policy_sha256": frozen["policy_sha256"], "sample_id": sample, "concurrency": trustse.CONCURRENCY,
                "population": len(population), "eligible_counts": dict(labels), "dataset_sha256": snapshot.dataset_sha256,
                "reference_snapshot_sha256": snapshot.sha256, "membership_sha256": refs.fingerprint(list(eligible)),
                "plans": plans, "immutable_files": {name: digest(body) for name, body in files.items()}}
    manifest["plan_sha256"] = refs.fingerprint(manifest)
    files.update({trustse.MANIFEST: json_bytes(manifest), trustse.DATABASE: database})
    with new_artifacts({output / name: content for name, content in files.items()}, directory=output):
        with store.open_database(output / trustse.DATABASE, writable=False) as db:
            validate(db, manifest, policies, output)
    print(f"{dataset} prepared {len(eligible)} eligible records, {dict(labels)}, at {output}.", flush=True)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("phase", choices=("inventory", "prepare"))
    parser.add_argument("--output", type=Path)
    parser.add_argument("--historical", type=Path, default=Path("data/final_gpt4_data_parsed_2-30740.csv"))
    parser.add_argument("--local-inventory", type=Path, default=trustse.RESULTS / "6c-prep/dataset-inventory.csv")
    parser.add_argument("--submitted", type=Path, default=SENT)
    parser.add_argument("--trustse", type=Path, default=trustse.OUTPUT)
    args = parser.parse_args(argv)
    if args.phase == "inventory":
        rows = inventory(args.local_inventory, args.historical, args.submitted)
        fields = tuple(dict.fromkeys(key for row in rows for key in row))
        with new_artifacts({args.output or ROOT / "dataset-inventory.csv":
                            csv_bytes(fields, ([row.get(key) for key in fields] for row in rows))}):
            pass
        return
    source = args.submitted / "Behave.tsv"
    review = args.submitted / "historical-workbook-extract.json"
    history = historical_summary(historical_records(args.historical)["BEHAVE"])
    workbook = json.loads(review.read_bytes())
    if digest(source.read_bytes()) != workbook["curation_sources"][source.name]:
        raise ValueError("The submitted BEHAVE export differs from the pinned curation source.")
    if any(any(history["points"][key][field] != value for field, value in row["definite_counts"].items())
           for key, row in workbook["points"].items()):
        raise ValueError("The historical BEHAVE workbook and outcome export differ on definite counts.")
    if (history["COT_n"], history["SELECTION_n"], history["historical_conflicting_gold"]) != (584, 584, 1):
        raise ValueError("The historical export differs from the audited BEHAVE study evidence.")
    if Counter(eligible_articles(read_population(source)).values()) != {"INCLUDE": 144, "EXCLUDE": 440}:
        raise ValueError("The submitted BEHAVE cohort differs from the audited complete-text counts.")
    original = BASED_ON / "review-source.txt"
    aggregate = aggregate_baselines(history["points"], 144, 440)
    prepare("BEHAVE", source, args.trustse, args.output or ROOT / "BEHAVE",
            {key: (original, BASED_ON / f"{key}.txt") for key in trustse.EXPECTED},
            "Curation joins author final database-search selection to citation titles. Some decisions used full text. "
            "Both stored reference columns use that same annotation.",
            [], {f"source/{review.name}": review.read_bytes(),
                       "historical-aggregate-metrics.csv": csv_bytes(tuple(aggregate[0]), (row.values() for row in aggregate)),
                       "historical-outcomes-audit.json": json_bytes({**history,
                           "source_sha256": digest(args.historical.read_bytes()),
                           "UK_POS": None, "UK_NEG": None,
                           "aggregate_alignment": "Original complete-text submission and historical operating points "
                                                  "have the same population size. Class totals are independently known "
                                                  "only for the curation cohort. The comparison is unpaired."})})


if __name__ == "__main__":
    main()
