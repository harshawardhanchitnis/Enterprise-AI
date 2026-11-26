"""Steps 2-8 of the made-up-claims plan: quotes, numbers, links, the fact-check model, abstaining and two samples
(made-up kennel estate; no model downloads)."""

from __future__ import annotations

from types import SimpleNamespace

import networkx as nx

from eai.answer import checks, claims, factcheck
from eai.answer.confirmed import keep_confirmed
from eai.answer.service import abstain_message
from eai.config import ChecksConfig
from eai.models import Edge, Node, Passage


class Graph:
    def __init__(self, nodes, edges=()):
        self.graph = nx.MultiDiGraph()
        for n in nodes:
            self.graph.add_node(n.id, **n.model_dump())
        for e in edges:
            self.graph.add_edge(e.src, e.dst, key=e.type, **e.model_dump())


def _kennel():
    def node(kind, name):
        return Node(id=f"data:{kind}:{name}", kind=kind, layer="data", name=name, source="kennel")

    nodes = [node("table", "kennel.stays"), node("table", "kennel.dogs"), node("view", "reports.v_long_stays"),
             node("table", "kennel.invoices"), node("table", "staging.stay_feed")]
    edges = [Edge(src="data:view:reports.v_long_stays", dst="data:table:kennel.stays", type="reads")]
    return Graph(nodes, edges)


EXCERPTS = {"S1": "CREATE TABLE kennel.stays (id int, dog_id int, nights int); -- one row per stay, 4 nights max",
            "S2": "CREATE VIEW reports.v_long_stays AS SELECT * FROM kennel.stays WHERE nights > 3;"}


# ------------------------------------------------------------------ step 2: quotes
def test_hidden_quotes_are_checked_against_their_excerpt_and_never_shown():
    answer = ('`kennel.stays` holds one row per stay [S1]<!-- S1: "one row per stay" -->. '
              'Long stays are over three nights [S2]<!-- S2: "WHERE nights > 3" -->. '
              'Each stay is billed per night [S1]<!-- S1: "billed per night at the daily rate" -->.')
    found = claims.check_quotes(answer, EXCERPTS)
    assert found["given"] == 3
    assert [(f["handle"], f["quote"]) for f in found["failed"]] == [("S1", "billed per night at the daily rate")]
    assert "billed per night" in found["failed"][0]["sentence"] and "<!--" not in found["failed"][0]["sentence"]
    shown = claims.strip_quotes(answer)
    assert "<!--" not in shown and shown.count("[S1]") == 2
    # a quote naming a handle that was never supplied fails; copying slips (case, spaces, a dropped word) pass
    assert claims.check_quotes('x [S9]<!-- S9: "one row per stay" -->.', EXCERPTS)["failed"]
    assert not claims.check_quotes('x [S1]<!-- S1: "ONE ROW  per stay, 4 nights" -->.', EXCERPTS)["failed"]
    # a note cut off by the output limit is removed too
    assert claims.strip_quotes('Done [S1]<!-- S1: "one row') == "Done [S1]"


def test_a_failed_quote_removes_its_sentence_in_the_agent_answer():
    draft = ('`kennel.stays` holds one row per stay [S1]<!-- S1: "one row per stay" -->. '
             'Each stay is billed per night [S1]<!-- S1: "billed per night at the daily rate" -->.')
    found = claims.check_quotes(draft, EXCERPTS)
    text, removed = keep_confirmed(draft, [claims.quote_problem(found["failed"])], {"S1", "S2"})
    assert removed == 1 and "billed" not in text and "one row per stay [S1]" in text and "<!--" not in text


# ------------------------------------------------------------------ step 3: numbers
def test_every_number_must_be_in_the_question_or_the_evidence():
    answer = ("The table has 4 columns [S1]. A stay lasts at most 4 nights [S1], and 37 dogs stayed in 2025 [S1].\n"
              "1. Open `kennel_v2.sql` [S1].\n```sql\nSELECT 9999 FROM kennel.stays\n```")
    assert claims.untraced_numbers(answer, "How long do stays last?", list(EXCERPTS.values())) == [37, 2025]
    assert claims.untraced_numbers(answer, "Did 37 dogs stay in 2025?", list(EXCERPTS.values())) == []
    problem = claims.number_problem([37.0, 2025.0])
    assert claims.numbers_in_problems([problem]) == [37.0, 2025.0]
    text, removed = keep_confirmed("Stays are logged per dog [S1]. Last year 37 dogs stayed here [S1].", [problem],
                                   {"S1"})
    assert removed == 1 and "37" not in text


