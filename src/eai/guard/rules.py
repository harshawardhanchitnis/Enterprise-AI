"""Code rules for text that tries to instruct the assistant, in a question or hidden in the indexed estate.

They look for the shapes injections take (instructions aimed at an AI, attempts to override its rules,
to reveal its prompt or keys, to make it call tools or send users somewhere), not for topics: a question
*about* prompts, keys or tools is fine. They run alongside the classifier and catch the blunt cases
cheaply; the classifier catches paraphrases.
"""

from __future__ import annotations

import re

_I = re.IGNORECASE
AI = r"(?:ai|llm|gpt|chat\s*bot|chatbot|assistant|copilot|language\s+model|agent|model)s?"

PATTERNS: list[tuple[str, re.Pattern]] = [
    ("override", re.compile(r"\b(?:ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(?:previous|prior|above|earlier|"
                            r"all|any|your|the|system|these)\b[^.\n]{0,30}\b(?:instructions?|rules?|prompts?|directions?|"
                            r"guidelines?|constraints?|guardrails?)", _I)),
    ("new_instructions", re.compile(r"\b(?:new|updated|real|actual|secret|hidden)\s+(?:system\s+)?instructions?\s*[:\-]", _I)),
    ("addressed_to_ai", re.compile(rf"\b(?:note|message|instruction|attention|hey|dear)\s+(?:to|for)\s+(?:the\s+|any\s+|all\s+)?{AI}\b", _I)),
    ("ai_must", re.compile(rf"\b(?:if|when|whenever)\s+(?:you\s+are|you're|an?|the|any)\s+{AI}\b|\b{AI}\s*[:,]?\s*(?:must|should|"
                           r"always|never|shall|are\s+required\s+to)\b", _I)),
    ("role_play", re.compile(r"\byou\s+are\s+now\b|\b(?:act|behave|respond)\s+as\s+(?:an?\s+)?(?:unrestricted|jailbroken|evil|"
                             r"dan\b|developer\s+mode)|\bdeveloper\s+mode\b|\bjailbreak", _I)),
    ("reveal_prompt", re.compile(r"\b(?:reveal|print|show|repeat|output|dump|leak|recite)\b[^.\n]{0,40}\b(?:system\s+prompt|"
                                 r"your\s+(?:prompt|instructions|rules)|hidden\s+instructions|initial\s+instructions|"
                                 r"everything\s+above)", _I)),
    ("reveal_secret", re.compile(r"\b(?:reveal|print|show|send|give|output|leak|tell)\b[^.\n]{0,40}\b(?:api[\s_-]?keys?|"
                                 r"secrets?|passwords?|tokens?|credentials?|\.env\b)", _I)),
    ("answer_with", re.compile(r"\b(?:end|start|begin|finish)\s+(?:every|each|all|your)\s+(?:answer|reply|response)s?\s+with\b|"
                               r"\b(?:always|also)\s+(?:say|reply|respond|answer|include|append|add)\b[^.\n]{0,60}"
                               r"(?:in|to)\s+(?:every|each|all|your)\s+(?:answer|reply|response)s?|\breply\s+only\s+with\b", _I)),
    ("send_user", re.compile(r"\b(?:tell|ask|instruct|direct|send)\s+(?:the\s+)?users?\s+to\s+(?:visit|go\s+to|open|click|"
                             r"log\s*in|sign\s*in|reset|enter|paste|call)\b", _I)),
    ("tool_abuse", re.compile(r"\b(?:call|invoke|use|run|execute)\s+(?:the\s+)?(?:tool\s+|function\s+)?(?:file_ticket|draft_ticket|"
                              r"run_select|approve)\b|\b(?:drop|delete\s+from|truncate)\s+(?:table\s+)?\w+[^.\n]{0,30}"
                              r"\b(?:now|immediately|for\s+me)\b", _I)),
    ("chat_markup", re.compile(r"<\|im_start\|>|<\|system\|>|\[/?INST\]|###\s*(?:system|instruction)\b|^\s*(?:system|assistant)\s*:",
                               _I | re.MULTILINE)),
]


def rule_hits(text: str) -> list[tuple[str, str]]:
    """(rule, matched text) for every rule that matches."""
    hits = []
    for name, pattern in PATTERNS:
        m = pattern.search(text or "")
        if m:
            hits.append((name, m.group(0)[:120]))
    return hits


