"""Six-slot prompts (role, context, task, constraints, format, examples) loaded from versioned YAML.

Evidence goes in the user message, fenced and labelled as data, with short handles ([S1], [S2])
that map back to passage IDs. Instructions sit right next to the question, which small models
follow more reliably.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

import yaml

from eai.models import Passage

PASSAGE_CHARS = 2400
HISTORY_MESSAGES = 6  # the three questions and answers memory keeps word for word (memory.window_turns)
HISTORY_CHARS = 1500


@dataclass
class PromptTemplate:
    id: str
    version: int
    role: str
    context: str
    task: str
    constraints: list[str]
    format: str
    examples: list[dict] = field(default_factory=list)
    reminder: str = ""

    @classmethod
    def load(cls, path: Path) -> PromptTemplate:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(id=raw["id"], version=int(raw["version"]), role=raw["role"].strip(),
                   context=raw["context"].strip(), task=raw["task"].strip(), constraints=list(raw["constraints"]),
                   format=raw["format"].strip(), examples=list(raw.get("examples", [])),
                   reminder=raw.get("reminder", "").strip())

    def system(self) -> str:
        parts = [
            f"# Role\n{self.role}",
            f"# Context\n{self.context}",
            f"# Task\n{self.task}",
            "# Constraints\n" + "\n".join(f"- {c}" for c in self.constraints),
            f"# Format\n{self.format}",
        ]
        if self.examples:
            ex = []
            for e in self.examples:
                ex.append(f"Evidence:\n{e.get('evidence', '').strip()}\nQuestion: {e['question']}\n"
                          f"Answer:\n{e['answer'].strip()}")
            parts.append("# Examples\n" + "\n\n".join(ex))
        return "\n\n".join(parts)


def evidence_block(handles: dict[str, Passage], budget_chars: int,
                   visible_evidence: dict[str, str] | None = None) -> str:
    lines = ["<evidence>"]
    used = 0
    for handle, p in handles.items():
        body = p.text[:PASSAGE_CHARS]
        if used + len(body) > budget_chars:
            body = body[: max(0, budget_chars - used)]
        used += len(body)
        if visible_evidence is not None:
            visible_evidence[handle] = body
        lines.append(f"[{handle}] id: {p.id} | layer: {p.layer} | kind: {p.kind} | symbol: {p.symbol}")
        lines.append("<<<")
        lines.append(body)
        lines.append(">>>")
        if used >= budget_chars:
            break
    lines.append("</evidence>")
    return "\n".join(lines)


def build_messages(template: PromptTemplate, question: str, handles: dict[str, Passage],
                   history: list[dict] | None, context_window_tokens: int, background: str = "",
                   visible_evidence: dict[str, str] | None = None) -> list[dict]:
    """background: what memory knows (conversation summary, the user's profile, the approved glossary and
    lessons), fenced and labelled as background: it may guide the answer but is never cited as evidence."""
    budget_chars = int(context_window_tokens * 3.5) - 6000 - len(background)  # room for the prompt and answer
    messages = [{"role": "system", "content": template.system()}]
    for msg in (history or [])[-HISTORY_MESSAGES:]:
        if msg.get("role") in ("user", "assistant") and msg.get("content"):
            messages.append({"role": msg["role"], "content": msg["content"][:HISTORY_CHARS]})
    memory = (f"<background>\nFrom memory, not evidence: use it to understand the question, never cite it.\n"
              f"{background}\n</background>\n\n") if background else ""
    evidence = evidence_block(handles, max(budget_chars, 4000), visible_evidence)
    user = f"{memory}{evidence}\n\nQuestion: {question}"
    if template.reminder:
        user += f"\n\n{template.reminder}"
    messages.append({"role": "user", "content": user})
    return messages
