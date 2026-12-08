"""Create the aggregate-only public bundle from the verified five-review analysis."""

import argparse
import json
from pathlib import Path

from jev_screening.storage import csv_bytes, new_artifacts
from jev_screening.study_provenance import digest, json_bytes
from scripts import compare_trustse as trustse
from scripts import cross_slr_benchmark as benchmark
from scripts.analyze_cross_slr import COHORTS, COUNT_FIELDS, METRICS, TRANSFER_COHORTS
from scripts.prepare_cross_slr import read_rows

RATE_FIELDS = ("exclusions", "evidence_loss_min", "evidence_loss_max")
TABLES = {
    "frozen-results.csv": ("frozen-policy-effectiveness.csv",
                           ("dataset", "family", "configuration", "basis", *COUNT_FIELDS, *METRICS, *RATE_FIELDS)),
    "pooled-results.csv": ("micro-aggregate.csv",
                           ("population", "family", "configuration", "datasets", *COUNT_FIELDS, *METRICS)),
    "retrospective-points.csv": ("retrospective-operating-points.csv",
                                ("dataset", "configuration", "threshold_exact", "N", "N_positive", "TN", "FN",
                                 "exclusions", "work_saved_exact", "evidence_loss_exact", "pareto")),
    "matched-comparisons.csv": ("matched-comparisons.csv",
                               ("dataset", "configuration", "historical_prompt", "policy", "historical_FN",
                                "historical_exclusions", "historical_work_saved", "jev_FN", "jev_exclusions",
                                "jev_work_saved", "jev_evidence_loss", "jev_dominates_on_FN_counts",
                                "gpt_dominates_this_point_on_FN_counts", "exact_FN_and_work_tie",
                                "jev_rate_dominance_robust_to_historical_UK_split",
                                "zero_FN_exclusions", "zero_FN_work_saved", "max_exclusions_at_historical_FN",
                                "FN_at_max_exclusions", "target_feasible", "min_FN_at_historical_work_saved",
                                "min_evidence_loss_at_historical_work_saved", "exclusions_at_min_evidence_loss")),
    "execution.csv": ("execution-summary.csv",
                      ("dataset", "family", "configuration", "accepted", "attempts", "failed_attempts", "retries",
                       "session_wall_seconds", "accepted_articles_per_second", "http_latency_ms_median",
                       "input_tokens", "output_tokens", "cost_usd")),
}
POLICY_FIELDS = ("configuration", "primitive", "choice_options", "native_outcomes", "score", "formula",
                 "threshold_exact", "model", "returned_build")


def _public_csv(path, columns):
    return csv_bytes(columns, ([row[column] for column in columns] for row in read_rows(path)))


def _protocols(analysis, trustse_path, root, cohorts):
    provenance = json.loads((analysis / "analysis-provenance.json").read_bytes())
    reviewed = provenance["datasets"]
    if set(reviewed) != cohorts.keys() or provenance["unique_live_responses"] != 2 * sum(n for n, _, _ in cohorts.values()):
        raise ValueError("Use a verified five-review benchmark analysis.")
    policy, choices = trustse.frozen_policy(trustse_path / trustse.FROZEN)
    instructions = {}
    for name in cohorts:
        folder = trustse_path if name == "TRUSTSE" else root / name
        plan, _ = benchmark.load_plan(folder)
        expected = reviewed[name]
        if (plan["plan_sha256"] != expected["plan_sha256"]
                or plan["policy_sha256"] != expected["policy_sha256"]
                or plan["policy_sha256"] != policy["policy_sha256"]):
            raise ValueError(f"{name} analysis does not match the frozen plan.")
        instructions[name] = {}
        for key in choices:
            # Extract only the instruction string from the verified dry-run request.
            prompt = json.loads((folder / f"dry-run-{key}.json").read_bytes())["questions"]["screening"]["instructions"]
            if digest(prompt.encode("utf-8")) != expected["experiments"][key]["prompt_sha256"]:
                raise ValueError(f"{name} {key} prompt does not match analyzed evidence.")
            instructions[name][key] = prompt
    return {"policy": policy["policy"], "policy_sha256": policy["policy_sha256"], "article_fields": ["title", "abstract"],
            "threshold_inclusive": True, "automatic_exclusion_requires": "definite EXCLUDE and passing score",
            "configurations": [{field: choice[field] for field in POLICY_FIELDS} for choice in choices.values()],
            "instructions": instructions}


def export(analysis, trustse_path, root, output):
    cohorts = COHORTS | TRANSFER_COHORTS
    hashes = json.loads((analysis / "artifact-sha256.json").read_bytes())
    published = {name for name, _ in TABLES.values()} | {"analysis-provenance.json", "retrospective-curves.svg"}
    for name in published:
        if digest((analysis / name).read_bytes()) != hashes[name]:
            raise ValueError(f"Analyzed artifact changed: {name}")
    files = {name: _public_csv(analysis / original, columns) for name, (original, columns) in TABLES.items()}
    files["cohorts.csv"] = csv_bytes(("dataset", "articles", "reference_include", "reference_exclude"),
                                    ((name, *count) for name, count in cohorts.items()))
    files["protocol.json"] = json_bytes(_protocols(analysis, trustse_path, root, cohorts))
    files["retrospective-curves.svg"] = (analysis / "retrospective-curves.svg").read_bytes()
    files = {name: content.replace(b"\r\n", b"\n") if name.endswith(".csv") else content
             for name, content in files.items()}
    with new_artifacts({output / name: contents for name, contents in files.items()}, directory=output):
        pass


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=benchmark.ROOT)
    parser.add_argument("--trustse", type=Path, default=trustse.OUTPUT)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args(argv)
    export(args.root / "analysis-expanded", args.trustse, args.root, args.output)


if __name__ == "__main__":
    main()
