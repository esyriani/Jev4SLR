"""Read the historical GPT-4-Turbo COT and SELECTION outcomes."""

import csv
from collections import defaultdict


GOLD_BY_OUTCOME = {"TP": "INCLUDE", "FN": "INCLUDE", "TN": "EXCLUDE", "FP": "EXCLUDE"}


def historical_records(path):
    datasets = defaultdict(lambda: defaultdict(dict))
    with path.open(encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            prompt = row["Prompt"]
            if prompt not in ("COT", "SELECTION"):
                continue
            articles = datasets[row["Dataset"]][prompt]
            key, decision = row["Article"], row["Decision"]
            if not key.strip() or key in articles or decision not in GOLD_BY_OUTCOME.keys() | {"UK"}:
                raise ValueError(f"Invalid historical record in {row['Dataset']} / {prompt}.")
            articles[key] = decision
    return datasets
