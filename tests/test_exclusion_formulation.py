import hashlib
import json
from dataclasses import replace
from fractions import Fraction

import pytest

from jev_screening import evaluation_reports as reports, exclusion_formulation as formulation, experiment_db as store, experiments
from jev_screening.cli import main
from scripts.prefilter_operating_points import best_observed, no_prefiltering, nondominated, observed_points


@pytest.mark.parametrize("prompt", list(formulation.PARENT_PROMPTS))
@pytest.mark.parametrize("newline", ["\n", "\r\n"])
def test_transformation_preserves_the_persona_and_intermediate_steps(prompt, newline):
    before = "Preserve this exact domain description." + newline * 2
    between = newline.join(("", "Be lenient.", "1. Topic.", "2. RQs.", "3. Eligibility.", ""))
    parent = before + formulation.PARENT_TASKS[prompt] + between + newline.join(
        ("4. Make a decision: ", *formulation.PARENT_FINAL[prompt]))
    revised = formulation.transform(parent, prompt)
    assert revised.startswith(before + newline.join(formulation.TASK) + between + "4. Make a decision:")
    assert all(f"- {label}: {text}" in revised for label, text in formulation.DEFINITIONS[prompt].items())
    with pytest.raises(ValueError, match="registered parent differs"):
        formulation.transform(parent + "Unexpected extra eligibility rule.", prompt)


@pytest.fixture(params=[("COT", formulation.BINARY_PROMPT, 2), ("COT-4WAY", formulation.FOUR_WAY_PROMPT, 4)])
def paired_formulation(request, research_database, tmp_path):
    old, new, options = request.param
    parent = tmp_path / "parent.txt"
    variant = tmp_path / "variant.txt"
    text = "\n".join(("Persona and domain.", formulation.PARENT_TASKS[new], "Be lenient.",
                      "1. Topic.", "2. Questions.", "3. Eligibility.", "4. Make a decision: ", *formulation.PARENT_FINAL[new]))
    parent.write_bytes(text.encode())
    variant.write_bytes(formulation.transform(text, new).encode())
    with store.open_database(research_database) as db:
        db.execute("INSERT INTO Dataset VALUES ('trust', 'TRUSTSE')")
        db.execute("INSERT INTO Articles VALUES ('A1', 'trust', 'Title', 'Abstract', 'Included', 'Included')")
        with store.transaction(db):
            store.register_sample(db, "shared", [("A1", "INCLUDE")],
                                  {"dataset": "TRUSTSE", "stratify_by": "screening", "actual_size": 1})
        store.register_prompt(db, "TRUSTSE", old, parent, parent)
        selected_hash = store.register_prompt(db, "TRUSTSE", new, parent, variant)
        record = store.read_prompt(db, "trust", new)
        assert selected_hash == hashlib.sha256(variant.read_bytes()).hexdigest()
        assert record["original_sha256"] == hashlib.sha256(parent.read_bytes()).hexdigest()
        settings = experiments.Config("parent", "TRUSTSE", "shared", old, primitive="choice",
                                      backend="mock", choice_options=options)
        for config in (settings, replace(settings, name="variant", prompt=new)):
            assert experiments.execute(db, research_database, config) == 0
        a, b = (reports.evaluate(db, name, include_requests=True) for name in ("parent", "variant"))
    return a, b, research_database


def test_decision_formulation_compares_only_the_exact_treatment(paired_formulation, tmp_path):
    before, after, database = paired_formulation
    comparison = reports.compare(before, after, decision_formulation=True)
    assert "Native Choice descriptions" in comparison.prompt_diff
    assert comparison.articles[0]["comparison_mode"] == "decision_formulation"
    a, b = (json.loads(item.evidence.requests["A1"]) for item in (before, after))
    assert a["state"] == b["state"] == {"title": "Title", "abstract": "Abstract"}
    assert list(a["questions"]) == list(b["questions"]) == ["screening"]
    old, new = (item["questions"]["screening"]["criteria"] for item in (a, b))
    assert tuple(old) == tuple(new) and old != new
    with pytest.raises(ValueError, match="matching prompt"):
        reports.compare(before, after)
    with pytest.raises(ValueError, match="beyond instructions"):
        reports.compare(before, after, prompt_comparison=True)
    output = tmp_path / "comparison"
    assert main(["compare", "--database", str(database), "--experiments", "parent", "variant",
                 "--decision-formulation-comparison", "--output", str(output)]) == 0
    assert (output / "prompt-diff.txt").exists() and (output / "paired.csv").exists()


@pytest.mark.parametrize("change,pattern", [("order", "criteria or ordering"), ("state", "beyond the authorized")])
def test_formulation_rejects_unintended_differences(paired_formulation, change, pattern):
    before, after, _ = paired_formulation
    payload = json.loads(after.evidence.requests["A1"])
    if change == "order":
        q = payload["questions"]["screening"]
        q["criteria"] = dict(reversed(tuple(q["criteria"].items())))
    else:
        payload["state"]["reference"] = "INCLUDE"
    mutated = replace(after, evidence=replace(after.evidence, requests={"A1": json.dumps(payload).encode()}))
    with pytest.raises(ValueError, match=pattern):
        reports.compare(before, mutated, decision_formulation=True)


def article(key, ref, decision, p):
    probabilities = dict(zip(("include", "exclude", "maybe_include", "maybe_exclude"), p))
    return {"article_id": key, "reference_decision": ref, "screening_decision": decision, "choice_options": 4,
            "evaluation_status": "evaluated", **{f"probability_{k}": v for k, v in probabilities.items()}}


def test_exact_operating_points_keep_tied_articles_and_maximum_confidence():
    rows = [
        article("A", "INCLUDE", "EXCLUDE", (".1", ".60", ".15", ".15")),
        article("B", "EXCLUDE", "EXCLUDE", (".1", ".60", ".15", ".15")),
        article("C", "EXCLUDE", "EXCLUDE", ("0", "1", "0", "0")),
        article("D", "INCLUDE", "UK", ("0", "0", "1", "0")),
        article("E", "EXCLUDE", "EXCLUDE", (".2", ".40", ".2", ".2")),
    ]
    points = observed_points(rows)
    assert [point.threshold for point in points] == [0, Fraction(7, 15), 1]
    assert points[1].excluded == {"A", "B", "C"}
    assert points[2].excluded == {"C"}
    assert nondominated(points) == [points[0], points[2]]
    assert best_observed(points, 0) == points[2]
    assert best_observed(points, 1) == points[0]
    assert best_observed(points[:2], 0) is None
    reference = no_prefiltering(rows)
    assert reference.threshold is None and reference.matrix.uk == 5 and reference.metrics()["work_saved"] == 0
