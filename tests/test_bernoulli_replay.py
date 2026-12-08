from fractions import Fraction

from jev_screening.evaluation import Confusion
from scripts.replay_bernoulli_gpt import archived_decision, recorded_matrix, workbook_scores


def test_workbook_score_with_retained_third_weight_and_strict_disagreement_threshold():
    all_prompts, two_prompts = workbook_scores((7, 5, 8), (1, 1, 0))
    assert all_prompts == Fraction(3, 5)
    assert two_prompts == Fraction(1, 4)
    assert archived_decision(1, 0, 5, 8, two_prompts, Fraction("0.36")) == 0
    assert archived_decision(1, 0, 5, 8, two_prompts, two_prompts) == 1
    assert archived_decision(0, 0, 7, 7, 0, Fraction("0.36")) == 0
    assert archived_decision(0, 0, 7, 6, 0, Fraction("0.36")) == 1
    assert archived_decision(1, 1, 10, 10, 0, Fraction("0.36")) == 1


def test_aggregate_recovery_requires_a_unique_matrix_consistent_with_stored_ratios():
    testnn = (104 / 175, 0.579167, 53 / 104, 17 / 24, 36 / 80,
              36 / 43, 17 / 61, 0.135463977727142)
    assert recorded_matrix(175, testnn) == Confusion(tp=17, tn=36, fp=44, fn=7)
    assert recorded_matrix(175, (*testnn[:-1], 0.22)) is None
    assert recorded_matrix(175, (0.1234, *testnn[1:])) is None


def test_aggregate_recovery_leaves_ambiguous_counts_unavailable():
    # A perfect result could have any split with at least one article from each class.
    assert recorded_matrix(20, (1, 1, 1, 1, 1, 1, 1, 1)) is None
