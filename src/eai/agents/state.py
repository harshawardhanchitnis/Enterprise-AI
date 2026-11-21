"""Typed state of the multi-agent workflow, and the plan the supervisor writes (validated)."""

from __future__ import annotations

import json
import operator
import re
from typing import Annotated, Literal, TypedDict

from pydantic import BaseModel, Field, ValidationError

SPECIALISTS = ("code_analyst", "data_analyst", "impact_analyst")
Specialist = Literal["code_analyst", "data_analyst", "impact_analyst"]


def merge(a: dict | None, b: dict | None) -> dict:
    return {**(a or {}), **(b or {})}


class AgentState(TypedDict, total=False):
    # the request
    question: str
    systems: list[str] | None
    allow_actions: bool
    thread_id: str
    requested_by: str | None  # the signed-in user who started the run (None: local, logins off)
    background: str  # from memory: the user's profile, approved glossary and lessons (never evidence)
    # the plan: replaced on a replan; the next step is the first one still pending
    plan: list[dict]  # {"id", "agent", "goal", "status": pending | done | dropped}
    plan_source: str  # model | rules (and why)
    draft_ticket: bool
    seed: str  # the passages one search for the whole question found, before planning, as handle lines
    replans: int
    addressed: Annotated[list[str], operator.add]  # contradictions a replan has already answered ("kind:subject")
    # what the specialists found
    findings: Annotated[list[dict], operator.add]  # {"step", "agent", "text", "cites", "facts", "how"}
    evidence: Annotated[dict[str, dict], merge]  # passage ID -> fields and handle
    tool_events: Annotated[list[dict], operator.add]
    contradictions: Annotated[list[dict], operator.add]  # {"kind", "subject", "graph", "sandbox", "step", ...}
    # the answer
    draft: str
    verdict: dict
    revisions: int
    answer: dict
    ticket: dict | None
    approval: dict  # {"request_id", "status"}: the action request waiting for (or past) a person's decision
    llm_calls: Annotated[list[dict], operator.add]
    trace: Annotated[list[dict], operator.add]  # one line per node, for the replan and resume demos


class SpecialistFacts(BaseModel):
    nodes: dict[str, str | None] = Field(default_factory=dict)
    impacted: list[str] = Field(default_factory=list)
    sandbox_used: list[str] = Field(default_factory=list)
    not_found: list[dict] = Field(default_factory=list)


class SpecialistFinding(BaseModel):
    """Validate a specialist's hand-off before adding it to checkpointed state."""

    step: str = Field(min_length=1)
    agent: Specialist
    goal: str
    text: str
    cites: list[str]
    facts: SpecialistFacts
    how: str


class PlanStep(BaseModel):
    agent: Specialist
    goal: str = Field(min_length=5, max_length=400)


class Plan(BaseModel):
    steps: list[PlanStep] = Field(min_length=1, max_length=4)
    draft_ticket: bool = False
    rationale: str = Field(default="", max_length=600)


class ReplanSteps(BaseModel):
    steps: list[PlanStep] = Field(min_length=1, max_length=2)
    rationale: str = Field(default="", max_length=600)


def json_object(text: str) -> dict | None:
    """The first JSON object in a model reply (code fences and surrounding prose tolerated)."""
    text = re.sub(r"```(?:json)?", "", text or "")
    start = text.find("{")
    while start != -1:
        depth, in_str, esc = 0, False, False
        for i in range(start, len(text)):
            ch = text[i]
            if in_str:
                esc = ch == "\\" and not esc
                if ch == '"' and not esc:
                    in_str = False
                continue
            if ch == '"':
                in_str = True
            elif ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    try:
                        value = json.loads(text[start:i + 1])
                        return value if isinstance(value, dict) else None
                    except ValueError:
                        break
        start = text.find("{", start + 1)
    return None


def parse_model(model_cls, text: str):
    """Validate a model's JSON reply against a schema; None (with the reason) when it does not fit."""
    data = json_object(text)
    if data is None:
        return None, "no JSON object in the reply"
    try:
        return model_cls.model_validate(data), None
    except ValidationError as exc:
        return None, f"reply did not match the schema ({exc.error_count()} errors)"
