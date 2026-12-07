"""Measure offline ranking and operating-point analysis on synthetic evaluations."""

import argparse
import json
import platform
import random
from decimal import Decimal
from pathlib import Path
from statistics import median
from time import perf_counter

from jev_screening.operating_points import nondominated, observed_points
from jev_screening.screening_analysis import ranking_metrics
from jev_screening.storage import new_artifacts


def profile(size: int, seed: int, repetitions: int) -> dict:
    rng = random.Random(seed)
    half = Decimal(".5")
    scores = [Decimal(rng.randrange(101)) / 100 for _ in range(size)]
    labels = [i % 5 == 0 for i in range(size)]
    scored = list(zip(scores, labels))
    rows = [dict(article_id=str(i), screening_decision="EXCLUDE" if score < half else "INCLUDE",
                 derived_confidence=abs(2 * score - 1), choice_options=2, evaluation_status="evaluated",
                 reference_decision="INCLUDE" if labels[i] else "EXCLUDE") for i, score in enumerate(scores)]
    report = {"articles": size, "seed": seed, "python": platform.python_version(), "replicates": repetitions}
    for name, analysis in (("ranking", lambda: ranking_metrics(scored, brier=True)),
                           ("operating_points", lambda: nondominated(observed_points(rows)))):
        elapsed = []
        for _ in range(repetitions):
            start = perf_counter()
            result = analysis()
            elapsed.append(perf_counter() - start)
        report[name] = {"seconds": elapsed, "median_seconds": median(elapsed),
                        "result": result if isinstance(result, dict) else [str(point.threshold) for point in result]}
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--articles", type=int, default=10_000)
    parser.add_argument("--seed", type=int, default=20261207)
    parser.add_argument("--repetitions", type=int, default=3)
    parser.add_argument("--compare-to", type=Path)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.articles < 1 or args.repetitions < 1:
        parser.error("Articles and repetitions must be positive.")
    measured = profile(args.articles, args.seed, args.repetitions)
    if args.compare_to:
        original = json.loads(args.compare_to.read_bytes())
        if any(original[key] != measured[key] for key in ("articles", "seed", "replicates")):
            raise ValueError("The two profiling designs differ.")
        for name in ("ranking", "operating_points"):
            result = json.loads(json.dumps(measured[name]["result"], default=str))
            if result != original[name]["result"]:
                raise ValueError(f"The {name} analysis changed the measured result.")
            measured[name]["before_after_speedup"] = original[name]["median_seconds"] / measured[name]["median_seconds"]
    with new_artifacts({args.output: (json.dumps(measured, indent=2, default=str) + "\n").encode("utf-8")}):
        pass
    print(f"Saved profiling measurements to {args.output}.")


if __name__ == "__main__":
    main()
