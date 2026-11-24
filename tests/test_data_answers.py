"""Phase 4, signature challenge B: the verified data-answer service, with a scripted model (no network)."""

import asyncio
import json
import sqlite3
from dataclasses import replace

import pytest

from eai.config import SandboxConfig
from eai.data_answers import DataAnswerService, link_schema, untraced_numbers
from eai.eval.data_eval import refused
from eai.llm.client import LLMUnavailable
from eai.sandbox import SandboxDB


class ScriptedLLM:
    """Replies in order; a reply that is an exception is raised instead."""

    def __init__(self, replies):
        self.replies, self.seen, self.last_call = list(replies), [], {}

    async def complete(self, messages, temperature, max_tokens):
        self.seen.append(messages)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        self.last_call = {"served_by": "test:free", "cost_reported": 0}
        return reply


@pytest.fixture
def shop(mini_settings, tmp_path):
    db = tmp_path / "shop.db"
    conn = sqlite3.connect(db)
    conn.execute("CREATE TABLE Customers (CustomerID INTEGER, CustomerName TEXT, City TEXT)")
    conn.execute("CREATE TABLE Orders (OrderID INTEGER, CustomerID INTEGER, OrderDate TEXT, Total REAL)")
    conn.executemany("INSERT INTO Customers VALUES (?, ?, ?)", [(1, "Ada", "Paris"), (2, "Bo", "Oslo"), (3, "Cy", "Paris")])
    conn.executemany("INSERT INTO Orders VALUES (?, ?, ?, ?)", [(1, 1, "2015-02-01", 100.5), (2, 1, "2015-03-01", 20.0),
                                                                 (3, 2, "2016-01-05", 7.25)])
    conn.commit()
    conn.close()
    box = SandboxConfig(database=db, system="shop", dialect="tsql", max_rows=50, timeout_ms=2000)
    return replace(mini_settings, sandbox=box, extra_sandboxes=[])


def ask(settings, replies, question="How much did each customer order in 2015?"):
    llm = ScriptedLLM(replies)
    return asyncio.run(DataAnswerService(settings, llm).ask(question, "shop")), llm


SQL_2015 = ("SELECT c.CustomerName, ROUND(SUM(o.Total), 2) AS total FROM Orders o JOIN Customers c "
            "ON c.CustomerID = o.CustomerID WHERE o.OrderDate >= '2015-01-01' AND o.OrderDate < '2016-01-01' "
            "GROUP BY c.CustomerName")


def test_a_question_becomes_one_checked_select_and_a_traced_answer(shop):
    a, llm = ask(shop, [json.dumps({"answerable": True, "sql": SQL_2015, "reason": "sums 2015 orders"}),
                        "Ada ordered 120.50 in 2015 [Q1]."])
    assert a.status == "verified" and a.rows == [["Ada", 120.5]] and a.sql == SQL_2015
    assert "Customers" in a.schema_tables and len(a.calls) == 2 and a.calls[0]["served_by"] == "test:free"
    assert "Result [Q1]" in llm.seen[1][1]["content"]  # the writer sees the result, cited as Q1


def test_a_refused_query_goes_back_to_the_model_with_the_error(shop):
    a, llm = ask(shop, [json.dumps({"answerable": True, "sql": "SELECT * FROM Payments"}),
                        json.dumps({"answerable": True, "sql": SQL_2015}), "Ada: 120.5 [Q1]."])
    assert [x["ok"] for x in a.attempts] == [False, True] and a.attempts[0]["code"] == "not_found"
    assert "did not run it (not_found)" in llm.seen[1][-1]["content"]
    assert a.status == "verified"


def test_writes_are_never_run(shop):
    before = shop.sandbox.database.read_bytes()
    a, _ = ask(shop, [json.dumps({"answerable": True, "sql": "DELETE FROM Orders"})] * 3)
    assert a.status == "error" and all(not x["ok"] and x["code"] == "unsafe_sql" for x in a.attempts)
    assert shop.sandbox.database.read_bytes() == before


def test_an_answer_with_a_number_the_result_lacks_is_not_verified(shop):
    a, llm = ask(shop, [json.dumps({"answerable": True, "sql": SQL_2015}),
                        "Ada ordered 120.5, which is 94% of all 2015 orders [Q1].",  # 94 is not in the result
                        "Ada ordered 120.5, about 94% of the total [Q1]."])
    assert a.status == "not_verified" and a.untraced == [94.0]
    assert "not in the result: 94" in llm.seen[2][-1]["content"]


