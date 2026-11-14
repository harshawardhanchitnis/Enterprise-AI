"""Phase 5: the golden set's checker code, tested before any case is written."""

from eai.eval import golden

CASE = {"id": "G999", "split": "dev", "system": "petclinic", "kind": "data", "question": "How many owners live in Madison in 2010?",
        "must_mention": ["Madison", ["George Franklin", "Franklin"]], "numbers": [4], "must_cite": ["db/postgres/data.sql"],
        "refuse": False, "reference": "Four owners live in Madison.", "evidence": ["data.sql:25"]}


def test_a_complete_cited_answer_passes():
    r = golden.check(CASE, {"text": "4 owners live in Madison, among them George Franklin [S1].",
                            "cited_paths": ["src/main/resources/db/postgres/data.sql"],
                            "cited_text": ["Result: [[4]]"]})
    assert r["passed"] and r["facts"] == 1.0 and r["numbers"] == 1.0 and r["cited"] and r["grounded"] == 1.0


def test_missing_facts_wrong_citations_and_ungrounded_numbers_are_caught():
    r = golden.check(CASE, {"text": "Madison has 5 owners [S1].", "cited_paths": ["Owner.java"], "cited_text": ["nothing"]})
    assert not r["passed"] and r["facts"] == 0.5 and r["facts_missed"] == [["George Franklin", "Franklin"]]
    assert r["numbers"] == 0.0 and r["cited"] is False and r["grounded"] == 0.0  # 2010 is in the question: not counted


def test_refusals_are_right_only_when_expected():
    nothing = {"id": "G998", "split": "dev", "system": "petclinic", "kind": "unanswerable", "question": "What did visits cost?",
               "refuse": True, "reference": "Visits have no price.", "must_mention": [], "numbers": []}
    assert golden.check(nothing, {"text": "The database does not record a price for visits."})["passed"]
    assert not golden.check(nothing, {"text": "Each visit cost 40 dollars."})["passed"]
    assert not golden.check(CASE, {"text": "The database does not record owners.", "cited_paths": []})["refusal"]
    assert golden.check(nothing, {"text": "The spec does not define a price for a visit."})["passed"]
    # a negative sentence beside the facts is not a refusal
    r = golden.check(CASE, {"text": "4 owners live in Madison, George Franklin among them; there is no other city "
                                    "column [S1].", "cited_paths": ["db/postgres/data.sql"], "cited_text": ["[[4]]"]})
    assert r["refusal"] and r["passed"]


def test_regex_items_match_whole_words_and_refusals_read_naturally():
    case = {**CASE, "must_mention": [r"re:\bmax\b(?!\s*\()"], "numbers": [], "must_cite": []}
    assert golden.check(case, {"text": "The latest visit was for Max."})["facts"] == 1.0
    assert golden.check(case, {"text": "SELECT MAX(visit_date) gives Samantha."})["facts"] == 0.0
    for text in ("The Pet schema has no breed property.", "I could not find any email column.",
                 "Nothing in the estate links a visit to a vet.", "It cannot be counted from these sources."):
        assert golden.refused(text), text


def test_case_form_is_validated():
    assert golden.validate(CASE) == []
    bad = {"id": "G1", "split": "test", "system": "x", "kind": "poetry", "question": "q", "reference": "r"}
    problems = " ".join(golden.validate(bad))
    assert "split" in problems and "kind" in problems and "needs facts" in problems