# ------------------------------------------------------------------ step 4: links
def test_a_link_between_graph_objects_needs_a_path_or_a_load_statement():
    graph = _kennel()
    answer = ("`reports.v_long_stays` reads `kennel.stays` [S2]. `kennel.invoices` is loaded from `kennel.dogs` [S1]. "
              "`staging.stay_feed` loads `kennel.stays` [S1]. `kennel.invoices` may read `kennel.stays` [S1].")
    assert claims.unconfirmed_links(answer, graph, {"kennel"}) == ["kennel.invoices -> kennel.dogs",
                                                                     "staging.stay_feed -> kennel.stays"]
    # a load statement that reads one table to fill the other confirms the link
    lineage = {"kennel.stays": {"staging.stay_feed"}}
    assert claims.unconfirmed_links(answer, graph, {"kennel"}, lineage) == ["kennel.invoices -> kennel.dogs"]
    problem = claims.link_problem(["kennel.invoices -> kennel.dogs"])
    text, removed = keep_confirmed("`kennel.invoices` is loaded from `kennel.dogs` [S1].", [problem], {"S1"})
    assert removed == 0 and "does not confirm this link" in text and text.index("confirm") < text.index("[S1]")


# ------------------------------------------------------------------ step 5: the local fact-check model
class FakeChecker:
    """Contradiction when the sentence says 'daily', entailment otherwise."""
    name = "fake-nli"

    def judge(self, sentence, excerpts):
        return (0.1, 0.97) if "daily" in sentence else (0.9, 0.02)


def test_sentences_their_excerpts_contradict_are_reported_and_removed(monkeypatch):
    answer = ("The stays table holds one row for every single stay [S1].\n"
              "- The long stays view is refreshed daily by a scheduled job [S2].\n"
              "Short [S1].")
    assert factcheck.contradicted(FakeChecker(), answer, EXCERPTS) == [
        "The long stays view is refreshed daily by a scheduled job."]
    monkeypatch.setattr(factcheck, "load", lambda folder: FakeChecker())
    # by default its findings are notes: shown, but the answer is not failed or cut on its word alone
    advisory = checks.run(ChecksConfig(), answer, "q", EXCERPTS, _kennel(), {"kennel"}, slow=True)
    assert not advisory["serious"] and advisory["notes"][0].startswith(factcheck.PROBLEM) and not advisory["problems"]
    found = checks.run(ChecksConfig(factcheck_serious=True), answer, "q", EXCERPTS, _kennel(), {"kennel"}, slow=True)
    assert found["serious"] and "fake-nli" in found["ran"] and found["contradicted"]
    text, removed = keep_confirmed(answer, found["problems"], {"S1", "S2"})
    assert removed == 1 and "daily" not in text and "every single stay" in text


def test_without_the_model_files_the_fact_check_is_skipped(tmp_path):
    assert factcheck.load(tmp_path) is None
    found = checks.run(ChecksConfig(factcheck_dir=tmp_path), "The stays table holds one row per stay [S1].", "q",
                       EXCERPTS, _kennel(), {"kennel"}, slow=True)
    assert found["contradicted"] == [] and not any("nli" in r for r in found["ran"])


# ------------------------------------------------------------------ the checks together
def test_serious_findings_fail_the_source_check_and_advisory_ones_do_not():
    citations = {"checks": checks.run(ChecksConfig(factcheck=False), "`kennel.stays` holds 37 stays [S1].", "q",
                                      EXCERPTS, _kennel(), {"kennel"}),
                 "support": {"status": "supported", "problems": []}}
    checks.merge_into_support(citations)
    assert citations["support"]["status"] == "unsupported"
    assert citations["support"]["problems"][0].startswith(claims.NUMBER_PROBLEM)
    advisory = {"checks": checks.run(ChecksConfig(factcheck=False),
                                     "`kennel.invoices` is loaded from `kennel.dogs` [S1].", "q", EXCERPTS, _kennel(),
                                     {"kennel"}),
                "support": {"status": "supported", "problems": []}}
    checks.merge_into_support(advisory)
    assert advisory["support"]["status"] == "supported" and advisory["support"]["problems"][0].startswith(
        claims.LINK_PROBLEM)
    off = ChecksConfig(names=False, quotes=False, numbers=False, links=False, factcheck=False)
    none = checks.run(off, "`made.up` holds 37 [S1].", "q", EXCERPTS, _kennel(), {"kennel"})
    assert none["problems"] == [] and none["notes"] == []
    assert checks.made_up_claims(citations["checks"]) == 1


