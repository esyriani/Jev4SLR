"""Dataset-independent statistics on stored screening evaluations."""

from collections import Counter
from collections.abc import Iterable
from decimal import Decimal
from statistics import mean, median

from . import evaluation as policy, evaluation_reports as reports, screening

STATS = ("count", "mean", "median", "minimum", "maximum")


def ranking_metrics(scored: Iterable[tuple[Decimal, bool]], *, brier: bool = False) -> dict:
    """Compute tied AUROC and noninterpolated AP over distinct score groups."""
    observations = list(scored)
    positives = sum(int(label) for _, label in observations)
    negatives = len(observations) - positives
    auc = ap = None
    if positives and negatives:
        groups = Counter(observations)
        lower_negative, seen_positive, seen, wins = negatives, 0, 0, 0
        ap = 0.0
        for score in sorted({value for value, _ in groups}, reverse=True):
            added_positive, tied_negative = groups[score, True], groups[score, False]
            lower_negative -= tied_negative
            wins += added_positive * (2 * lower_negative + tied_negative)
            seen_positive += added_positive
            seen += added_positive + tied_negative
            ap += (added_positive / positives) * (seen_positive / seen)
        auc = wins / (2 * positives * negatives)
    loss = mean((score - int(label)) ** 2 for score, label in observations) if brier and observations else None
    return {"N_positive": positives, "N_negative": negatives, "AUROC": auc,
            "average_precision": ap, "Brier": loss}


def confusion(rows: Iterable[dict]) -> policy.Confusion:
    counts = Counter((row["confusion_category"], row["reference_decision"]) for row in rows)
    total = Counter()
    for (category, _), n in counts.items():
        total[category] += n
    uk_pos = counts[policy.UK, screening.INCLUDE]
    return policy.Confusion(total["TP"], total["TN"], total["FP"], total["FN"], uk_pos, total[policy.UK] - uk_pos)


def returned_builds(report: reports.Report) -> set:
    return {row["model_returned"] for row in report.articles if row["evaluation_status"] == "evaluated"}


def compatible_builds(first: reports.Report, second: reports.Report) -> bool:
    left, right = returned_builds(first), returned_builds(second)
    return left == right and len(left) == 1 and bool(next(iter(left)))


def pool_confusion(first: reports.Report, second: reports.Report) -> policy.Confusion:
    fields = ("dataset", "backend", "model", "primitive", "choice_options", "prompt", "prompt_sha256",
              "reference_source", *reports.POLICY_FIELDS)
    if any(first.summary[field] != second.summary[field] for field in fields) or not compatible_builds(first, second):
        raise ValueError("The pooled reports have incompatible configurations, evaluation policies, or returned builds.")
    rows = first.articles + second.articles
    if (len({row["article_id"] for row in rows}) != len(rows)
            or any(row["evaluation_status"] != "evaluated" for row in rows)):
        raise ValueError("Pooling requires distinct articles and complete evaluations.")
    return confusion(rows)


def distribution(values: Iterable) -> dict:
    data = list(values)
    return dict(zip(STATS, (len(data), mean(data), median(data), min(data), max(data)))) if data else dict.fromkeys(STATS) | {"count": 0}


def ranking_diagnostics(rows: list[dict], options: int) -> list[dict]:
    def get(row, field):
        return Decimal(row[f"probability_{field}"])

    scores = {"P(INCLUDE)": lambda row: get(row, "include")}
    if options == 4:
        scores.update({
            "P(INCLUDE)+P(MAYBE_INCLUDE)": lambda row: get(row, "include") + get(row, "maybe_include"),
            "P(INCLUDE)-P(EXCLUDE)": lambda row: get(row, "include") - get(row, "exclude"),
            "1-P(EXCLUDE)": lambda row: 1 - get(row, "exclude"),
        })
    result = [{"score": label, "positive_class": "INCLUDE",
               **ranking_metrics(((score(row), row["reference_decision"] == "INCLUDE") for row in rows),
                                 brier=options == 2)} for label, score in scores.items()]
    exclude = ranking_metrics((get(row, "exclude"), row["reference_decision"] == "EXCLUDE")
                              for row in rows if row["native_choice"] == "EXCLUDE")
    result.append({"score": "P(EXCLUDE) among native EXCLUDE", "positive_class": "TN",
                   **exclude, "average_precision": None})
    return result