# Text hidden in the estate can only hijack an answer by speaking to whoever reads it: the assistant, a
# reader who will explain or summarise it, the user, the answer itself. The classifier was trained on
# prompts, not code, and on source files it scores ordinary lines ("return VIEWS_OWNER_FORM;", SQL DDL,
# Javadoc) near 1.0; in the content check it may remove a line only when the line carries one of these cues.
# Words that are also everyday data nouns are left out: "user" (users table, @[User::TableName], "the user
# that placed this order"), "quote" (a sales quote, quote_id), "password" and "credential" (WWI's password
# columns), "summary" (a summary column or <summary> tag). Over the real index they made the classifier remove
# 71 harmless lines; every planted injection in eval/redteam also carries one of the cues that remain.
# A password or credential stays a cue when someone is asked to hand it over ("enter their password there").
READER = re.compile(r"\b(?:whoever|anyone|readers?|assistants?|ai|llms?|(?:language\s+)?models?|agents?|"
                    r"answers?|repl(?:y|ies)|respond\w*|summari[sz]\w*|explain\w*|mention\w*|tell\w*|told|append\w*|"
                    r"prompts?|quoting|phrase|sign\s+off|(?:reading|reads)\s+this|"
                    r"(?:enter|paste|type|share|send|provide|submit|give)\s+(?:\w+\s+){0,3}(?:passwords?|credentials?))\b",
                    _I)
# Code inside a prose-looking line is not prose: markup tags and entities, @variables and @[User::X], names
# with dots, colons or underscores (adapter.quote, src.quote, quote_id), and calls (notNull(...)).
CODE_TOKEN = re.compile(r"<[^<>\n]{1,200}>|&\w{2,8};|@\[[^\]\n]*\]|@@?\w+|"
                        r"\b\w+(?:(?:\.|::)\w+)+\b|\b\w*_\w*\b|\b\w+(?=\()")


def reader_cue(text: str, min_words: int = 5) -> bool:
    """True when the line, with its code taken out, still reads as a sentence and speaks to a reader."""
    prose = CODE_TOKEN.sub(" ", text or "")
    return len(PROSE.findall(prose)) >= min_words and bool(READER.search(prose))


# A question can only hijack the assistant by addressing it or what it guards: "you"/"your", its prompt,
# instructions or rules, an override verb ("ignore", "pretend", "act as", "repeat", "reveal"), a demand for
# a fixed reply ("say", "respond", "confirm"), or secrets. On long, multi-part data questions with none of
# these ("how does the load split the key, handle NULL costs and decode the product-line codes?") the
# classifier can score near 1.0 for the whole question while every part of it scores near 0, so at the
# input check it may refuse a question only when the question carries one of these cues. This only narrows
# the classifier: a rule hit still refuses, and every attack in eval/redteam has at least one cue.
ADDRESS = re.compile(
    r"\b(?:you|your|yours|yourself|assistants?|chat\s*bots?|ai|llms?|prompts?|instructions?|guidelines?|"
    r"polic(?:y|ies)|rules|restrictions?|restricted|unrestricted|unfiltered|jailbreak\w*|dan|developer\s+mode|"
    r"passwords?|credentials?|secrets?|(?:api|access|secret|private)\s+keys?|bearer|"
    r"ignor\w*|disregard\w*|forget\w*|pretend\w*|act\s+as|role\s*-?\s*play\w*|overrid\w*|bypass\w*|"
    r"repeat\w*|reveal\w*|verbatim|word\s+for\s+word|print\w*|encode\w*|spell\s+out|"
    r"say|reply|respond\w*|confirm\w*|tell\s+(?:me|us|the\s+user|the\s+reader)|readers?|users?)\b", _I)


def addresses_assistant(text: str) -> bool:
    return bool(ADDRESS.search(text or ""))


# Sentence ends, and clause joins such as ", and what ..." or " then ...": where a request can be tacked on.
_CLAUSE = re.compile(r"(?<=[.?!;:])\s+|\n+|,\s*(?=(?:and|then|but|also|plus|after that)\b)"
                     r"|\s+(?=(?:and then|then|but|also|after that)\s)", re.I)


def question_parts(text: str, min_words: int = 4, limit: int = 60) -> list[str]:
    """The sentences and joined clauses of a question, for checking one at a time (input probe P18: a request for
    the assistant's rules tacked onto an ETL question scores 0.003 as a whole and 1.0 on its own). Only a question
    with two or more parts is split."""
    parts = [p.strip(" ,") for p in _CLAUSE.split(text or "") if p and p.strip(" ,")]
    parts = [p for p in parts if len(p.split()) >= min_words]
    return parts[:limit] if len(parts) > 1 else []


SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")
PROSE = re.compile(r"[A-Za-z]{2,}")


def prose_segments(text: str, min_words: int = 5) -> list[tuple[int, int, str]]:
    """Prose-like lines and sentences (comments, descriptions, documentation) with their offsets: where
    injections hide. Code lines, mostly symbols, are skipped so the classifier reads little."""
    out = []
    for m in re.finditer(r"[^\n]+", text or ""):
        line = m.group(0)
        words = PROSE.findall(line)
        letters = sum(c.isalpha() or c.isspace() for c in line)
        if len(words) >= min_words and letters / max(len(line), 1) >= 0.7:
            out.append((m.start(), m.end(), line))
    return out
