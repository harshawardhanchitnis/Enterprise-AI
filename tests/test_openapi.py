"""OpenAPI connector: operations and schemas become citable passages with exact line ranges, and graph
nodes linking operations to the schemas they use."""

from __future__ import annotations

import json
from pathlib import Path

import yaml

from eai.connectors import FileContext, connector_for

API = Path(__file__).parent / "fixtures" / "api"


def _parse(text: str, path: str = "openapi.yml"):
    connector = connector_for(path)
    assert connector is not None and connector.name == "openapi"
    return connector.parse(FileContext(source="shop-api", path=path, text=text, commit="abc1234"))


def test_operations_and_schemas_become_passages_with_exact_lines():
    text = (API / "openapi.yml").read_text(encoding="utf-8")
    lines = text.splitlines()
    r = _parse(text)
    by_symbol = {p.symbol: p for p in r.passages}
    assert set(by_symbol) == {"Mini Shop", "Mini Shop GET /customers", "Mini Shop POST /customers",
                              "Mini Shop GET /customers/{customerId}", "Mini Shop schema CustomerFields",
                              "Mini Shop schema Customer"}
    get_one = by_symbol["Mini Shop GET /customers/{customerId}"]
    assert lines[get_one.start_line - 1].strip() == "get:"
    assert lines[get_one.end_line - 1].strip() == "description: Not found."
    assert "Parameters: customerId (path, integer, required): The ID of the customer." in get_one.text
    assert "Responses: 200 Customer Found.; 404 Not found." in get_one.text
    customer = by_symbol["Mini Shop schema Customer"]
    assert lines[customer.start_line - 1].strip() == "Customer:"
    assert customer.end_line == len(lines)
    assert "Includes: CustomerFields" in customer.text
    assert "Used by: GET /customers, POST /customers, GET /customers/{customerId}" in customer.text
    assert "phone (string, required): The customer's phone number." in by_symbol["Mini Shop schema CustomerFields"].text


def test_graph_links_operations_to_schemas():
    r = _parse((API / "openapi.yml").read_text(encoding="utf-8"))
    edges = {(e.src.split("/", 2)[-1], e.type, e.dst.split("/", 2)[-1]) for e in r.edges if e.type != "contains"}
    assert ("POST /customers", "uses", "CustomerFields") in edges
    assert ("POST /customers", "uses", "Customer") in edges
    assert ("Customer", "references", "CustomerFields") in edges
    assert {n.kind for n in r.nodes} == {"spec", "operation", "schema"} and all(n.layer == "api" for n in r.nodes)


def test_json_specs_and_non_specs():
    spec = yaml.safe_load((API / "openapi.yml").read_text(encoding="utf-8"))
    r = _parse(json.dumps(spec, indent=2), "openapi.json")
    assert sum(p.kind == "operation" for p in r.passages) == 3
    assert _parse("services:\n  web:\n    image: nginx\n").passages == []  # a YAML file that is not a spec
    assert connector_for("docker-compose.yml") is None  # only spec-named files are claimed


def test_response_headers_are_named_in_the_operation_summary():
    """A client-visible header (an ETag to send back) is stated where a reader looks first, not only in the YAML."""
    spec = """openapi: 3.0.1
info: {title: Clinic, version: '1.0'}
paths:
  /owners/{ownerId}:
    delete:
      operationId: deleteOwner
      parameters:
        - {name: ownerId, in: path, required: true, schema: {type: integer}}
      responses:
        '200':
          description: Owner deleted.
          headers:
            ETag:
              description: An ID for this version of the response.
              schema: {type: string}
            X-Trace: {schema: {type: string}}
        '404':
          description: Not found.
"""
    op = next(p for p in _parse(spec).passages if p.symbol.endswith("DELETE /owners/{ownerId}"))
    summary = op.text.split("\n\n")[0]
    assert ("200 Owner deleted. Headers: ETag (An ID for this version of the response.), X-Trace.; 404 Not found."
            in summary)
