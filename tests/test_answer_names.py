"""The name-existence check: names an answer writes in backticks are looked up in the index (made-up estate)."""

from __future__ import annotations

import networkx as nx

from eai.answer import checks, names
from eai.answer.confirmed import keep_confirmed
from eai.config import ChecksConfig
from eai.models import Edge, Node


class Graph:
    def __init__(self, nodes, edges=()):
        self.graph = nx.MultiDiGraph()
        for n in nodes:
            self.graph.add_node(n.id, **n.model_dump())
        for e in edges:
            self.graph.add_edge(e.src, e.dst, key=e.type, **e.model_dump())


def _kennel():
    """A boarding-kennel system: two tables with columns, a view, a Java class with two methods, a report page and a
    measure, an endpoint and a template file; plus a table of another system."""
    def node(kind, layer, name, source="kennel", path=""):
        return Node(id=f"{layer}:{kind}:{name}", kind=kind, layer=layer, name=name, source=source, path=path)

    nodes = [node("table", "data", "kennel.public.stays"), node("table", "data", "kennel.public.dogs"),
             *(node("column", "data", f"kennel.public.stays.{c}") for c in ("id", "dog_id", "nights", "checked_in")),
             *(node("column", "data", f"kennel.public.dogs.{c}") for c in ("id", "name", "breed")),
             node("view", "data", "reports.v_long_stays"),
             node("class", "code", "Stay", path="src/main/java/org/kennel/Stay.java"),
             node("method", "code", "Stay.getNights"), node("method", "code", "StayController.checkIn"),
             node("page", "bi", "KennelOps > Occupancy"), node("measure", "bi", "[Total Nights]"),
             node("table", "bi", "Stay Facts"), node("column", "bi", "Stay Facts[nights]"),
             node("endpoint", "code", "POST /stays/{stayId}/checkin"),
             node("template", "code", "templates/stays/stayList.html"),
             node("table", "data", "harbour.dbo.berths", source="harbour")]
    return Graph(nodes, [Edge(src="data:table:kennel.public.stays", dst="data:column:kennel.public.stays.nights",
                              type="contains")])


SCOPE = {"kennel"}


def _unknown(answer, question="How long do dogs stay?", evidence=(), sources=SCOPE):
    return names.unknown_names(answer, question, list(evidence), _kennel(), sources, extra=["kennel"])


def test_names_the_index_has_are_not_reported_in_any_of_their_written_forms():
    answer = ("`kennel.public.stays` and `public.stays` and `stays` hold one row per stay; `stays.nights` and "
              "`kennel.public.stays.dog_id` are columns, and `reports.v_long_stays` reads them [S1]. "
              "`Stay.getNights()` and `StayController.checkIn(Long id)` are in `Stay.java` "
              "(`src/main/java/org/kennel/Stay.java`) [S2]. The `KennelOps > Occupancy` page shows `[Total Nights]` "
              "from `Stay Facts[nights]` and `'Stay Facts'[nights]` [S3]. `POST /stays/{stayId}/checkin` renders "
              "`templates/stays/stayList.html` in the `kennel` system [S4].")
    assert _unknown(answer) == []


def test_made_up_tables_columns_methods_and_measures_are_reported():
    answer = ("The `kennel.public.bookings` table [S1] has `stays.price_per_night` [S1]; `dogs.owner_email` is "
              "unique [S1]. `Stay.getInvoice()` computes it [S2] and `[Average Bill]` sums `Stay Facts[price]` "
              "[S3]. The `KennelOps > Billing` page shows it [S3].")
    assert _unknown(answer) == ["kennel.public.bookings", "stays.price_per_night", "dogs.owner_email",
                                "Stay.getInvoice", "[Average Bill]", "Stay Facts[price]", "KennelOps > Billing"]


def test_a_real_word_elsewhere_in_the_evidence_does_not_hide_a_column_the_table_lacks():
    # "breed" is a real column of dogs, and the excerpt mentions it; stays still has no breed column.
    assert _unknown("`stays.breed` is stored per stay [S1].", evidence=["CREATE TABLE dogs (id int, breed text);"]) == [
        "stays.breed"]
    # an index the schema defines on the table is not a column: known from the excerpt that creates it
    index = "`stays.idx_stays_dog_id` speeds up the join [S1]."
    assert _unknown(index, evidence=["CREATE INDEX idx_stays_dog_id ON stays (dog_id);"]) == []
    assert _unknown(index) == ["stays.idx_stays_dog_id"]  # an index nobody defined is made up


def test_expressions_literals_keywords_and_phrases_are_not_names():
    answer = ("It uses `GROUP BY`, `COUNT(*)`, `SUM`, `nights > 0`, `'2024-01-01'`, `42`, `@NotNull`, `null`, "
              "`true`, `\\d{10}`, `stay.getNights() > 3` and `per-night pricing` [S1].")
    assert _unknown(answer) == []


