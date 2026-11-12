"""Phase 4: the scoring of signature challenges A (impact) and B (verified data answers), and the frozen cases."""

import json

from eai.eval import data_eval, impact_eval
from eai.graph import GraphStore
from eai.models import Edge, Node


# ------------------------------------------------------------------ B: data answers
def test_result_match_ignores_column_order_names_and_rounding():
    expect = {"columns": ["CustomerName", "sales"], "rows": [["A", 10.5], ["B", 7.25]], "row_count": 2}
    assert data_eval.result_match(expect, ["total", "name"], [[10.4999999, "a"], [7.25, "B"]], ordered=True)
    assert data_eval.result_match(expect, ["name", "total", "extra"], [["B", 7.25, 1], ["A", 10.5, 2]], ordered=False)
    assert not data_eval.result_match(expect, ["name", "total"], [["B", 7.25], ["A", 10.5]], ordered=True)  # order asked
    assert not data_eval.result_match(expect, ["name", "total"], [["A", 10.5]], ordered=False)  # a row missing
    assert not data_eval.result_match(expect, ["name", "total"], [["A", 10.5], ["B", 7.0]], ordered=False)  # wrong value
    # the values must line up row by row, not only column by column
    assert not data_eval.result_match(expect, ["name", "total"], [["A", 7.25], ["B", 10.5]], ordered=False)


def test_answer_hit_reads_numbers_as_people_write_them():
    assert data_eval.answer_hit([663], "Wide World Importers has **663** customers [S2].")
    assert data_eval.answer_hit(["Laszlo Gardenier", 172076.47], "Top: laszlo gardenier with $172,076.47.")
    assert data_eval.answer_hit([22768352.25], "Profit in 2013 was about $22.8 million.")
    assert not data_eval.answer_hit([22768352.25], "Profit in 2013 was about $21 million.")
    assert not data_eval.answer_hit([663], "There are 662 customers.")


def test_traced_counts_numbers_missing_from_the_results():
    results = [[["2016-01", 1944], ["2016-02", 1706]]]
    share, untraced = data_eval.traced("1. January 2016: 1,944 orders\n2. February: 1706 orders [S3]",
                                       "How many orders in each month of 2016?", results)
    assert share == 1.0 and untraced == []  # list numbers, the year asked about and the [S3] handle do not count
    share, untraced = data_eval.traced("January had 1944 orders and March 2,000.", "Orders per month?", results)
    assert share == 0.5 and untraced == [2000.0]


def test_refusal_needs_the_answer_to_say_the_data_is_not_there():
    assert data_eval.refused("The database does not record customer satisfaction.", None)
    assert data_eval.refused("", "unanswerable")
    assert not data_eval.refused("The average satisfaction is 4.2.", None)


# ------------------------------------------------------------------ A: impact
def _graph(tmp_path):
    g = GraphStore(f"sqlite:///{(tmp_path / 'g.db').as_posix()}")
    nodes = [Node(id=i, kind=k, layer=i.split(":")[0], name=i.split(":")[-1], source="s") for i, k in [
        ("data:table:t", "table"), ("data:column:t.c", "column"), ("data:view:v", "view"), ("data:column:v.c", "column"),
        ("bi:table:M/T", "table"), ("bi:column:M/T.c", "column"), ("bi:measure:M/T.x", "measure"),
        ("code:field:A.c", "field"), ("code:method:A.getC", "method"), ("data:view:w", "view")]]
    edges = [Edge(src=s, dst=d, type=t) for s, d, t in [
        ("data:table:t", "data:column:t.c", "contains"), ("data:view:v", "data:column:v.c", "contains"),
        ("bi:table:M/T", "bi:column:M/T.c", "contains"), ("data:column:v.c", "data:column:t.c", "reads")]]
    g.replace_all(nodes, edges)
    return g


def test_impact_scoring_counts_objects_and_leaves_may_out_of_precision(tmp_path):
    g = _graph(tmp_path)
    case = {"id": "X", "system": "s", "start": "data:column:t.c",
            "must": [{"ref": "data:view:v"}, {"ref": "bi:table:M/T"}, {"ref": "code:template:x.html"}],
            "may": [{"ref": "code:method:A.getC"}], "must_not": [{"ref": "data:view:w"}]}
    items = [{"id": "data:column:v.c", "confidence": "verified"},  # a column counts as its view
             {"id": "data:view:v", "confidence": "possible"},
             {"id": "bi:column:M/T.c", "confidence": "possible"},  # a Power BI column counts as its table
             {"id": "code:method:A.getC", "confidence": "verified"},  # may: neither reward nor penalty
             {"id": "data:view:w", "confidence": "possible"},  # must_not: a false positive
             {"id": "data:table:t", "confidence": "verified"}]  # the changed column's own table: not scored
    r = impact_eval.score_case(case, items, g)
    assert r["all"]["found"] == 2 and r["all"]["recall"] == round(2 / 3, 3)
    assert r["all"]["false_positives"] == 1 and r["all"]["precision"] == round(2 / 3, 3)
    assert r["all"]["must_not_reported"] == ["data:view:w"]
    assert r["missed"] == ["code:template:x.html"]
    assert r["verified"]["found"] == 1 and r["verified"]["false_positives"] == 0  # only v.c was verified
    assert r["by_layer"] == {"code": {"must": 1, "found": 0}, "data": {"must": 1, "found": 1}, "bi": {"must": 1, "found": 1}}


# ------------------------------------------------------------------ the frozen cases
def test_the_ground_truth_files_are_well_formed():
    a = impact_eval.load_cases()
    assert len(a) >= 8 and len({c["id"] for c in a}) == len(a)
    for c in a:
        refs = [x["ref"].lower() for lvl in ("must", "may", "must_not") for x in c.get(lvl, [])]
        assert c["must"] and len(refs) == len(set(refs)), c["id"]  # no object on two levels
        assert c["start"].lower() not in refs
    b = data_eval.load_cases()
    assert len(b) >= 16 and len({c["id"] for c in b}) == len(b)
    for c in b:
        if c.get("unanswerable"):
            assert "expect" not in c and c.get("why")
        else:
            assert c["expect"]["rows"] and c["answer_values"] and c["sql"].lstrip().upper().startswith("SELECT")
    assert {c["system"] for c in b} == {"petclinic", "wideworldimporters"}
    json.dumps(b)  # plain JSON only
