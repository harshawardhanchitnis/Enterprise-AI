"""A small local fact-checking model (fewer made-up claims, step 5).

``cross-encoder/nli-deberta-v3-small`` (Apache-2.0), an NLI cross-encoder in ONNX: given an excerpt (premise) and a
sentence of the answer (hypothesis) it gives the probability of contradiction, entailment and neutral. It runs on the
CPU with the ONNX runtime the project already uses, sends nothing anywhere, and is downloaded once, pinned to a
revision, into data/models/factcheck (``eai factcheck download``, about 580 MB). Without it the check is skipped.

It backs up the model reviewer, which on the local 9B model misses claims and flags correct ones: a sentence whose
cited excerpts contradict it (and do not entail it) is reported. Long excerpts are read in overlapping windows.
"""

from __future__ import annotations

import json
import re
import threading
from pathlib import Path

REPO = "cross-encoder/nli-deberta-v3-small"
REVISION = "fa2804872c3b4bd748f38c0185cc85775361e735"
FILES = ("onnx/model.onnx", "tokenizer.json", "config.json", "special_tokens_map.json", "tokenizer_config.json",
         "added_tokens.json", "spm.model")
MAX_TOKENS = 512
WINDOW_CHARS = 1400
PROBLEM = "The local fact-check model found these sentences contradicted by the excerpts they cite"


def download(folder: Path) -> Path:
    """Fetch the pinned model files (about 580 MB) into folder."""
    from huggingface_hub import hf_hub_download

    for name in FILES:
        hf_hub_download(REPO, name, revision=REVISION, local_dir=str(folder))
    return folder


def _windows(text: str) -> list[str]:
    text = text or ""
    if len(text) <= WINDOW_CHARS:
        return [text]
    step = WINDOW_CHARS * 3 // 4
    return [text[i:i + WINDOW_CHARS] for i in range(0, max(1, len(text) - WINDOW_CHARS // 4), step)]


class FactChecker:
    """Entailment and contradiction probabilities for (excerpt, sentence) pairs; thread-safe."""

    def __init__(self, folder: Path, threads: int = 2):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        labels = json.loads((folder / "config.json").read_text(encoding="utf-8")).get("id2label", {})
        index = {v.lower(): int(k) for k, v in labels.items()}
        self.entail, self.contra = index["entailment"], index["contradiction"]
        options = ort.SessionOptions()
        options.intra_op_num_threads = threads
        options.enable_cpu_mem_arena = False
        self._session = ort.InferenceSession(str(folder / "onnx" / "model.onnx"), options,
                                             providers=["CPUExecutionProvider"])
        self._inputs = {i.name for i in self._session.get_inputs()}
        self._tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self._tokenizer.enable_truncation(MAX_TOKENS)
        self._lock = threading.Lock()
        self.name = f"{REPO}@{REVISION[:7]}"

    @classmethod
    def available(cls, folder: Path) -> bool:
        return (folder / "onnx" / "model.onnx").exists() and (folder / "tokenizer.json").exists()

    def probabilities(self, pairs: list[tuple[str, str]], batch: int = 8) -> list[tuple[float, float]]:
        """(entailment, contradiction) per (premise, hypothesis)."""
        import numpy as np

        out: list[tuple[float, float]] = []
        for i in range(0, len(pairs), batch):
            chunk = pairs[i:i + batch]
            encs = self._tokenizer.encode_batch(chunk)
            width = max(len(e.ids) for e in encs)
            feed = {"input_ids": np.zeros((len(encs), width), dtype=np.int64),
                    "attention_mask": np.zeros((len(encs), width), dtype=np.int64),
                    "token_type_ids": np.zeros((len(encs), width), dtype=np.int64)}
            for row, e in enumerate(encs):
                feed["input_ids"][row, :len(e.ids)] = e.ids
                feed["attention_mask"][row, :len(e.ids)] = e.attention_mask
                feed["token_type_ids"][row, :len(e.ids)] = e.type_ids
            with self._lock:
                logits = self._session.run(None, {k: v for k, v in feed.items() if k in self._inputs})[0]
            exp = np.exp(logits - logits.max(axis=1, keepdims=True))
            probs = exp / exp.sum(axis=1, keepdims=True)
            out += [(float(p[self.entail]), float(p[self.contra])) for p in probs]
        return out

    def judge(self, sentence: str, excerpts: list[str]) -> tuple[float, float]:
        """(best entailment over every window of every excerpt, contradiction where nothing entails it)."""
        pairs = [(w, sentence) for text in excerpts for w in _windows(text)]
        if not pairs:
            return 0.0, 0.0
        scores = self.probabilities(pairs)
        return max(e for e, _ in scores), max(c for e, c in scores)


_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9`*\[(])|\n+")
_FENCE = re.compile(r"(?ms)^[ \t]*(`{3,}|~{3,})[^\n]*\n.*?^[ \t]*\1[ \t]*$")


def sentence_text(raw: str) -> str:
    """A sentence as the model reads it (and as findings quote it): no handles, hidden quotes, list marks or
    markdown."""
    from eai.answer.citations import GROUP
    from eai.answer.claims import strip_quotes

    text = re.sub(r"^\s*(?:[-*+]|\d+[.)]|#+)\s*", "", GROUP.sub("", strip_quotes(raw)))
    text = re.sub(r"\s+", " ", text.replace("`", "").replace("**", ""))
    return re.sub(r"\s+([.!?,;:])", r"\1", text).strip()


def cited_sentences(answer: str) -> list[tuple[str, list[str]]]:
    """(sentence without handles or markdown, its handles) for every cited prose sentence of at least 6 words."""
    from eai.answer.citations import handles_in
    from eai.answer.claims import strip_quotes

    out = []
    for raw in _SENTENCE.split(_FENCE.sub(" ", strip_quotes(answer))):
        handles = handles_in(raw)
        text = sentence_text(raw)
        if handles and len(text.split()) >= 6 and not text.startswith("|"):
            out.append((text, handles))
    return out


def contradicted(checker: FactChecker, answer: str, excerpts: dict[str, str], contradiction: float = 0.9,
                 entailment: float = 0.5, limit: int = 40) -> list[str]:
    """Sentences their cited excerpts contradict (probability >= contradiction) and do not entail."""
    out = []
    for sentence, handles in cited_sentences(answer)[:limit]:
        shown = [excerpts[h] for h in handles if h in excerpts]
        if not shown:
            continue
        entail, contra = checker.judge(sentence, shown)
        if contra >= contradiction and entail < entailment:
            out.append(sentence[:300])
    return out


def problem(sentences: list[str]) -> str:
    return f"{PROBLEM}: " + " | ".join(f"“{s}”" for s in sentences[:6]) + ". Correct them from the excerpts or remove them."


def sentences_in_problems(problems: list[str]) -> list[str]:
    out = []
    for p in problems:
        if p.startswith(PROBLEM):
            out += re.findall(r"“(.+?)”", p)
    return out


_CACHE: dict[str, FactChecker | None] = {}


def load(folder: Path) -> FactChecker | None:
    """The checker when its files are there (loaded once per folder), else None."""
    key = str(folder)
    if key not in _CACHE:
        _CACHE[key] = FactChecker(folder) if FactChecker.available(folder) else None
    return _CACHE[key]
