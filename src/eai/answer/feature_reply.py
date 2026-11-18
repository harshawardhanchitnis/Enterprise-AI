"""Present checked tool results in the existing chat stream."""

from __future__ import annotations

from dataclasses import dataclass, field

from eai.answer.citations import check_citations
from eai.answer.service import passage_summary


@dataclass
class FeatureReply:
    text: str
    kind: str
    evidence: list[str] = field(default_factory=list)
    data: dict | None = None

    def chat_result(self, runtime) -> tuple[str, dict, dict]:
        looked_up = (runtime.store.by_id.get(pid) for pid in dict.fromkeys(self.evidence) if pid)
        passages = {f"S{i}": passage for i, passage in enumerate((p for p in looked_up if p), 1)}
        links = "\n\nEvidence " + " ".join(f"[{h}]" for h in passages) if passages else ""
        text = self.text + links
        citations = check_citations(text, passages)
        citations["support"] = {"status": "source_backed", "problems": []}
        return text, {"passages": [passage_summary(p, h, 1.0, {}) for h, p in passages.items()],
                      "citations": citations, "data": self.data, "prompt": self.kind,
                      "model": "Checked project tools"}, {}
