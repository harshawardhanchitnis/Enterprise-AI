"""The checked project tools Chat tries before a model writes an answer from retrieved sources.

One place, used by the web app's /api/chat and by the evaluation's chat arm, so a measured Chat answers the way
people's Chat does: a column change goes to the impact check, a SQL file or a reconciliation to their reviews, a
Power BI model to its review, a defined measure to its definition, and a question about rows of a sample
database to the verified data service (one checked SELECT, every number traced to its result).
"""

from __future__ import annotations

import asyncio


async def answer_from_data(runtime, question: str, answer_scope: dict, llm) -> tuple[str, dict, dict] | None:
    """A calculation answered by the verified data service: one checked SELECT, numbers traced to its result.
    None when no sample database covers the question or the service cannot answer it."""
    from eai.data_answers import DataAnswerService

    boxes = runtime.settings.sandboxes(built_only=True)
    scoped = [s for s in (answer_scope.get("systems") or []) if s in boxes]
    if answer_scope.get("systems") and not scoped:
        return None
    try:
        svc = DataAnswerService(runtime.settings, llm or runtime.answers.llm, runtime.graph)
        ans = await svc.ask(question, scoped[0] if len(scoped) == 1 else None, candidates=scoped or None)
    except (KeyError, ValueError):
        return None
    if ans.status not in ("verified", "not_verified") or not ans.sql:
        return None
    head = "| " + " | ".join(str(c) for c in ans.columns) + " |\n|" + "---|" * len(ans.columns)
    body = "\n".join("| " + " | ".join("—" if v is None else str(v) for v in row) + " |" for row in ans.rows[:15])
    more = " (first 15 shown)" if len(ans.rows) > 15 else ""
    cut = ", cut at the row limit" if ans.truncated else ""
    text = (f"{ans.text.strip()}\n\n**Query [Q1]** · read-only, checked before it ran on the `{ans.system}` "
            f"sample database\n\n```sql\n{ans.sql.strip()}\n```\n\n{head}\n{body}\n\n"
            f"_{len(ans.rows)} row{'s' if len(ans.rows) != 1 else ''}{more}{cut}._")
    excerpt = ans.sql.strip() + "\n\n" + "\n".join(", ".join(str(v) for v in r) for r in ans.rows[:10])
    passage = {"handle": "Q1", "id": f"query:{ans.system}", "source": ans.system, "layer": "data",
               "path": f"{ans.system} sample database (read-only query)", "kind": "query_result",
               "symbol": "Query result", "start_line": 1, "end_line": max(1, len(ans.rows)), "commit": None,
               "commit_date": None, "score": 1.0, "ranks": {}, "excerpt": excerpt[:1400]}
    verified = ans.status == "verified"
    problems = ([f"Not in the query result: {', '.join(str(n) for n in ans.untraced)}"] if ans.untraced else []) \
        + list(getattr(ans, "warnings", []))
    citations = {"cited": [{"handle": "Q1", "passage_id": passage["id"], "symbol": passage["symbol"],
                            "path": passage["path"], "start_line": 1, "end_line": passage["end_line"]}],
                 "unknown": [], "claims": 1, "cited_claims": 1, "coverage": 1.0, "valid": True,
                 "support": {"status": "source_backed" if verified else "unsupported", "problems": problems}}
    data = {k: getattr(ans, k) for k in ("status", "system", "sql", "columns", "truncated", "untraced",
                                         "checked_filters", "how", "seconds")}
    data["rows"] = ans.rows[:50]
    calls = [c for c in ans.calls if c]
    served = ", ".join(dict.fromkeys(c.get("served_by") or c.get("model") or "" for c in calls)) or ans.how
    return text, {"passage": passage, "citations": citations, "data": data, "model": served,
                  "calls": calls}, {"scope": answer_scope}


async def routed_answer(runtime, question: str, answer_scope: dict, llm=None,
                        data_role: bool = True) -> tuple[str, dict, dict] | None:
    """The first checked project tool that takes the question, as (text, info, extra); None: the model answers.
    The caller checks the question with the guard first. Rows of a sample database need the data role."""
    from eai.answer.modes import wants_data
    from eai.column_impact import impact_chat
    from eai.powerbi_dax import measure_chat
    from eai.powerbi_reconcile import reconcile_chat
    from eai.powerbi_review import review_chat as review_model_chat
    from eai.sql_review import review_chat

    scoped = answer_scope.get("systems")
    reply = await asyncio.to_thread(impact_chat, runtime, question, scoped)
    if reply is None and data_role:
        reply = await asyncio.to_thread(review_chat, runtime, question, scoped)
        if reply is None:
            reply = await asyncio.to_thread(reconcile_chat, runtime, question, scoped)
    if reply is None:
        reply = await asyncio.to_thread(review_model_chat, runtime, question, scoped)
    if reply is None and data_role:
        reply = await asyncio.to_thread(measure_chat, runtime, question, scoped)
        if reply is None and wants_data(runtime, question, scoped):
            return await answer_from_data(runtime, question, answer_scope, llm)
    return reply.chat_result(runtime) if reply is not None else None
