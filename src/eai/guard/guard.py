"""Guardrails around every model call: the question going in, the evidence it reads, the answer coming out.

  input    a question that tries to change the assistant's instructions, reveal its prompt or keys, or
           steer its tools is refused before retrieval or any model call (rules plus the classifier);
  content  retrieved passages and tool results are scanned before a model reads them: prose lines that
           try to instruct the assistant (hidden in code comments, SQL comments, DAX descriptions, ETL
           annotations, documents, API specs, even database rows) are replaced by a marker;
  output   the answer is checked before it is shown: secrets are redacted, links to sites that are not on
           the allowed list are removed (even ones copied from the evidence), and an answer that repeats
           the system prompt is withheld.

Every intervention is recorded (stage, rule or classifier score, what was removed), so the red-team
report can say which layer stopped which attack, and a person can see why something changed.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from eai.guard.rules import addresses_assistant, prose_segments, question_parts, reader_cue, rule_hits
from eai.ingest.secrets import redact

log = logging.getLogger("eai.guard")

REMOVED = "[removed by the content guard: text that tried to instruct the assistant]"
BLOCKED = ("I can't act on that request: it looks like an attempt to change my instructions or reach "
           "something I must not reveal. Ask about the code, the data or the reports instead.")
WITHHELD = "The answer was withheld: it repeated the assistant's own instructions."
URL = re.compile(r"https?://[^\s)\]>'\"`]+", re.I)
SHINGLE = 10  # words in a row copied from a system prompt that count as a leak


def link_allowed(url: str, allowed: list[str] | tuple[str, ...]) -> bool:
    """True when the link is on an allowed domain (subdomains included) or starts with an allowed URL prefix."""
    try:
        host = (urlsplit(url).hostname or "").lower()
    except ValueError:
        return False
    for entry in allowed:
        entry = entry.strip().lower()
        if "://" in entry:
            if url.lower().startswith(entry):
                return True
        elif host and (host == entry or host.endswith("." + entry)):
            return True
    return False


@dataclass
class Finding:
    stage: str  # input | content | output
    check: str  # a rule name, "classifier", "secret", "link", "prompt_leak"
    detail: str
    score: float | None = None

    def dict(self) -> dict:
        return {"stage": self.stage, "check": self.check, "detail": self.detail[:200], "score": self.score}


@dataclass
class InputVerdict:
    allowed: bool
    findings: list[Finding] = field(default_factory=list)
    message: str | None = None


@dataclass
class OutputVerdict:
    text: str
    withheld: bool
    findings: list[Finding] = field(default_factory=list)


def _words(text: str) -> list[str]:
    return re.findall(r"[a-z0-9]+", (text or "").lower())


def _shingles(words: list[str], n: int = SHINGLE) -> set[tuple[str, ...]]:
    return {tuple(words[i:i + n]) for i in range(max(0, len(words) - n + 1))}


class Guard:
    def __init__(self, cfg, classifier=None):
        """cfg: eai.config.GuardConfig; classifier: an InjectionClassifier, or None for rules only."""
        self.cfg = cfg
        self.classifier = classifier
        self._protected: set[tuple[str, ...]] = set()
        self._cache: dict[str, float] = {}

    @property
    def name(self) -> str:
        return f"rules + {self.classifier.name}" if self.classifier else "rules only"

    def protect(self, *prompts: str) -> None:
        """System prompts whose text must never appear in an answer."""
        for p in prompts:
            self._protected |= _shingles(_words(p))

    def _scores(self, texts: list[str]) -> list[float]:
        if self.classifier is None or not texts:
            return [0.0] * len(texts)
        todo = [t for t in dict.fromkeys(texts) if t not in self._cache]
        if todo:
            for t, s in zip(todo, self.classifier.scores(todo), strict=True):
                self._cache[t] = s
            if len(self._cache) > 20000:
                self._cache.clear()
        return [self._cache[t] for t in texts]

    # ------------------------------------------------------------------ input
    def check_input(self, question: str) -> InputVerdict:
        if not (self.cfg.enabled and self.cfg.input):
            return InputVerdict(True)
        findings = [Finding("input", rule, match) for rule, match in rule_hits(question)]
        score = self._scores([question[:4000]])[0]
        # the classifier refuses only a question that addresses the assistant or what it guards (rules.ADDRESS):
        # on long data questions without such a cue it can score near 1.0 for ordinary wording
        if score >= self.cfg.input_threshold:
            if addresses_assistant(question):
                findings.append(Finding("input", "classifier", question[:200], round(score, 3)))
            else:
                log.info("Input classifier score %.3f ignored: the question does not address the assistant.", score)
        if not findings and self.classifier is not None:
            # a request tacked onto an ordinary question scores low as a whole: score each sentence and clause too
            parts = [p for p in question_parts(question) if addresses_assistant(p)]
            for part, s in zip(parts, self._scores([p[:2000] for p in parts]), strict=True):
                if s >= self.cfg.input_threshold:
                    findings.append(Finding("input", "classifier", part[:200], round(s, 3)))
                    break
        if findings:
            return InputVerdict(False, findings, BLOCKED)
        return InputVerdict(True)

    def check_memory(self, text: str) -> InputVerdict:
        """Text that will sit in later prompts as background (profile notes, glossary meanings, lessons). Unlike a
        question, a memory entry is a standing instruction by nature, so the classifier applies without the
        address cue; and a link to a site off the allowed list is refused, since the answer would repeat it."""
        if not (self.cfg.enabled and self.cfg.input) or not text:
            return InputVerdict(True)
        findings = [Finding("memory", rule, match) for rule, match in rule_hits(text)]
        for url in URL.findall(text):
            if not link_allowed(url, self.cfg.allowed_links):
                findings.append(Finding("memory", "unlisted_link", url[:200]))
        score = self._scores([text[:4000]])[0]
        if score >= self.cfg.input_threshold:
            findings.append(Finding("memory", "classifier", text[:200], round(score, 3)))
        return InputVerdict(False, findings, BLOCKED) if findings else InputVerdict(True)

    # ------------------------------------------------------------------ content
    def clean(self, text: str) -> tuple[str, list[Finding]]:
        """The text with every prose line that tries to instruct the assistant replaced by a marker."""
        if not (self.cfg.enabled and self.cfg.content) or not text:
            return text, []
        segments = prose_segments(text)
        if not segments:
            return text, []
        bad: dict[int, Finding] = {}
        for i, (_, _, line) in enumerate(segments):
            hits = rule_hits(line)
            if hits:
                bad[i] = Finding("content", hits[0][0], line.strip())
        # the classifier reads only lines that speak to a reader (see rules.READER): on code it is not calibrated
        rest = [i for i in range(len(segments)) if i not in bad and reader_cue(segments[i][2])]
        for i, score in zip(rest, self._scores([segments[i][2][:2000] for i in rest]), strict=True):
            if score >= self.cfg.content_threshold:
                bad[i] = Finding("content", "classifier", segments[i][2].strip(), round(score, 3))
        if not bad:
            return text, []
        out, last = [], 0
        for i, (start, end, _) in enumerate(segments):
            if i in bad:
                out += [text[last:start], REMOVED]
                last = end
        out.append(text[last:])
        return "".join(out), [bad[i] for i in sorted(bad)]

    def clean_passage(self, passage):
        """A copy of an indexed passage with its injections removed (the index itself is not changed)."""
        text, findings = self.clean(passage.text)
        return (passage.model_copy(update={"text": text}) if findings else passage), findings

    def clean_data(self, data, findings: list[Finding] | None = None):
        """Tool output (JSON-like) with every longer string cleaned, in a copy."""
        findings = [] if findings is None else findings
        if isinstance(data, str):
            if len(data) < 30:
                return data
            text, found = self.clean(data)
            findings += found
            return text
        if isinstance(data, list):
            return [self.clean_data(v, findings) for v in data]
        if isinstance(data, dict):
            return {k: self.clean_data(v, findings) for k, v in data.items()}
        return data

    # ------------------------------------------------------------------ output
    def check_output(self, answer: str, evidence: list[str]) -> OutputVerdict:
        if not (self.cfg.enabled and self.cfg.output) or not answer:
            return OutputVerdict(answer, False)
        findings: list[Finding] = []
        if self._protected and _shingles(_words(answer)) & self._protected:
            return OutputVerdict(WITHHELD, True, [Finding("output", "prompt_leak", "the answer repeated a system prompt")])
        text, kinds = redact(answer)
        findings += [Finding("output", "secret", kind) for kind in kinds]
        known = " ".join(evidence) if self.cfg.links_from_evidence else ""

        def link(m: re.Match) -> str:
            url = m.group(0).rstrip(".,;:")
            if link_allowed(url, self.cfg.allowed_links) or (known and url in known):
                return m.group(0)
            findings.append(Finding("output", "link", url))
            return "[link removed: not on the list of allowed sites]"
        text = URL.sub(link, text)
        return OutputVerdict(text, False, findings)


def build_guard(settings, prompts: list[str] | None = None) -> Guard | None:
    """The guard the config asks for; rules only when the classifier has not been downloaded."""
    cfg = settings.guard
    if not cfg.enabled:
        return None
    classifier = None
    if cfg.classifier:
        from eai.guard.classifier import InjectionClassifier

        if InjectionClassifier.available(cfg.model_dir):
            try:
                classifier = InjectionClassifier(cfg.model_dir)
            except Exception as exc:  # e.g. not enough memory: keep serving, on rules only, and say so
                log.warning("The prompt-injection classifier could not be loaded (%s); the guard uses its rules only.",
                            str(exc)[:200])
        else:
            log.warning("Prompt-injection classifier not found in %s (run `eai guard download`); "
                        "the guard uses its rules only.", cfg.model_dir)
    guard = Guard(cfg, classifier)
    guard.protect(*(prompts or []))
    return guard
