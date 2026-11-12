"""Six-slot agent prompts (role, context, task, constraints, format, examples) from prompts/agents/*.yaml."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

import yaml

_VAR = re.compile(r"\{(systems|sandbox_system|max_tool_calls)\}")  # only these; JSON braces stay as written


@dataclass
class AgentPrompt:
    id: str
    version: int
    role: str
    context: str
    task: str
    constraints: list[str]
    format: str
    examples: list[dict] = field(default_factory=list)

    @classmethod
    def load(cls, path: Path) -> AgentPrompt:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        return cls(id=raw["id"], version=int(raw["version"]), role=raw["role"].strip(), context=raw["context"].strip(),
                   task=raw["task"].strip(), constraints=list(raw["constraints"]), format=raw["format"].strip(),
                   examples=list(raw.get("examples", [])))

    @property
    def ref(self) -> str:
        return f"{self.id}@v{self.version}"

    def system(self, **values) -> str:
        parts = [f"# Role\n{self.role}", f"# Context\n{self.context}", f"# Task\n{self.task}",
                 "# Constraints\n" + "\n".join(f"- {c}" for c in self.constraints), f"# Format\n{self.format}"]
        if self.examples:
            parts.append("# Examples\n" + "\n\n".join(f"Input: {e['input']}\nOutput: {e['output']}" for e in self.examples))
        text = "\n\n".join(parts)
        return _VAR.sub(lambda m: str(values.get(m.group(1), m.group(0))), text)


def load_prompts(folder: Path) -> dict[str, AgentPrompt]:
    return {p.stem: AgentPrompt.load(p) for p in sorted(folder.glob("*.yaml"))}
