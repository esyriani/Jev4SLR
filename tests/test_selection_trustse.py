import json

import pytest

from jev_screening import screening
from scripts.selection_trustse import FINAL_QUESTION, FOUR_WAY_START, adapt_selection, verify_selection_request
from scripts.trustse_selection_reports import budget_dominance


def test_selection_adapts_only_the_four_way_response_section():
    prefix = "Retain uncertain articles and exclude if any criterion is true.\n\n"
    original = prefix + FINAL_QUESTION
    native_response = FOUR_WAY_START + "- INCLUDE\n- MAYBE_INCLUDE\n- MAYBE_EXCLUDE\n- EXCLUDE\n"
    assert adapt_selection(original, "Original procedural criteria.\n\n" + native_response) == (
        original, prefix + native_response)
    with pytest.raises(ValueError, match="archived source"):
        adapt_selection(original.replace("above", "other"), "COT\n" + native_response)


def test_selection_dry_run_controls_request_fields_and_native_order():
    common = dict(title="Example", abstract="An abstract", primitive="choice", model="typesafe/jev-1.14",
                  choice_options=4)
    left = screening.build_request(**common, instructions="Procedural instructions.")
    right = screening.build_request(**common, instructions="Explicit conditions.")
    verify_selection_request(json.dumps(left), json.dumps(right), "Procedural instructions.", "Explicit conditions.")
    criteria = right["questions"]["screening"]["criteria"]
    right["questions"]["screening"]["criteria"] = dict(reversed(tuple(criteria.items())))
    with pytest.raises(ValueError, match="beyond its instructions"):
        verify_selection_request(json.dumps(left), json.dumps(right), "Procedural instructions.", "Explicit conditions.")
    right["state"]["reference_decision"] = "INCLUDE"
    with pytest.raises(ValueError, match="reviewed screening interface"):
        verify_selection_request(json.dumps(left), json.dumps(right), "Procedural instructions.", "Explicit conditions.")


def test_budget_dominance_uses_retain_all_for_infeasible_gates_and_keeps_ties():
    rows = []
    for config, points in (("A", (0, 4)), ("B", (None, 3)), ("C", (0, 4)), ("D", (1, 1))):
        rows.extend({"configuration": config, "maximum_FN": cap, "feasible": count is not None,
                     "TN": count, "FN": 0} for cap, count in enumerate(points))
    assert budget_dominance(rows) == [
        {"dominated": "B", "dominates": "A", "strictly_better_FN_budgets": "1"},
        {"dominated": "B", "dominates": "C", "strictly_better_FN_budgets": "1"},
    ]
