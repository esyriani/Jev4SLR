import json
from fractions import Fraction
from types import SimpleNamespace

import pytest

from jev_screening import reference_snapshots, screening
from scripts.compare_trustse import verify_request
from scripts.trustse_comparative_reports import at_exclusion_target, at_fn_budget, dominates


def test_benchmark_preflight_requires_exact_frozen_request_and_article_only_state():
    article = reference_snapshots.Article("local-id", "Title", "Abstract", "Local BibTeX", "Included", "Included")
    instructions = "Decide from the title and abstract."
    model = "typesafe/jev-1.14"
    payload = screening.build_request(title=article.title, abstract=article.abstract, instructions=instructions,
                                      primitive="choice", model=model, choice_options=4)
    expected = {"model": model, "primitive": "choice",
                "native_outcomes": [{"identifier": name, "description": text}
                                    for name, text in screening.choice_criteria(4).items()]}
    verify_request(json.dumps(payload), expected, article, instructions)

    question = payload["questions"]["screening"]
    question["criteria"] = dict(reversed(list(question["criteria"].items())))
    with pytest.raises(ValueError, match="frozen protocol"):
        verify_request(json.dumps(payload), expected, article, instructions)
    question["criteria"] = screening.choice_criteria(4)
    payload["state"]["reference_decision"] = "INCLUDE"
    with pytest.raises(ValueError, match="article-only state"):
        verify_request(json.dumps(payload), expected, article, instructions)


def test_historical_targets_prefer_work_or_evidence_as_defined_and_require_strict_dominance():
    def row(exclusions, fn, threshold):
        return SimpleNamespace(excluded=range(exclusions),
                               point=SimpleNamespace(matrix=SimpleNamespace(fn=fn),
                                                     threshold=Fraction(threshold) if threshold else None))

    retain = row(0, 0, None)
    safe = row(2, 0, "9/10")
    five = row(5, 1, "7/10")
    six = row(6, 2, "4/10")
    observed = [retain, safe, five, six]
    assert at_fn_budget(observed, 0) is safe
    assert at_fn_budget(observed, 1) is five
    assert at_exclusion_target(observed, 4) is five
    assert at_exclusion_target(observed, 7) is None
    assert dominates(5, 1, 4, 1)
    assert dominates(5, 1, 5, 2)
    assert not dominates(5, 1, 5, 1)
    assert not dominates(5, 2, 4, 1)
