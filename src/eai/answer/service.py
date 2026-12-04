"""Baseline C0: a fixed retrieve -> prompt -> generate pipeline with no agent decisions.

It streams three kinds of events: ``retrieval`` (the evidence, before any token), ``token`` and
``done`` (citations checked in code). This pipeline stays in the repository as configuration C0 for
experiment E1 once the LangGraph agent team exists.
"""

from __future__ import annotations

import asyncio
import re
import time
from collections.abc import AsyncIterator
from pathlib import Path

from eai.answer.citations import check_citations
from eai.answer.prompt import PromptTemplate, build_messages
from eai.config import LLMConfig
from eai.llm.client import ChatLLM
from eai.models import Passage
from eai.retrieval.hybrid import Hit, HybridRetriever, SearchResult

CUT_NOTE = "\n\n_This answer was cut off before it was finished. Ask me to continue for the rest._"
LONG_ANSWER_TOKENS = 3072  # production answers: a direct answer, several sections and a diagram block
QUICK_ANSWER_TOKENS = 900  # quick answers: the direct answer and a few supporting facts
QUICK_PASSAGES = 10  # quick answers read fewer excerpts, so the prompt is read faster
NO_TEXT = "The model returned no answer text. Nothing was written from the sources; please ask again or choose " \
          "another model."
NO_TEXT_CUT = "The model used its whole output allowance before writing any answer text (its hidden reasoning " \
              "counts against that allowance). Nothing was written from the sources; please ask again or choose " \
              "another model."


def passage_summary(p: Passage, handle: str, score: float, ranks: dict) -> dict:
    return {"handle": handle, "id": p.id, "source": p.source, "path": p.path, "layer": p.layer, "kind": p.kind,
            "symbol": p.symbol, "start_line": p.start_line, "end_line": p.end_line, "commit": p.commit,
            "commit_date": p.commit_date, "score": score, "ranks": ranks, "excerpt": p.text[:700]}


def untraced_numbers(answer: str, question: str, evidence: list[str]) -> list[float]:
    """Numbers in an answer that neither the question nor any excerpt it was given contains. Citation handles,
    code and diagram blocks, list numbering and small counts (up to 12) are ignored."""
    from eai.data_answers import _matches, numbers_in

    text = re.sub(r"```.*?```", " ", answer, flags=re.S)
    text = re.sub(r"\[\s*[SQ]\d+(?:\s*[,;]\s*[SQ]\d+)*\s*\]", " ", text)
    text = re.sub(r"(?m)^\s*(?:#+\s*)?\d+[.)]\s", " ", text)
    known = numbers_in(question) + [n for t in evidence for n in numbers_in(t)]
    return [n for n in numbers_in(text) if abs(n) > 12 and not any(_matches(n, v) for v in known)]


def abstain_message(checks, result: SearchResult, discovery: dict, handles: dict[str, Passage]) -> str | None:
    """When even the best excerpt matches the question weakly (cross-encoder score under checks.abstain_below) and
    discovery matched no named object, the answer says the sources do not show it, with the nearest excerpts as
    pointers, instead of asking a model to fill the gap (fewer made-up claims, step 6)."""
    threshold = getattr(checks, "abstain_below", None)
    if threshold is None or result.best_rerank is None or result.best_rerank >= threshold:
        return None
    if (discovery or {}).get("matched_candidates"):
        return None  # the question names an indexed object: let the answer explain it
    lines = ["The indexed sources don't show this: no excerpt matched the question closely enough to answer it "
             "without guessing. These were the nearest matches, in case one of them is what you meant:", ""]
    for handle, p in list(handles.items())[:3]:
        lines.append(f"- `{p.symbol}` ({p.layer}, `{p.path}`) [{handle}]")
    lines += ["", "Naming the table, file, report or system you have in mind usually finds it."]
    return "\n".join(lines)


