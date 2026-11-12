"""Shared pieces of the MCP servers: structured errors and tool annotations."""

from __future__ import annotations

import json
from typing import Annotated, NoReturn

from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations
from pydantic import BeforeValidator

READ_ONLY = ToolAnnotations(readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False)
# Adds a record only with a person's approval; never changes or removes anything; same key, same record.
WRITE_WITH_APPROVAL = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=True,
                                      openWorldHint=False)


def _listish(value):
    """Models often send a list as JSON text ('["petclinic"]') or a single name; accept both."""
    if isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                return json.loads(text)
            except ValueError:
                return value
        return [text] if text else None
    return value


StrList = Annotated[list[str], BeforeValidator(_listish)]


def fail(code: str, message: str, hint: str | None = None) -> NoReturn:
    """Stop the tool call with a structured error the caller (a model or a person) can act on."""
    raise ToolError(json.dumps({"code": code, "message": message, "hint": hint}))


def parse_error(text: str) -> dict:
    """The structured error inside a tool error's text; plain text becomes code 'error'."""
    try:
        data = json.loads(text)
    except (TypeError, ValueError):
        if "validation error" in str(text):  # the arguments did not match the tool's input schema
            return {"code": "invalid_arguments", "message": " ".join(str(text).split())[:400],
                    "hint": "Call the tool with the parameters its schema lists, with the right types."}
        return {"code": "error", "message": str(text), "hint": None}
    if isinstance(data, dict) and "code" in data:
        return data
    return {"code": "error", "message": str(text), "hint": None}
