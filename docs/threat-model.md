# Threat model (draft, Phase 1)

Scope: the Phase 1 system. It ingests a code, data, ETL and BI estate from files, answers questions
from retrieved passages (optionally with a free OpenRouter model), and runs a read-only impact graph.
It has no agents, tools, write actions or live database connections yet. Owner: R4 (control, security
and deployment). Review again at the start of Phase 2 (tools and agents) and Phase 3 (control and safety).

## Assets

- The indexed estate (source code, schemas, ETL packages, reports) and anything sensitive inside it.
- The OpenRouter API key (`.env`), and the account's credit balance.
- Questions, answers and the passages sent to the model provider.
- Integrity of answers: citations and impact results people will act on.

## Trust boundaries

1. **Indexed files to the system.** Everything parsed from a repository is untrusted data: XML
   (SSIS), zip archives (`.pbix`), SQL, code, Markdown.
2. **The system to OpenRouter.** The question and the retrieved passages leave the machine.
3. **Browser to API.** Local today, with no authentication, and CORS limited to the web app's origin.
4. **Model output to the user.** Model text is untrusted until its citations are checked.

## Threats and mitigations

| # | Threat | In place (Phase 1) | Planned |
|---|---|---|---|
| T1 | Prompt injection hidden in indexed content ("ignore your instructions…") | Evidence is fenced as data in the six-slot prompt, with a reminder after it; citations are checked in code; the model has no tools and cannot act | P3: Prompt Guard on input, red-team suite of 30+ attacks including injections in code comments and docs |
| T2 | Secrets in indexed files reaching the index or the model provider | Secret scanning at ingestion redacts keys, tokens, private keys and password literals before anything is stored or embedded; findings counted per source, values never logged (`ingest/secrets.py`) | Block indexing of a source with findings unless approved |
| T3 | Spending money on model inference (paid model, paid fallback, router, plugin) | Free-only guard: exact `:free` IDs only; catalogue price must be verifiably zero; `provider.max_price` at zero on every request; reported cost checked on every response; key usage read before and after evaluation runs; the paid `openai` provider is disabled; OpenRouter guardrail set to free models (`llm/free_only.py`). Gemini: only models with a free tier, no tools or grounding, and no request at all until the owner confirms the key's project has no billing account (`GEMINI_FREE_TIER_CONFIRMED`). The fallback chain stops on any charge | Alert on any nonzero reported cost |
| T4 | API key exposure | Key only in `.env` (git-ignored) and the process environment; never printed, logged, returned by the API or placed in passages; `.env.example` holds placeholders only | Secret scanning in CI (pre-commit) |
| T5 | Malicious files: XML entity expansion, zip bombs, oversized inputs | SSIS parser refuses DTDs and entity declarations; `.pbix` parts above 512 MB decompressed are refused; one failing file never stops ingestion | Per-file size limits for every connector; skip symlinks outside a source root |
| T6 | Answers that cite nothing or invent sources | Citations must name supplied passage handles; unknown handles and uncited claims are reported with every answer; no model means an extractive answer only | P5: judge calibration and citation precision on the golden set |
| T7 | Data sent to a third party | Only the public demo estate is indexed (licences in `demo-estate/LICENSES.md`); client material is excluded from the repository and the index. Google's free tier may use prompts to improve its products, so Gemini is limited to this public estate | P3: per-source "may leave the machine" flag; local model option (Ollama) for sensitive estates |
| T8 | Unauthenticated access to the API | Bound to 127.0.0.1 by default; CORS restricted | P3: JWT sessions with roles (developer, data, approver) |
| T9 | Supply chain: dependencies and downloaded model weights | Dependencies from PyPI and npm with lock files for the web app; embedding and reranker models from Hugging Face via fastembed | Python lock file; pin model revisions and verify hashes |
| T10 | Unsafe database access | None: Phase 1 never connects to a live database | P4: read-only, allow-listed SQL with row caps for verified data answers |

## Residual risks

- A prompt injection that does not need tools (for example, steering an answer's wording) can still
  succeed. Citation checks make unsupported claims visible but do not prove the cited passage supports
  the claim; that needs the Phase 5 judge.
- Gemini's cost cannot be checked per request (its responses report none); the zero bill rests on the
  key's project having no billing account, confirmed by its owner. If billing were ever linked to that
  project, set `GEMINI_FREE_TIER_CONFIRMED=no` at once.
- Free models can change or disappear. The guard then stops with an error rather than spending, so
  availability, not cost, is the risk.
- The secret scanner uses patterns; an unusual secret format can pass. Treat it as a safety net, not
  a guarantee, and keep sensitive estates on a local model.