def test_a_revised_answer_that_drops_the_made_up_number_is_verified(shop):
    a, _ = ask(shop, [json.dumps({"answerable": True, "sql": SQL_2015}), "Ada: 120.5, 94% of the total [Q1].",
                      "Ada ordered 120.5 in 2015 [Q1]."])
    assert a.status == "verified" and a.untraced == []


def test_data_the_database_does_not_hold_is_refused(shop):
    a, _ = ask(shop, [json.dumps({"answerable": False, "sql": "", "reason": "no table records satisfaction"})],
               "What is each customer's satisfaction score?")
    assert a.status == "unanswerable" and a.sql == "" and "does not record" in a.text
    assert refused(a.text, a.status)


def test_an_empty_answer_is_asked_for_again_then_written_by_code(shop):
    a, llm = ask(shop, [json.dumps({"answerable": True, "sql": SQL_2015}), "", ""])
    assert a.status == "verified" and a.how == "rules (no answer text)" and "CustomerName: Ada" in a.text
    assert "reply was empty" in llm.seen[2][-1]["content"]
    a, _ = ask(shop, [json.dumps({"answerable": True, "sql": SQL_2015}), "", "Ada ordered 120.5 in 2015 [Q1]."])
    assert a.status == "verified" and a.how == "model"


def test_without_a_model_for_the_answer_code_writes_it_from_the_result(shop):
    a, _ = ask(shop, [json.dumps({"answerable": True, "sql": SQL_2015}), LLMUnavailable("all free models busy")])
    assert a.status == "verified" and a.how == "rules" and "CustomerName: Ada" in a.text


def test_a_query_refused_by_a_hook_is_not_retried(shop):
    from eai.sandbox import SandboxError

    for code in ("needs_data_role", "budget_exhausted", "not_permitted", "approval_required", "unavailable",
                 "unknown_system", "ambiguous_system"):
        async def refused(sql, system, code=code):
            raise SandboxError(code, f"refused: {code}")

        llm = ScriptedLLM([json.dumps({"answerable": True, "sql": SQL_2015})])
        a = asyncio.run(DataAnswerService(shop, llm).ask("How much did each customer order in 2015?", "shop",
                                                         run_sql=refused))
        assert a.status == "error" and a.refused == code and len(a.attempts) == 1 and len(a.calls) == 1, code


def test_queries_go_to_the_database_whose_schema_the_model_saw(shop):
    from eai.sandbox import SandboxDB

    asked = []

    async def run_sql(sql, system):
        asked.append(system)
        return SandboxDB(shop.sandbox.database, dialect="tsql").select(sql)

    llm = ScriptedLLM([json.dumps({"answerable": True, "sql": SQL_2015}), "Ada ordered 120.5 [Q1]."])
    a = asyncio.run(DataAnswerService(shop, llm).ask("How much did each customer order in 2015?", run_sql=run_sql))
    assert a.status == "verified" and asked == ["shop"] == [a.system]
    assert "e.g." not in llm.seen[0][1]["content"]  # with a caller's runner, no sample rows reach the model


def test_a_database_the_question_names_is_picked_over_table_name_overlap(shop, tmp_path):
    crm = tmp_path / "crm.db"
    conn = sqlite3.connect(crm)
    for table in ("src_customer", "dw_dim_customer", "src_customer_contact"):  # more "customer" tables than shop
        conn.execute(f"CREATE TABLE {table} (id INTEGER)")
    conn.commit()
    conn.close()
    settings = replace(shop, extra_sandboxes=[replace(shop.sandbox, database=crm, system="crmdemo")])
    service = DataAnswerService(settings, ScriptedLLM([]))
    assert service.pick_system("How many customers are there?", None) == "crmdemo"  # overlap alone
    assert service.pick_system("How many customers does Shop have?", None) == "shop"  # the name wins
    assert service.pick_system("How many customers does CRM Demo have?", None) == "crmdemo"  # spaces ignored
    assert service.pick_system("How many customers does Shop have?", None, ["crmdemo"]) == "crmdemo"  # scope rules


