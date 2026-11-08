"""The system router: learns marker words from passage names and scopes a question only when they agree."""

from __future__ import annotations

from eai.models import Passage
from eai.retrieval.router import SystemRouter


def _p(i: int, source: str, symbol: str, body: str = "", layer: str = "code") -> Passage:
    return Passage(id=f"{source}{i}", source=source, path=f"{symbol}.x", layer=layer, language="x", kind="x",
                   symbol=symbol, start_line=1, end_line=2, text=f"HEAD {symbol}\n\n{body}")


def _router() -> SystemRouter:
    clinic = [_p(i, "app", s) for i, s in enumerate(
        ["PetController", "PetValidator", "VetController", "VetRepository", "VetSpecialty", "OwnerPet", "PetType",
         "Table"])]
    # every warehouse body says "owner" (as T-SQL's WITH EXECUTE AS OWNER does): bodies must not count
    shop = [_p(i, "dw", s, body="WITH EXECUTE AS OWNER pet") for i, s in enumerate(
        ["StockItem", "StockGroup", "WarehouseStock", "StockHolding", "Invoice", "InvoiceLine", "Table", "Owner"])]
    return SystemRouter(clinic + shop, {"app": "clinic", "dw": "shop"})


def test_markers_come_from_names_not_bodies():
    r = _router()
    assert r.markers["pet"] == "clinic" and r.markers["vet"] == "clinic"
    assert r.markers["stock"] == "shop"
    assert "table" not in r.markers  # named in both systems
    assert "owner" not in r.markers  # one name in each system; the warehouse bodies do not count


def test_route_scopes_only_when_markers_agree():
    r = _router()
    route = r.route("How is a new pet validated?")
    assert route.system == "clinic" and route.markers == {"clinic": ["pet"]}
    assert "pet" in route.reason
    assert r.route("Which stock items are low?").system == "shop"
    both = r.route("Do pets have stock?")
    assert both.system is None and set(both.markers) == {"clinic", "shop"}
    assert r.route("Which table has a key?").system is None


def test_single_system_never_routes():
    r = SystemRouter([_p(i, "app", s) for i, s in enumerate(["PetA", "PetB", "PetC"])], {"app": "clinic"})
    assert r.route("pet").system is None


def test_conversation_keeps_the_system_of_earlier_questions():
    r = _router()
    carried = r.route_conversation("Which table has a key?", ["How is a new pet validated?"])
    assert carried.system == "clinic" and carried.carried_from == "How is a new pet validated?"
    assert "earlier question" in carried.reason and "pet" in carried.reason
    # an ambiguous question in between is skipped; the latest question with a system wins
    two_back = r.route_conversation("Which table?", ["Which stock items are low?", "Any key?"])
    assert two_back.system == "shop"


def test_conversation_never_overrides_a_question_with_its_own_words():
    r = _router()
    assert r.route_conversation("Which stock items are low?", ["How is a new pet validated?"]).system == "shop"
    mixed = r.route_conversation("Do pets have stock?", ["How is a new pet validated?"])
    assert mixed.system is None and mixed.carried_from is None
    # a mixed earlier question ends the look-back: the conversation was not about one system
    assert r.route_conversation("Which table?", ["How is a new pet validated?", "Pet stock?"]).system is None


def test_markers_ignore_column_lists_and_etl_steps():
    def head(i: int, symbol: str, lines: str) -> Passage:
        return Passage(id=f"w{i}", source="dw", path="x", layer="data", language="x", kind="x", symbol=symbol,
                       start_line=1, end_line=2, text=f"SQL TABLE {symbol}\n{lines}\n\nbody")

    names = ["Sales.Customers", "Sales.CustomerCategories", "Sales.CustomerNotes", "Sales.CustomerHistory"]
    shop = [head(i, n, "Columns: WebsiteURL, EmailAddress\n1. Set name (expression: @[User::X])")
            for i, n in enumerate(names)]
    clinic = [_p(i, "app", s) for i, s in enumerate(["PetA", "PetB", "PetC"])]
    r = SystemRouter(shop + clinic, {"dw": "shop", "app": "clinic"})
    assert r.markers["customer"] == "shop"  # the object's own name counts
    assert not {"url", "website", "email", "user"} & set(r.markers)  # its columns and steps do not
