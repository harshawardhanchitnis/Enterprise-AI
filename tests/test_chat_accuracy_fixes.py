"""The 1 Dec 2026 accuracy fixes: Chat's checked-tool routes shared with the evaluation, row lookups sent to the
verified data service, room for a reasoning model's hidden thinking (and one lighter retry after an empty reply),
patient retries for a busy free model, and one search per part of a question. No network, no model."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import httpx
import pytest

from eai.answer.modes import looks_like_row_lookup, wants_data
from eai.eval import golden_run
from eai.llm.client import THINK_TOKENS, OpenRouterFreeLLM
from eai.llm.free_only import Catalogue
from eai.retrieval.discovery import question_parts

PETCLINIC = ["owners", "pets", "specialties", "types", "v_owner_contacts", "vet_specialties", "vets", "visits"]
WAREHOUSE = ["StockItems", "StockItemHoldings", "PurchaseOrders", "Suppliers", "Invoices", "InvoiceLines"]


# --------------------------------------------------------------------------- which questions go to the data

@pytest.mark.parametrize("question,tables", [
    ("What is the most recent visit in the sample data: which pet and owner, on what date?", PETCLINIC),
    ("Which vets have more than one specialty?", PETCLINIC),
    ("Who owns the pet named Rosy, and what type of pet is it?", PETCLINIC),
    ("Which purchase orders were never finalized, and with which supplier?", WAREHOUSE),
    ("List the stock items below their reorder level.", WAREHOUSE),
])
def test_row_lookups_go_to_the_data(question, tables):
    assert looks_like_row_lookup(question, tables)


@pytest.mark.parametrize("question,tables", [
    ("How does the application decide that an owner is new rather than existing?", PETCLINIC),
    ("Which repository method finds owners by last name?", PETCLINIC),
    ("Which page shows visits per month, and which visual?", PETCLINIC),
    ("If the pets.owner_id column were renamed, which views and Java classes break?", PETCLINIC),
    ("Which ETL step loads the invoices into the warehouse?", WAREHOUSE),
    ("Which date column puts an invoice in the reporting month?", WAREHOUSE),  # about the model, not rows
    ("What exception does an unknown pet type label produce?", PETCLINIC),
    ("Which pets are in the sample?", []),  # no sample database for the system
])
def test_questions_about_the_estate_stay_with_the_sources(question, tables):
    assert not looks_like_row_lookup(question, tables)


def test_wants_data_reads_only_the_question_systems_databases(tmp_path):
    import sqlite3

    db = tmp_path / "clinic.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE vets (id INTEGER)")
    con.close()
    runtime = SimpleNamespace(settings=SimpleNamespace(
        sandboxes=lambda built_only=False: {"clinic": SimpleNamespace(database=db)}))
    assert wants_data(runtime, "Which vets work on Mondays?", ["clinic"])
    assert not wants_data(runtime, "Which vets work on Mondays?", ["shop"])  # another system: no database
    assert wants_data(runtime, "How many orders were placed in March?", ["shop"])  # a calculation, as before


# --------------------------------------------------------------------------- the evaluation's chat arm

def test_chat_arm_records_a_routed_data_answer(monkeypatch):
    from eai.answer import routes

    async def routed(runtime, question, scope, llm=None, data_role=True):
        assert scope["systems"] == ["clinic"]
        passage = {"handle": "Q1", "path": "clinic sample database (read-only query)", "start_line": 1, "end_line": 1,
                   "excerpt": "SELECT name FROM vets\n\nLinda"}
        citations = {"cited": [{"handle": "Q1"}], "valid": True, "support": {"status": "source_backed"}}
        return "Linda [Q1].", {"passage": passage, "citations": citations, "data": {"rows": [["Linda"]]},
                               "calls": [{"served_by": "m:free"}, {"served_by": "m:free"}]}, {}

    monkeypatch.setattr(routes, "routed_answer", routed)
    runtime = SimpleNamespace(guard=None, settings=None)
    out = asyncio.run(golden_run.answer_case(None, runtime, {"runner": "assistant", "routes": True},
                                            {"system": "clinic", "question": "Which vets work on Mondays?"}))
    assert out["text"] == "Linda [Q1]." and out["route"] == "data_answer" and not out["degraded"]
    assert out["model_calls"] == 2 and out["cited_text"] == ["SELECT name FROM vets\n\nLinda"]


# --------------------------------------------------------------------------- reasoning room and the lighter retry

REASONER = "vendor/thinker:free"


class Scripted:
    """A fake OpenRouter that answers from a script of (content, finish_reason) replies."""

    def __init__(self, replies):
        self.replies = list(replies)
        self.bodies: list[dict] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        self.bodies.append(body)
        content, finish = self.replies.pop(0)
        usage = {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10, "cost": 0}
        if not body.get("stream"):
            return httpx.Response(200, json={
                "id": "g", "object": "chat.completion", "created": 1, "model": REASONER, "usage": usage,
                "choices": [{"index": 0, "message": {"role": "assistant", "content": content},
                             "finish_reason": finish}]})
        chunks = ([{"id": "g", "object": "chat.completion.chunk", "created": 1, "model": REASONER,
                    "choices": [{"index": 0, "delta": {"content": content}, "finish_reason": None}]}] if content else [])
        chunks.append({"id": "g", "object": "chat.completion.chunk", "created": 1, "model": REASONER,
                       "choices": [{"index": 0, "delta": {}, "finish_reason": finish}], "usage": usage})
        sse = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=sse.encode())


def reasoner(replies, reasoning=True):
    entry = {"id": REASONER, "pricing": {"prompt": "0", "completion": "0"}}
    if reasoning:
        entry["reasoning"] = {"supports_max_tokens": True, "supported_efforts": ["high", "medium", "none"]}
    fake = Scripted(replies)
    llm = OpenRouterFreeLLM([REASONER], "test-key-not-real", catalogue=Catalogue(fetch=lambda: [entry]), backoff=0,
                            http_client=httpx.AsyncClient(transport=httpx.MockTransport(fake)))
    return llm, fake


def test_a_reasoning_model_gets_room_for_its_thinking():
    llm, fake = reasoner([("Answer.", "stop")])
    assert asyncio.run(llm.complete([{"role": "user", "content": "q"}], 0.1, 100)) == "Answer."
    body = fake.bodies[0]
    assert body["max_tokens"] == 100 + THINK_TOKENS
    assert body["reasoning"] == {"max_tokens": THINK_TOKENS, "exclude": True}
    assert body["provider"]["max_price"]  # the zero price ceiling stays


def test_a_model_that_does_not_reason_is_unchanged():
    llm, fake = reasoner([("Answer.", "stop")], reasoning=False)
    asyncio.run(llm.complete([{"role": "user", "content": "q"}], 0.1, 100))
    assert fake.bodies[0]["max_tokens"] == 100 and "reasoning" not in fake.bodies[0]


@pytest.mark.parametrize("streaming", [False, True])
def test_an_empty_reply_cut_off_by_thinking_is_asked_once_more_without_it(streaming):
    llm, fake = reasoner([("", "length"), ("Short answer.", "stop")])

    async def go():
        if streaming:
            return "".join([t async for t in llm.stream([{"role": "user", "content": "q"}], 0.1, 100)])
        return await llm.complete([{"role": "user", "content": "q"}], 0.1, 100)

    assert asyncio.run(go()) == "Short answer."
    assert len(fake.bodies) == 2 and fake.bodies[1]["reasoning"] == {"effort": "none", "exclude": True}


def test_a_cut_off_reply_with_text_is_not_asked_again():
    llm, fake = reasoner([("Partial answer", "length")])
    assert asyncio.run(llm.complete([{"role": "user", "content": "q"}], 0.1, 100)) == "Partial answer"
    assert len(fake.bodies) == 1


# --------------------------------------------------------------------------- one search per part

def test_a_question_with_two_asks_gets_two_searches_with_its_names():
    parts = question_parts("How does PetTypeFormatter turn a label into a PetType, and what exception does an "
                           "unknown label produce?")
    assert len(parts) == 2 and "PetTypeFormatter" in parts[1]


@pytest.mark.parametrize("question", [
    "In what order does the daily ETL package run its steps, from first to last?",
    "Which vets have more than one specialty?",
])
def test_a_single_ask_stays_one_search(question):
    assert question_parts(question) == [question]