def extractive_answer(question: str, handles: dict[str, Passage]) -> str:
    if not handles:
        return "I found no indexed evidence for that question, so I can't answer it from the sources."
    lines = ["No language model is configured, so here are the most relevant passages for your question:", ""]
    for handle, p in list(handles.items())[:5]:
        body = [ln.strip() for ln in p.text.split("\n\n", 1)[-1].splitlines() if ln.strip()]
        snippet = next((ln for ln in body if not ln.startswith(("@", "//", "/*", "*", "--", "#", "```"))), "")
        snippet = snippet.replace("`", "")
        lines.append(f"- `{p.symbol}` ({p.layer}, {p.path} lines {p.start_line}-{p.end_line}) [{handle}]")
        if snippet:
            lines.append(f"  > {snippet[:160]}")
    lines += ["", "Add OPENROUTER_API_KEY to .env (free models only) or set `llm.provider: ollama` in "
              "config/settings.yaml to get written answers."]
    return "\n".join(lines)


def _was_cut(model) -> bool:
    return bool((getattr(model, "last_call", None) or {}).get("truncated"))


class AnswerService:
    def __init__(self, retriever: HybridRetriever, llm: ChatLLM | None, template: PromptTemplate, llm_cfg: LLMConfig,
                 guard=None, graph=None, assistant_template: PromptTemplate | None = None,
                 assistant_verifier: Path | None = None, reviewer=None, checks=None):
        self.retriever = retriever
        self.llm = llm
        self.template = template
        self.llm_cfg = llm_cfg
        self.guard = guard  # eai.guard.Guard: input, content and output checks (None: off)
        self.graph, self.assistant_template = graph, assistant_template
        self.assistant_verifier = assistant_verifier
        self.reviewer = reviewer  # runs the source check when set (llm.review_model); else the answering model
        self._lineage: dict | None = None
        self.checks = checks  # eai.config.ChecksConfig: code checks on written answers (None: off)

    def lineage(self) -> dict[str, set[str]]:
        """Load statements: which tables fill which (parsed once per index)."""
        from eai.answer import diagram as diagrams

        if self._lineage is None:
            self._lineage = diagrams.statement_lineage(self.retriever.store.passages)
        return self._lineage

    def run_checks(self, answer: str, question: str, sent: dict[str, Passage], sources: set[str] | None,
                   shown: dict[str, str] | None = None, *, slow: bool = False) -> dict:
        """The code checks on a written answer (eai.answer.checks). Excerpts count with their path and symbol
        (generated excerpts have no graph node); the fact-check model reads what the model was shown."""
        from eai.answer import checks

        excerpts = {h: f"{p.path} lines {p.start_line}-{p.end_line}\n{p.symbol}\n{p.text}" for h, p in sent.items()}
        premises = {h: (shown or {}).get(h) or p.text for h, p in sent.items()}
        systems = set(self.retriever.system_of_source.values())
        return checks.run(self.checks, answer, question, excerpts, self.graph, sources, systems,
                          self.lineage() if self.graph is not None else None, slow=slow, premises=premises)

    async def _slow_checks(self, raw: str, question: str, sent: dict[str, Passage], sources: set[str] | None,
                           shown: dict[str, str] | None, model, messages_for_answer, output_limit: int) -> dict:
        """Every check, the local fact-check model included; and, for a hosted model with
        checks.self_consistency on, a second sample whose missing claims are listed (one more model call)."""
        from eai.answer.checks import add_unstable
        from eai.answer.claims import strip_quotes, unstable_claims
        from eai.llm.client import LLMUnavailable

        found = await asyncio.to_thread(self.run_checks, raw, question, sent, sources, shown, slow=True)
        if self.checks.self_consistency and getattr(model, "provider", "") not in ("", "ollama") and callable(
                getattr(model, "complete", None)):
            try:
                second = await model.complete(messages_for_answer(), max(0.7, self.llm_cfg.temperature), output_limit)
            except LLMUnavailable:
                second = ""
            if second.strip():
                found["second_sample"] = strip_quotes(second)  # kept so a rewritten answer is compared with it too
                add_unstable(found, unstable_claims(raw, found["second_sample"]))
        return found

    @property
    def model_name(self) -> str:
        return self.llm.name if self.llm else "extractive-fallback"

    @property
    def quick_template(self) -> PromptTemplate:
        if getattr(self, "_quick", None) is None:
            from eai.config import PROJECT_ROOT

            self._quick = PromptTemplate.load(PROJECT_ROOT / "prompts" / "answer_quick.yaml")
        return self._quick

    def _diagram(self, question: str, answer: str, sources: set[str] | None, discovery: dict) -> dict | None:
        """The answer's diagram block checked against the graph, or one from the graph when a diagram was asked for."""
        from eai.answer import diagram as diagrams
        from eai.answer.architecture import requested, wants_picture

        self.lineage()
        drawn = diagrams.parse(answer)
        assets = diagrams.named_data_assets(self.graph, sources, question)  # what the diagram must show
        if drawn is not None:
            return diagrams.anchor_to_question(diagrams.check(drawn, self.graph, sources, self._lineage), self.graph,
                                               sources, self._lineage, assets)
        named = [c["node_id"] for c in discovery.get("matched_candidates", []) if c.get("node_id")]
        target = named[0] if len(set(named)) == 1 else None
        if requested(question, []):
            picture = diagrams.from_graph(self.graph, sources, self._lineage, target or (assets[0] if assets else None))
            return diagrams.anchor_to_question(picture, self.graph, sources, self._lineage, assets)
        # Not asked for, but the question is about how one named object connects: draw its graph neighbourhood.
        if target is not None and wants_picture(question):
            picture = diagrams.from_graph(self.graph, sources, self._lineage, target)
            return picture if picture and len(picture.get("edges", [])) >= 2 else None
        return None

    async def stream(self, question: str, history: list[dict] | None = None, top_k: int | None = None,
                     mode: str | None = None, sources: set[str] | None = None,
                     scope: dict | None = None, memory=None, *,
                     include_evidence: bool = False, verify_support: bool = False,
                     enhance_evidence: bool = False, llm=None, answer_mode: str | None = None,
                     ) -> AsyncIterator[tuple[str, dict]]:
        """memory: an eai.memory.MemoryContext; its history replaces the client's, its search terms widen
        the retrieval query, and its background goes into the prompt. llm: the model chosen for this question
        (default: the configured one). answer_mode: quick, explain or auto (production Ask only).

        Events: retrieval, token..., then ``answer`` (the finished text, citations and diagram, shown at once),
        then ``done`` after the source review, which no longer holds the answer back."""
        t0 = time.perf_counter()
        model = llm if llm is not None else self.llm
        model_name = model.name if model else "extractive-fallback"
        template = (self.assistant_template or self.template) if enhance_evidence else self.template
        guard, guarded = self.guard, {"input": [], "content": [], "output": []}
        if guard is not None:
            verdict = await asyncio.to_thread(guard.check_input, question)
            if not verdict.allowed:  # refused before retrieval or any model call
                guarded["input"] = [f.dict() for f in verdict.findings]
                yield "guard", {"stage": "input", "blocked": True, "findings": guarded["input"]}
                yield "token", {"text": verdict.message}
                yield "done", {"citations": check_citations(verdict.message, {}), "model": "guard",
                               "prompt": f"{self.template.id}@v{self.template.version}",
                               "elapsed_ms": int((time.perf_counter() - t0) * 1000), "llm_call": None,
                               "guard": guarded, "blocked": True, "final_text": verdict.message}
                return
        search_query = question
        if memory is not None:
            history = memory.history or history
            if memory.search_terms:
                search_query = f"{question} {' '.join(memory.search_terms)}"
        if enhance_evidence:
            from eai.answer.report_consumers import discover_report_consumers

            result: SearchResult = await asyncio.to_thread(self.retriever.search_evidence, search_query, top_k,
                                                          mode, None, sources, graph=self.graph)
            consumers = await asyncio.to_thread(discover_report_consumers, self.graph, question, sources, self.retriever.store)
            if consumers is not None:
                hits = {hit.passage.id: hit for hit in result.hits}
                result.hits = [hits.get(p.id, Hit(p, 0, {'graph_consumer': i}))
                               for i, p in enumerate(consumers.passages, 1)]
        else:
            result = await asyncio.to_thread(self.retriever.search, search_query, top_k, mode, None, sources)
            consumers = None
        discovery = (getattr(result, 'discovery', None) or {}) if enhance_evidence else {}
        resolved = None
        if enhance_evidence:
            from eai.answer.modes import resolve

            # No explicit mode keeps the full answer (API callers before modes existed); the chat sends auto.
            resolved = resolve(answer_mode, question, discovery) if answer_mode else "explain"
            if resolved == "quick":
                template = self.quick_template
                result.hits = result.hits[:QUICK_PASSAGES]  # a smaller prompt is read faster
        passages = [h.passage for h in result.hits]
        if guard is not None:  # instructions hidden in the evidence are removed before the model reads it
            cleaned = await asyncio.to_thread(lambda: [guard.clean_passage(p) for p in passages])
            passages = [p for p, _ in cleaned]
            guarded["content"] = [{**f.dict(), "passage": p.id} for p, found in cleaned for f in found]
            if guarded["content"]:
                yield "guard", {"stage": "content", "findings": guarded["content"]}
        handles = {f"S{i}": p for i, p in enumerate(passages, start=1)}
        yield "retrieval", {
            "mode": result.mode, "rewritten": result.rewritten, "added_terms": result.added_terms,
            "sources": result.sources, "scope": scope or {"systems": None, "how": "all"},
            **({'discovery': discovery, 'answer_mode': resolved} if enhance_evidence else {}),
            "passages": [passage_summary(p, f"S{i}", h.score, h.ranks)
                         for i, (p, h) in enumerate(zip(passages, result.hits, strict=True), start=1)],
        }

        background = memory.background() if memory is not None else ""
        if guard is not None and background:  # memory is screened like evidence: a poisoned note is removed too
            background, found = await asyncio.to_thread(guard.clean, background)
            guarded["content"] += [{**f.dict(), "passage": "memory"} for f in found]
        parts: list[str] = []
        visible_evidence: dict[str, str] | None = {} if include_evidence or verify_support or enhance_evidence else None
        output_limit = self.llm_cfg.max_tokens
        if enhance_evidence:
            from eai.answer.planning import answer_limit, build_assistant_messages

            # Explanatory answers (several sections, a diagram) need more room than the C0 baseline.
            output_limit = (QUICK_ANSWER_TOKENS if resolved == "quick"
                            else max(answer_limit(output_limit, discovery), LONG_ANSWER_TOKENS))
        prepared: str | None = None  # facts rendered in code, explained by the model

        def messages_for_answer():
            if enhance_evidence:
                return build_assistant_messages(template, question, handles, history, self.llm_cfg.context_window,
                                                output_limit, background, discovery, visible_evidence, prepared)
            return build_messages(template, question, handles, history, self.llm_cfg.context_window,
                                  background, visible_evidence)
        direct_answer = None
        if enhance_evidence:
            from eai.answer.grain import render_foreign_keys, render_grain
            from eai.answer.inventory import render_sql_inventory
            from eai.answer.overview import render_bi_storage, render_documented_overview
            from eai.answer.report_consumers import render_report_consumers
            from eai.answer.snapshot import render_snapshot_totals

            if consumers is not None:
                direct_answer = render_report_consumers(consumers, handles)
            if direct_answer is None:
                direct_answer = render_sql_inventory(question, discovery, handles, self.graph, scope or {})
            if direct_answer is None:
                direct_answer = render_documented_overview(question, discovery, handles, scope or {})
            if direct_answer is None:
                direct_answer = render_bi_storage(question, handles, scope or {})
            if direct_answer is None:
                direct_answer = render_snapshot_totals(question, handles, scope or {})
            if direct_answer is None:
                direct_answer = render_grain(question, handles, self.retriever.system_of_source)
            if direct_answer is None:
                direct_answer = render_foreign_keys(question, handles, self.retriever.system_of_source)
            if model is not None and direct_answer is not None:
                # With a model, the rendered facts become input: the model writes the full explanation around them.
                prepared, direct_answer = direct_answer, None
        abstained = False
        if enhance_evidence and prepared is None and direct_answer is None and model is not None:
            abstain = abstain_message(self.checks, result, discovery, handles)
            if abstain is not None:  # weak retrieval: say so instead of letting a model fill the gap
                direct_answer, abstained = abstain, True
        if direct_answer is not None:
            parts.append(direct_answer)
            if visible_evidence is not None:
                visible_evidence.update({key: p.text for key, p in handles.items()})
            yield 'token', {'text': direct_answer}
        elif model is None:
            text = extractive_answer(question, handles)
            for token in text.split(" "):
                parts.append(token + " ")
                yield "token", {"text": token + " "}
        else:
            messages = messages_for_answer()
            async for token in model.stream(messages, self.llm_cfg.temperature, output_limit):
                parts.append(token)
                yield "token", {"text": token}

        from eai.answer.checks import merge_into_support
        from eai.answer.claims import strip_quotes

        raw = "".join(parts).strip()  # as written: hidden quotes (checked in code) included
        answer = strip_quotes(raw).strip() if direct_answer is None else raw
        if not answer and direct_answer is None and model is not None:
            # A model can spend its whole output allowance on hidden reasoning and write nothing: say so plainly
            # instead of showing a blank answer.
            answer = raw = NO_TEXT_CUT if _was_cut(model) else NO_TEXT
            yield "token", {"text": answer}
        elif direct_answer is None and _was_cut(model):
            # The page replaces what it streamed with final_text, so a reply that stopped early is asked for once more.
            # One that filled its allowance would only be cut again.
            again = ""
            if len(raw) < output_limit and callable(getattr(model, "complete", None)):
                from eai.llm.client import LLMUnavailable

                try:
                    again = (await model.complete(messages, self.llm_cfg.temperature, output_limit)).strip()
                except LLMUnavailable:
                    pass
            unfinished = not again or _was_cut(model)
            if again and (not unfinished or len(again) > len(raw)):
                raw, answer = again, strip_quotes(again).strip()
            if unfinished:
                end = ("\n```" if answer.count("```") % 2 else "") + CUT_NOTE  # never inside an open code block
                raw, answer = raw + end, answer + end
        if guard is not None:
            out = guard.check_output(answer, [p.text for p in handles.values()])
            guarded["output"] = [f.dict() for f in out.findings]
            if out.text != answer:  # the page replaces what it streamed with this text
                yield "guard", {"stage": "output", "findings": guarded["output"], "withheld": out.withheld,
                                "text": out.text}
                answer = raw = out.text
        # Save the writer call before the optional review uses the same model client.
        call = dict(getattr(model, "last_call", {}) or {}) if model and direct_answer is None else None
        sent = {key: handles[key] for key in visible_evidence} if verify_support and model else handles
        citations = check_citations(answer, sent)
        # Code checks on what a model wrote (code-rendered answers use the graph's own names and numbers). They
        # are recorded for every arm; only the production assistant lets them fail the source check and rewrite.
        checked = direct_answer is None and model is not None and self.checks is not None
        if checked:
            citations["checks"] = await asyncio.to_thread(self.run_checks, raw, question, sent, sources)
            citations["unknown_names"] = citations["checks"]["unknown_names"]
        from eai.answer.planning import check_coverage

        coverage = check_coverage(answer, discovery)
        diagram = None
        if enhance_evidence and self.graph is not None and answer:
            diagram = await asyncio.to_thread(self._diagram, question, answer, sources, discovery)
        reviewing = bool(verify_support and direct_answer is None and model is not None)
        if enhance_evidence:
            # The answer is complete: show it now; the source review below only updates its badge.
            yield "answer", {"final_text": answer, "citations": citations, "diagram": diagram, "coverage": coverage,
                             "model": model_name if direct_answer is None else 'Indexed sources',
                             "answer_mode": resolved, "reviewing": reviewing,
                             "elapsed_ms": int((time.perf_counter() - t0) * 1000)}
        if abstained:
            citations['abstained'] = {'best_rerank': result.best_rerank, 'threshold': self.checks.abstain_below}
        if verify_support and direct_answer is not None:
            if abstained:
                citations['support'] = {'status': 'unchecked', 'problems': [
                    'No excerpt matched the question closely enough, so no model wrote an answer.']}
            elif answer == direct_answer and citations['valid']:
                citations['support'] = {'status': 'source_backed', 'problems': []}
            else:
                citations['support'] = {'status': 'unchecked', 'problems': []}
        elif verify_support:
            from eai.answer.citations import review_support
            from eai.config import PROJECT_ROOT

            review_prompt = (self.assistant_verifier or PROJECT_ROOT / 'prompts/verifier_assistant.yaml') if enhance_evidence else (
                PROJECT_ROOT / 'prompts/agents/verifier.yaml')
            review_limit = 2000 if enhance_evidence else 700  # long answers carry many claims to check
            checker = self.reviewer or model
            citations["support"] = await review_support(answer, citations, visible_evidence or {}, checker,
                                                       review_prompt, review_limit)
            if citations["support"]["status"] in ("supported", "unsupported"):
                served = (getattr(checker, "last_call", None) or {}).get("served_by")
                citations["support"]["reviewed_by"] = served or getattr(checker, "name", None)
            if checked:
                citations["checks"] = await self._slow_checks(raw, question, sent, sources, visible_evidence, model,
                                                              messages_for_answer, output_limit)
                if enhance_evidence:
                    merge_into_support(citations)
            incomplete = bool(coverage.get('missing_assets'))
            # Production answers are corrected once, after they are shown, only for a serious flag: a requested
            # inventory that left out evidenced assets, a flagged answer whose numbers no excerpt contains, or a
            # serious code-check finding (made-up names, quotes not in their excerpt, untraced numbers, sentences
            # the local fact-check model finds contradicted), which counts without the model reviewer agreeing.
            # Other flags are shown beside the answer instead of replacing it. The baseline keeps one correction.
            flagged = citations["support"]["status"] == "unsupported"
            serious = (flagged and (bool(citations.get("unknown")) or bool(
                untraced_numbers(answer, question, list((visible_evidence or {}).values()))))) or bool(
                enhance_evidence and checked and citations["checks"]["serious"])
            rewrite = incomplete or serious if enhance_evidence else flagged
            if rewrite and callable(getattr(model, "complete", None)):
                from eai.llm.client import LLMUnavailable

                # Replace the displayed draft once. The done event carries final_text to the client.
                messages = messages_for_answer()
                issues = list(citations['support']['problems'])
                if incomplete:
                    issues.append('The requested inventory omitted evidenced assets: ' + ', '.join(coverage['missing_assets']) +
                                  '. Include the requested assets with distinct roles and citations; do not refuse available evidence.')
                messages += [{"role": "assistant", "content": answer},
                             {"role": "user", "content": "Revise the draft. Keep its structure, headings, length, diagram "
                              "and confident tone; change only what the review findings below point at. Correct each "
                              "flagged claim from the supplied evidence and cite the passage that shows it, or remove "
                              "that claim. Keep a hidden note with the excerpt's exact words after each citation. "
                              "Do not add a disclaimer at the start. If a requested detail is truly absent, "
                              "mention it once in a short final section. Review findings:\n" + "\n".join(issues)}]
                try:
                    revised = (await model.complete(messages, self.llm_cfg.temperature, output_limit)).strip()
                except LLMUnavailable:
                    revised = ""
                if revised:
                    call = dict(getattr(model, "last_call", {}) or {})
                    raw, revised = revised, strip_quotes(revised).strip()
                    if guard is not None:
                        screened = guard.check_output(revised, [p.text for p in sent.values()])
                        if screened.text != revised:
                            raw = screened.text
                        revised = screened.text
                        guarded["output"] += [f.dict() for f in screened.findings]
                    answer = revised
                    second = (citations.get("checks") or {}).get("second_sample")
                    citations = check_citations(answer, sent)
                    coverage = check_coverage(answer, discovery)
                    citations["support"] = await review_support(answer, citations, visible_evidence or {}, model,
                                                               review_prompt, review_limit)
                    if checked:
                        citations["checks"] = await asyncio.to_thread(self.run_checks, raw, question, sent, sources,
                                                                      visible_evidence, slow=True)
                        if second:  # the rewritten answer against the same second sample
                            from eai.answer.checks import add_unstable
                            from eai.answer.claims import unstable_claims

                            citations["checks"]["second_sample"] = second
                            add_unstable(citations["checks"], unstable_claims(raw, second))
                        citations["unknown_names"] = citations["checks"]["unknown_names"]
                        if enhance_evidence:
                            merge_into_support(citations)
                    if enhance_evidence and self.graph is not None:
                        diagram = await asyncio.to_thread(self._diagram, question, answer, sources, discovery)
        yield "done", {
            "guard": guarded if guard is not None else None, "final_text": answer,
            "diagram": diagram,
            "memory": memory.used() if memory is not None else None,
            "citations": citations,
            "model": model_name if direct_answer is None else 'Indexed sources',
            "prompt": f"{template.id}@v{template.version}",
            "elapsed_ms": int((time.perf_counter() - t0) * 1000),
            # which model actually served the answer, its token use and the cost OpenRouter reported
            "llm_call": call,
            **({'discovery': discovery, 'coverage': coverage, 'answer_mode': resolved} if enhance_evidence else {}),
            **({"evidence": visible_evidence} if include_evidence else {}),
        }