def test_names_from_the_question_or_the_evidence_and_names_said_to_be_absent_are_not_reported():
    assert _unknown("`loyalty_points` is not a column of stays [S1].") == []
    assert _unknown("There is no `kennel.public.invoices` table in the sources [S1].") == []
    assert _unknown("`grooming_slots` holds the slots [S1].", question="What is in grooming_slots?") == []
    assert _unknown("`VaccinationRecord` is checked first [S1].",
                    evidence=["public class VaccinationRecord { ... }"]) == []
    # code blocks are left to the citation checks: a quoted snippet may name local variables
    assert _unknown("Shown in [S1]:\n\n```java\nInvoice invoice = makeInvoice();\n```\n") == []


def test_names_of_another_system_count_only_when_the_question_is_not_scoped():
    assert _unknown("`harbour.dbo.berths` holds the stays [S1].") == ["harbour.dbo.berths"]
    assert _unknown("`harbour.dbo.berths` holds the stays [S1].", sources=None) == []


def test_the_finding_round_trips_and_removes_only_the_sentences_with_made_up_names():
    problem = names.problem(["Stay.getInvoice", "[Average Bill]"])
    assert names.names_in_problems([problem]) == ["Stay.getInvoice", "[Average Bill]"]
    draft = ("Nights are counted per stay in `stays.nights` [S1]. `Stay.getInvoice()` prices each stay [S2]. "
             "The report shows `[Average Bill]` per dog [S3]. Long stays are listed by `reports.v_long_stays` [S1].")
    text, removed = keep_confirmed(draft, [problem], {"S1", "S2", "S3"})
    assert removed == 2
    assert "getInvoice" not in text and "Average Bill" not in text
    assert "`stays.nights` [S1]" in text and "`reports.v_long_stays` [S1]" in text


def test_unknown_names_fail_the_source_check_even_when_the_reviewer_passed_it():
    cfg = ChecksConfig(quotes=False, numbers=False, links=False, factcheck=False)
    found = checks.run(cfg, "`Stay.getInvoice()` prices each stay [S1].", "q", {"S1": "class Stay {}"}, _kennel(),
                       SCOPE, ["kennel"])
    citations = {"checks": found, "support": {"status": "supported", "problems": []}}
    checks.merge_into_support(citations)
    assert citations["support"]["status"] == "unsupported"
    assert citations["support"]["problems"] == [names.problem(["Stay.getInvoice"])]
    clean = {"checks": checks.run(cfg, "`Stay.getNights()` counts nights [S1].", "q", {"S1": ""}, _kennel(), SCOPE),
             "support": {"status": "supported", "problems": []}}
    checks.merge_into_support(clean)
    assert clean["support"]["status"] == "supported"


def test_a_new_name_the_question_asks_for_is_known_in_any_case_style():
    from eai.answer.names import unknown_names

    class _G:
        graph = __import__("networkx").MultiDiGraph()

    answer = "Rename the Java field to `phoneNumber` and the column to `phone_number`, and add `faxNumber` to the form."
    found = unknown_names(answer, "If I rename owners.telephone to phone_number, what breaks?", [], _G(), None,
                          index=set(), columns={})
    assert found == ["faxNumber"]


def test_a_column_written_with_a_short_sql_alias_is_known_when_the_column_is():
    from eai.answer.names import unknown_names

    class _G:
        graph = __import__("networkx").MultiDiGraph()

    answer = "In the view, `f.refunded_cents` replaces `f.refund_cents`. Also update `f.discount_cents` in the load."
    found = unknown_names(answer, "Rename fact_sales.refund_cents to refunded_cents. What breaks?",
                          ["SELECT SUM(f.gross_cents - f.refund_cents) FROM fact_sales AS f"], _G(), None,
                          index=set(), columns={})
    assert found == ["f.discount_cents"]


def test_names_a_rename_creates_are_known_with_their_table_and_as_java_accessors():
    from eai.answer.names import unknown_names

    class _G:
        graph = __import__("networkx").MultiDiGraph()

    columns = {"fact_sales": {"refund_cents", "order_id"}, "owners": {"telephone", "city"}}
    answer = ("After the change `fact_sales.refunded_cents` holds the refund and `Owner.getRefundedCents()` returns it; "
              "`setRefundedCents()` sets it. Also `fact_sales.refund_total` and `getRefundTotal()` change.")
    found = unknown_names(answer, "If I rename fact_sales.refund_cents to refunded_cents, what breaks?", [], _G(), None,
                          index={"fact_sales", "owner"}, columns=columns)
    assert found == ["fact_sales.refund_total", "getRefundTotal"]
    # without a rename in the question, a column the table lacks is still reported
    assert unknown_names("`owners.phone_number` holds it.", "Which column holds the phone_number?", [], _G(), None,
                         index={"owners"}, columns=columns) == ["owners.phone_number"]