def test_no_sample_database_is_a_clear_error(shop, tmp_path):
    from dataclasses import replace

    bare = replace(shop, sandbox=replace(shop.sandbox, database=tmp_path / "none.db"))
    with pytest.raises(KeyError, match="No sample database"):
        asyncio.run(DataAnswerService(bare, ScriptedLLM([])).ask("How many customers?"))


def test_a_client_with_only_chat_is_asked_without_tools(shop):
    from eai.llm.client import ChatTurn

    class ChatOnly:
        last_call = {"served_by": "test:free", "cost_reported": True, "usage": {"cost": 0}}

        def __init__(self):
            self.replies = [json.dumps({"answerable": True, "sql": SQL_2015}), "Ada ordered 120.5 [Q1]."]
            self.asked = []

        async def chat(self, messages, temperature, max_tokens, tools=None, tool_choice="auto"):
            self.asked.append((tools, tool_choice))
            return ChatTurn(self.replies.pop(0), [])

    llm = ChatOnly()
    a = asyncio.run(DataAnswerService(shop, llm).ask("How much did each customer order in 2015?", "shop"))
    assert a.status == "verified" and llm.asked == [(None, "none"), (None, "none")]


def test_numbers_are_traced_as_people_write_them():
    rows = [["Laszlo", 172076.47], ["Knut", 165127.94]]
    assert untraced_numbers("Laszlo: $172,076.47; Knut: 165,128 [Q1]", "top customers?", rows) == []
    assert untraced_numbers("about 0.172 million", "q", [[172076.47]]) == []
    assert untraced_numbers("about 0.17 million", "q", [[172076.47]]) == [170000.0]  # too coarse to trace
    assert untraced_numbers("2 customers [Q1]", "q", rows) == []  # the row count is part of the result
    assert untraced_numbers("in 2015, 3 rows", "orders in 2015?", rows) == [3.0]
    tape = [["Black and orange fragile despatch tape 48mmx75m", 64224]]
    assert untraced_numbers('"despatch tape 48mmx75m": 64,224 units [Q1]', "q", tape) == []  # 48 is in the name


def test_schema_linking_shows_matching_tables_and_their_join_keys(shop):
    db = SandboxDB(shop.sandbox.database, dialect="tsql")
    linked = link_schema(db, "orders per customer", [("Orders", "CustomerID", "Customers", "CustomerID")])
    assert set(linked.tables) == {"Customers", "Orders"}
    assert "Orders.CustomerID = Customers.CustomerID" in linked.text and "e.g." in linked.text


# ------------------------------------------------------------------ the query's shape must fit the question
def test_a_query_that_cuts_an_each_question_to_one_row_goes_back_for_repair(shop):
    cut = SQL_2015 + " ORDER BY total DESC LIMIT 1"
    a, llm = ask(shop, [json.dumps({"answerable": True, "sql": cut, "reason": "top customer"}),
                        json.dumps({"answerable": True, "sql": SQL_2015 + " ORDER BY total DESC", "reason": "all"}),
                        "Ada ordered 120.50 in 2015 [Q1]."],
                 question="How much did each customer order in 2015, and who ordered the most?")
    assert a.attempts[0]["code"] == "wrong_shape" and "each item" in a.attempts[0]["error"]
    assert a.status == "verified" and "LIMIT" not in a.sql


def test_a_stated_number_may_be_cut_with_limit(shop):
    top = SQL_2015 + " ORDER BY total DESC LIMIT 2"
    a, _ = ask(shop, [json.dumps({"answerable": True, "sql": top, "reason": "top two"}), "Ada ordered 120.50 [Q1]."],
               question="Which two customers ordered the most in 2015, and how much did each order?")
    assert a.status == "verified" and a.attempts[0]["ok"]


MOST_ORDERS = ("SELECT c.CustomerName, COUNT(o.OrderID) AS orders FROM Customers c JOIN Orders o ON o.CustomerID = "
               "c.CustomerID GROUP BY c.CustomerName ORDER BY orders DESC LIMIT 1")


def _tie_ada_and_bo(settings):
    conn = sqlite3.connect(settings.sandbox.database)
    conn.execute("INSERT INTO Orders VALUES (4, 2, '2016-02-01', 5.0)")  # Bo now has 2 orders, like Ada
    conn.commit()
    conn.close()


