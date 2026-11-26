"""Every code check on a written answer in one place, for the chat path and the agent team alike.

``run`` gives one record: what each check found, ``problems`` (serious findings, handed to a rewrite and able to
fail the source check: made-up names, quotes not in their excerpt, untraced numbers) and ``notes`` (advisory
findings, shown beside the answer: links the graph does not confirm, sentences the local fact-check model finds
contradicted, claims a second sample did not repeat). The graph can miss a link a definition shows, a second sample
can phrase things differently, and on development data the fact-check model also flagged 8 of 34 true reference
sentences (checks.factcheck_serious promotes its findings to problems).
"""

from __future__ import annotations

from eai.answer import claims, factcheck
from eai.answer import names as name_check


def empty() -> dict:
    return {"unknown_names": [], "quotes": {"given": 0, "failed": []}, "untraced_numbers": [],
            "unconfirmed_links": [], "contradicted": [], "unstable": [], "problems": [], "notes": [], "serious": False,
            "ran": []}


def run(cfg, answer: str, question: str, excerpts: dict[str, str], graph, sources: set[str] | None,
        systems: list[str] | set[str] = (), lineage: dict | None = None, *, slow: bool = False,
        premises: dict[str, str] | None = None) -> dict:
    """answer: as written, hidden quotes included. excerpts: handle -> the text shown (query rows included).
    slow: also run the local fact-check model (seconds on the CPU) on premises (default: the excerpts)."""
    out = empty()
    if cfg is None or not answer:
        return out
    shown = list(excerpts.values())
    visible = claims.strip_quotes(answer)
    if cfg.names:
        out["ran"].append("names")
        out["unknown_names"] = name_check.unknown_names(visible, question, shown, graph, sources, extra=systems)
        if out["unknown_names"]:
            out["problems"].append(name_check.problem(out["unknown_names"]))
    if cfg.quotes:
        out["ran"].append("quotes")
        out["quotes"] = claims.check_quotes(answer, excerpts)
        if out["quotes"]["failed"]:
            out["problems"].append(claims.quote_problem(out["quotes"]["failed"]))
    if cfg.numbers:
        out["ran"].append("numbers")
        out["untraced_numbers"] = claims.untraced_numbers(visible, question, shown)
        if out["untraced_numbers"]:
            out["problems"].append(claims.number_problem(out["untraced_numbers"]))
    if cfg.links and graph is not None:
        out["ran"].append("links")
        out["unconfirmed_links"] = claims.unconfirmed_links(visible, graph, sources, lineage)
        if out["unconfirmed_links"]:
            out["notes"].append(claims.link_problem(out["unconfirmed_links"]))
    if slow and cfg.factcheck:
        checker = factcheck.load(cfg.factcheck_dir)
        if checker is not None:
            out["ran"].append(checker.name)
            out["contradicted"] = factcheck.contradicted(checker, visible, premises or excerpts,
                                                         cfg.factcheck_contradiction,
                                                         cfg.factcheck_entailment)
            if out["contradicted"]:
                serious_model = getattr(cfg, "factcheck_serious", False)
                out["problems" if serious_model else "notes"].append(factcheck.problem(out["contradicted"]))
    out["serious"] = bool(out["problems"])
    return out


def add_unstable(result: dict, unstable: list[str]) -> None:
    """Record the claims a second sample did not repeat (advisory)."""
    result["unstable"] = unstable
    if unstable:
        result["notes"].append(claims.unstable_problem(unstable))
    result["ran"].append("self-consistency")


def merge_into_support(citations: dict) -> None:
    """The code findings join the source check: listed first, and a serious one fails it (the model reviewer cannot
    overrule code). Advisory findings are listed without changing the verdict."""
    found, support = citations.get("checks"), citations.get("support")
    if not found or support is None or not (found["problems"] or found.get("notes")):
        return
    ours = [*found["problems"], *found.get("notes", [])]
    support["problems"] = [*ours, *(p for p in support.get("problems", []) if p not in set(ours))]
    if found["serious"]:
        support["status"] = "unsupported"


def made_up_claims(result: dict) -> int:
    """The development evaluation's "made-up claims per answer" count."""
    return (len(result["unknown_names"]) + len(result["quotes"]["failed"]) + len(result["untraced_numbers"])
            + len(result["unconfirmed_links"]) + len(result["contradicted"]))
