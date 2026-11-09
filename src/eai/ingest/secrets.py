"""Secret scanning at ingestion: credentials found in indexed files are redacted before anything is
stored, embedded, or sent to a model as evidence.

Each finding replaces the secret's value with ``[REDACTED:<kind>]`` in the passage text and is
counted in the ingest report by source and kind, with the file and line range but never the value.
Patterns aim at things that are secrets wherever they appear (provider API keys, tokens, private
keys) and at literal values given to a password-like name; a variable or column merely *called*
password (``String password = form.getPassword()``, ``HashedPassword varbinary``) is not a finding.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

# (kind, pattern, group holding the secret value; 0 = the whole match)
_PATTERNS: list[tuple[str, re.Pattern, int]] = [
    ("private_key", re.compile(r"-----BEGIN (?:[A-Z]+ )?PRIVATE KEY-----.*?-----END (?:[A-Z]+ )?PRIVATE KEY-----",
                               re.DOTALL), 0),
    ("openrouter_key", re.compile(r"\bsk-or-(?:v\d+-)?[A-Za-z0-9]{20,}"), 0),
    ("anthropic_key", re.compile(r"\bsk-ant-[A-Za-z0-9_-]{20,}"), 0),
    ("openai_key", re.compile(r"\bsk-(?:proj-|svcacct-)?[A-Za-z0-9_-]{32,}"), 0),
    ("github_token", re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{40,})"), 0),
    ("aws_access_key", re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), 0),
    ("google_api_key", re.compile(r"\bAIza[0-9A-Za-z_-]{35}\b"), 0),
    ("slack_token", re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), 0),
    ("huggingface_token", re.compile(r"\bhf_[A-Za-z0-9]{30,}\b"), 0),
    ("jwt", re.compile(r"\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}"), 0),
    ("url_credentials", re.compile(r"\b[a-z][a-z0-9+.-]*://[^\s/:@]+:([^\s/@]{3,})@", re.IGNORECASE), 1),
    # a quoted literal assigned to a secret-like name: password = "...", "apiKey": "..."
    ("assigned_secret", re.compile(
        r"(?i)[\"']?\b(?:password|passwd|pwd|secret|client_secret|api[_-]?key|access[_-]?token|auth[_-]?token)\b[\"']?"
        r"\s*[:=]\s*(?:N)?([\"'])([^\"'\s]{6,})\1"), 2),
    # connection-string style: ...;Password=abc123;...
    ("connection_password", re.compile(r"(?im)(?:^|[;\"'])\s*(?:password|pwd)\s*=\s*([^;\"'\s()]{4,})(?=;|\"|'|\s|$)"),
     1),
]
# Values that are placeholders, not secrets.
_PLACEHOLDER = re.compile(r"(?i)^(?:\$\{.*\}|\{\{.*\}\}|<[^>]*>|x+|\*+|changeme|password|secret|your[_-]?\w*|"
                          r"example\w*|dummy\w*|test\w*|redacted.*|null|none|true|false|\?)$")


@dataclass
class Finding:
    kind: str
    start: int
    end: int


@dataclass
class ScanReport:
    by_source: dict[str, Counter] = field(default_factory=dict)
    where: list[dict] = field(default_factory=list)  # passage id, kind; never the value

    def add(self, source: str, passage_id: str, kinds: list[str]) -> None:
        self.by_source.setdefault(source, Counter()).update(kinds)
        for k in kinds:
            self.where.append({"passage": passage_id, "kind": k})

    def summary(self) -> dict:
        return {s: dict(c) for s, c in self.by_source.items()}


def find_secrets(text: str) -> list[Finding]:
    found: list[Finding] = []
    taken: list[tuple[int, int]] = []
    for kind, pattern, group in _PATTERNS:
        for m in pattern.finditer(text):
            start, end = m.span(group)
            if start < 0 or _PLACEHOLDER.match(m.group(group)):
                continue
            if any(s < end and start < e for s, e in taken):  # already covered by a more specific pattern
                continue
            taken.append((start, end))
            found.append(Finding(kind, start, end))
    return sorted(found, key=lambda f: f.start)


def redact(text: str) -> tuple[str, list[str]]:
    """Text with every secret value replaced, and the kinds found (in order)."""
    findings = find_secrets(text)
    if not findings:
        return text, []
    out, pos = [], 0
    for f in findings:
        out.append(text[pos:f.start])
        out.append(f"[REDACTED:{f.kind}]")
        pos = f.end
    out.append(text[pos:])
    return "".join(out), [f.kind for f in findings]