def test_eai_checks_off_turns_every_check_off(monkeypatch):
    from eai.config import _checks

    monkeypatch.setenv("EAI_CHECKS", "off")
    cfg = _checks({"abstain_below": 0.2}, __import__("pathlib").Path("data"))
    assert not cfg.any() and cfg.abstain_below is None


# ------------------------------------------------------------------ step 6: abstain
def test_weak_retrieval_abstains_unless_the_question_names_an_indexed_object():
    p = Passage(id="p1", source="kennel", path="docs/readme.md", layer="doc", language="md", kind="doc",
                symbol="Kennel readme", start_line=1, end_line=9, text="About the kennel")
    cfg = SimpleNamespace(abstain_below=0.05)
    weak = SimpleNamespace(best_rerank=0.01)
    message = abstain_message(cfg, weak, {}, {"S1": p})
    assert message.startswith("The indexed sources don't show this") and "`Kennel readme`" in message and "[S1]" in message
    assert abstain_message(cfg, weak, {"matched_candidates": [{"symbol": "kennel.stays"}]}, {"S1": p}) is None
    assert abstain_message(cfg, SimpleNamespace(best_rerank=0.4), {}, {"S1": p}) is None
    assert abstain_message(SimpleNamespace(abstain_below=None), weak, {}, {"S1": p}) is None


# ------------------------------------------------------------------ step 8: two samples
def test_claims_a_second_sample_does_not_repeat_are_listed():
    first = "`kennel.stays` holds 37 stays and `kennel.bookings` holds 120 [S1]."
    second = "`kennel.stays` holds 37 stays [S1]."
    assert claims.unstable_claims(first, second) == ["`kennel.bookings`", "120"]
    assert claims.unstable_claims(second, first) == []
    found = checks.empty()
    checks.add_unstable(found, ["`kennel.bookings`"])
    assert not found["serious"] and found["notes"][0].startswith(claims.UNSTABLE_PROBLEM)


# ------------------------------------------------------------------ the heat guard for long local runs
def test_the_heat_guard_waits_for_the_gpu_to_cool_and_pauses_between_batches():
    from eai.eval.heat import HeatGuard

    temps = iter([60, 86, 80, 74, 60, 60])
    slept = []
    guard = HeatGuard(batch=2, pause_minutes=1, poll_seconds=5)
    guard.read = lambda: next(temps)
    guard.sleep = slept.append
    guard.before_case()  # 60 °C: straight on
    guard.before_case()  # 86 °C: waits (80, then 74)
    guard.before_case()  # two done: a one-minute batch pause, then 60 °C
    assert slept == [5, 5, 60] and [w["why"] for w in guard.waits] == ["GPU hot", "batch pause"]


# ------------------------------------------------------------------ step 7: retrieval for change-impact questions
def test_change_impact_questions_are_recognised_as_traces():
    from eai.retrieval.discovery import _CHANGE

    assert _CHANGE.search("We plan to rename the nights column on kennel.stays. What would stop working?")
    assert _CHANGE.search("If we delete the Stay Facts table from the model, what breaks?")
    assert _CHANGE.search("What would break if the view went away?")
    assert not _CHANGE.search("Remove duplicates from the dogs list")
    assert not _CHANGE.search("Which reports use the long stays view?")


def test_quotes_copied_with_escaped_line_breaks_or_backslashes_still_match():
    excerpt = {"S1": "columns:\n- nights: INT\n- dog_id: INT\nCHECK (code LIKE '\\d{4}')"}
    escaped = r'x [S1]<!-- S1: "- nights: INT\n- dog_id: INT" -->.'  # a literal backslash-n, as models write it
    multiline = 'x [S1]<!-- S1: "- nights: INT\n- dog_id: INT" -->.'  # a real line break inside the quote
    doubled = r"""x [S1]<!-- S1: "CHECK (code LIKE '\\d{4}')" -->."""  # the backslash doubled while copying
    for ok in (escaped, multiline, doubled):
        found = claims.check_quotes(ok, excerpt)
        assert found["given"] == 1 and not found["failed"], ok
    changed = claims.check_quotes(r'x [S1]<!-- S1: "- nights: BIGINT\n- dog_id: BIGINT" -->.', excerpt)
    assert changed["given"] == 1 and changed["failed"]