def test_a_tie_hidden_by_limit_1_is_sent_back_and_the_fixed_query_is_verified(shop):
    _tie_ada_and_bo(shop)
    every_top = ("SELECT c.CustomerName, COUNT(o.OrderID) AS orders FROM Customers c JOIN Orders o ON o.CustomerID = "
                 "c.CustomerID GROUP BY c.CustomerName ORDER BY orders DESC")
    a, _ = ask(shop, [json.dumps({"answerable": True, "sql": MOST_ORDERS, "reason": "most"}),
                      json.dumps({"answerable": True, "sql": every_top, "reason": "all, tied first"}),
                      "Ada and Bo each placed 2 orders [Q1]."], question="Which customer placed the most orders?")
    assert a.attempts[0]["code"] == "hidden_tie" and "tie for the top value (2)" in a.attempts[0]["error"]
    assert a.status == "verified" and not a.warnings


def test_a_tie_still_hidden_after_the_repairs_is_not_verified(shop):
    _tie_ada_and_bo(shop)
    plan = json.dumps({"answerable": True, "sql": MOST_ORDERS, "reason": "most"})
    a, _ = ask(shop, [plan, plan, plan, "Ada placed 2 orders [Q1]."], question="Which customer placed the most orders?")
    assert [x.get("code") for x in a.attempts] == ["hidden_tie", "hidden_tie", None]
    assert a.status == "not_verified" and a.warnings and "Not verified: Several rows tie" in a.text


def test_a_total_across_all_rows_under_another_parts_filter_goes_back_for_repair(shop):
    filtered = ("SELECT COUNT(*) AS orders_2016, ROUND(SUM(Total), 2) AS total FROM Orders "
                "WHERE OrderDate >= '2016-01-01'")
    fixed = ("SELECT SUM(CASE WHEN OrderDate >= '2016-01-01' THEN 1 ELSE 0 END) AS orders_2016, "
             "ROUND(SUM(Total), 2) AS total FROM Orders")
    a, _ = ask(shop, [json.dumps({"answerable": True, "sql": filtered, "reason": "both"}),
                      json.dumps({"answerable": True, "sql": fixed, "reason": "conditional count"}),
                      "1 order was placed in 2016, and all rows total 127.75 [Q1]."],
               question="How many orders were placed in 2016, and what is the total across all rows in Orders?")
    assert a.attempts[0]["code"] == "wrong_shape" and "across all rows" in a.attempts[0]["error"]
    assert a.status == "verified" and a.rows == [[1, 127.75]]


def test_a_refusal_on_a_shortlist_is_asked_again_with_a_wider_schema(mini_settings, tmp_path):
    # Thirteen order tables outrank the reporting table on name words, so the first shortlist leaves it out.
    db = tmp_path / "big.db"
    conn = sqlite3.connect(db)
    for i in range(13):
        cols = ", ".join(f"c{j} TEXT" for j in range(10))
        conn.execute(f"CREATE TABLE src_order_part{i} (order_id INTEGER, {cols})")
    conn.execute("CREATE TABLE report_v_sales (line_id INTEGER, order_id INTEGER, order_status TEXT)")
    conn.executemany("INSERT INTO report_v_sales VALUES (?, ?, ?)", [(1, 10, "Completed"), (2, 10, "Completed"),
                                                                      (3, 11, "Cancelled"), (4, 12, "Completed")])
    conn.commit()
    conn.close()
    settings = replace(mini_settings, sandbox=SandboxConfig(database=db, system="big", dialect="sqlite", max_rows=50,
                                                            timeout_ms=2000), extra_sandboxes=[])
    sql = "SELECT COUNT(DISTINCT order_id) AS completed_orders FROM report_v_sales WHERE order_status = 'Completed'"
    llm = ScriptedLLM([json.dumps({"answerable": False, "sql": "", "reason": "no order status column"}),
                       json.dumps({"answerable": True, "sql": sql, "reason": "distinct completed orders"}),
                       "2 orders were completed [Q1]."])
    a = asyncio.run(DataAnswerService(settings, llm).ask("How many completed orders were there?", "big"))
    assert a.attempts[0]["code"] == "unanswerable_on_shortlist" and "report_v_sales" in a.schema_tables
    assert a.status == "verified" and a.rows == [[2]]
    assert "report_v_sales" not in llm.seen[0][1]["content"] and "report_v_sales" in llm.seen[1][1]["content"]
