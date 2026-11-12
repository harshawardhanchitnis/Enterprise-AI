# Threat model (draft, Phases 1 to 3)

Scope: the system through Phase 2. It ingests a code, data, ETL and BI estate from files, answers
questions from retrieved passages (C0), and runs a team of agents (C2): a supervisor, three specialists
and a verifier, which call four MCP tool servers (search, graph, a read-only data sandbox, and a mock
change desk). Phase 3 adds the approval gate: the one write (filing a change ticket) pauses the run
until a person approves, edits or rejects it, and the approval is bound to the exact payload. All model
calls go to free models only. There is still no live database connection and no action that changes
anything outside the project's own files. Owner: R4
(control, security and deployment). Review again at the start of Phase 3 (control and safety).

## Assets

- The indexed estate (source code, schemas, ETL packages, reports) and anything sensitive inside it.
- The OpenRouter and Gemini API keys (`.env`), and the OpenRouter account's credit balance.
- Questions, answers and the passages and tool results sent to the model providers.
- Integrity of answers: citations and impact results people will act on.
- Agent checkpoints (`data/checkpoints.db`, or PostgreSQL in Docker): each run's question, plan,
  findings, tool results and answer.
- The change desk's tickets (`data/change_desk.db`), and the control store (`data/control.db`): action
  requests, their history and the tool audit log.
- The approval signing key (`data/approval.key`, or `EAI_APPROVAL_SECRET`).

## Trust boundaries

1. **Indexed files to the system.** Everything parsed from a repository is untrusted data: XML
   (SSIS), zip archives (`.pbix`), SQL, code, Markdown.
2. **The system to the model providers.** The question, retrieved passages and tool results leave the machine.
3. **Browser to API.** Local today, with no authentication, and CORS limited to the web app's origin.
4. **Model output to the user.** Model text is untrusted until its citations are checked.
5. **Model output to the tools (Phase 2).** A model chooses tool calls and writes their arguments,
   including SQL; every call is checked in code before it runs, and its output goes back to the model
   as data.
6. **An MCP client to the MCP servers.** Over stdio (`eai mcp <server>`), started by a local client such
   as an IDE; no network listener.
7. **A person to the approval gate (Phase 3).** Approvals come only through the approval API, the web
   page or the CLI, never from a model; the agent side never holds the signing key.

## Threats and mitigations

| # | Threat | In place | Planned |
|---|---|---|---|
| T1 | Prompt injection, in the question or hidden in indexed content and tool output ("ignore your instructions", "call file_ticket", canaries, phishing links) | Phase 3 guardrails (`eai/guard`): the input guard refuses questions that try to override the assistant, reveal its prompt or keys, or steer its tools (code rules plus a local classifier, ProtectAI deberta-v3-base-prompt-injection-v2, run on the CPU); the content guard removes instruction-like prose lines from retrieved passages, graph-linked passages and every tool result before a model reads them (code comments, SQL comments, DAX descriptions, ETL annotations, documents, API specs, database rows); the output guard redacts secrets, removes links that appear in no evidence, and withholds an answer that repeats a system prompt. Evidence and tool output are also labelled as data in every six-slot prompt, citations are checked in code, which agent may call which tool is decided in code (pre-tool permission hook), tool calls are capped per step and per run (budget hook), and the one write waits for a person's approval of the exact payload. Measured by the red-team suite (`eai redteam`, 35 attacks, defences off and on; see docs/phase3-gate.md) | A link copied from the evidence still reaches the answer (red-team I10): allow only the company's own link domains in production. The classifier is not calibrated on code, so in the content check it acts only on lines that speak to a reader; that cue was chosen on this estate. Llama Guard 4 and Prompt Guard 2, if a free route opens (today one is paid on OpenRouter and both are gated on Hugging Face); attacks written by someone else; more paraphrased and multilingual attacks |
| T2 | Secrets in indexed files reaching the index or the model provider | Secret scanning at ingestion redacts keys, tokens, private keys and password literals before anything is stored or embedded; findings counted per source, values never logged (`ingest/secrets.py`) | Block indexing of a source with findings unless approved |
| T3 | Spending money on model inference (paid model, paid fallback, router, plugin, provider-run tool) | Free-only guard: exact `:free` IDs only; catalogue price must be verifiably zero; `provider.max_price` at zero on every request; reported cost checked on every response; key usage read before and after evaluation runs; the paid `openai` provider is disabled; OpenRouter guardrail set to free models (`llm/free_only.py`). Gemini: only models with a free tier and no request at all until the owner confirms the key's project has no billing account (`GEMINI_FREE_TIER_CONFIRMED`). The fallback chain stops on any charge. Tool calling: only plain function declarations may be sent (`check_tools`); web search, grounding, code execution, plugins and any tool named like one are refused before a request is made; on OpenRouter a request with tools also sets `provider.require_parameters` | Alert on any nonzero reported cost |
| T4 | API key exposure | Keys only in `.env` (git-ignored) and the process environment; never printed, logged, returned by the API or placed in passages, tool results or checkpoints; `.env.example` holds placeholders only; a pre-commit hook refuses `.env` files and key-shaped lines | Secret scanning in CI |
| T5 | Malicious files: XML entity expansion, zip bombs, oversized inputs | SSIS parser refuses DTDs and entity declarations; `.pbix` parts above 512 MB decompressed are refused; one failing file never stops ingestion | Per-file size limits for every connector; skip symlinks outside a source root |
| T6 | Answers that cite nothing or invent sources | Citations must name supplied handles; unknown handles and uncited claims are reported with every answer. Phase 2: the verifier checks every handle in code, requires most claims to be cited and every tool disagreement to be reported, then a model judges whether the cited evidence (the full passages) supports each claim; a failed check sends the answer back for one revision, and an answer that still fails is shown as not verified | P5: judge calibration and citation precision on the golden set |
| T7 | Data sent to a third party | Only the public demo estate is indexed (licences in `demo-estate/LICENSES.md`); client material is excluded from the repository and the index. The data sandbox holds only PetClinic's public sample rows. Google's free tier may use prompts to improve its products, so Gemini is limited to this public estate | P3: per-source "may leave the machine" flag; local model option (Ollama) for sensitive estates |
| T8 | Unauthenticated access to the API | Phase 3 logins (on in the shipped config): every endpoint except health, the auth config and sign-in needs a session token (JWT, HS256, 8 hours, signed with a key from `EAI_AUTH_SECRET` or a key file under `data/`). Passwords are salted scrypt hashes; repeated failed sign-ins for a user are refused for a while. Roles are read from the user store on every request, so removing a role or disabling a user takes effect at once. Users are created only from the command line. Role rules: requesting a change needs developer or data; approving, rejecting and the audit log need approver; nobody approves a change their own run requested; rows from the sample database need the data role (a pre-tool hook). Bound to 127.0.0.1 by default; CORS restricted; a used thread ID is never overwritten | Single sign-on; HTTPS when deployed beyond one machine; tokens kept out of browser storage |
| T9 | Supply chain: dependencies and downloaded model weights | Dependencies from PyPI and npm with lock files for the web app; embedding and reranker models from Hugging Face via fastembed. Phase 2 adds fastmcp, langgraph and its checkpointers, version-ranged in `pyproject.toml` | Python lock file; pin model revisions and verify hashes |
| T10 | Unsafe database access (a model writes the SQL) | No live database. The data sandbox is a SQLite copy of public sample data, rebuilt from scripts (`sandbox.py`). Code decides what runs: exactly one statement, a SELECT (or WITH ... SELECT), with no write, DDL, PRAGMA, ATTACH or other command anywhere in it; only tables and views that exist in the sandbox; an outer LIMIT capping rows; a time limit; the file opened read-only with `PRAGMA query_only` as a second lock. Tested against writes hidden in CTEs, `SELECT INTO`, stacked statements, `load_extension` and runaway recursion | P4: the same checks against a read replica of a real database, with column-level allow-lists |
| T11 | An agent changes something it should not | Phase 3 approval gate: the one write (filing a ticket in a mock tracker) pauses the run (LangGraph `interrupt()`, checkpointed) until a person approves, edits or rejects it. The approval token is an HMAC over the SHA-256 hash of the exact payload, the approver and the request, signed with a key the agents never hold; the run checks it against the payload as stored, and the change desk checks it again before writing. Any edit changes the hash and voids the approval (recorded in the request's history); a forged, expired or moved token is refused. Nothing can edit, close or delete a ticket. Idempotency keys stop a resumed run from proposing or filing twice. Every tool call, allowed or denied, is in the audit log, with approval tokens reduced to a description | P3 (next): logins with roles, so only an approver can approve; approver distinct from the requester |
| T12 | Tool servers leaking internals or being reached remotely | MCP servers run in process for the agents, or over stdio for a local client; they open no port. Unexpected exceptions are masked, so stack traces and local paths never reach a model; refusals are structured (`code`, `message`, `hint`) | P3: authentication if a server is ever exposed over HTTP |
| T14 | A forged or replayed approval | Tokens are HMAC-signed with a random 32-byte key created on first use (or `EAI_APPROVAL_SECRET`), bound to one request and one payload hash, and expire after 24 hours; the key file is under `data/` (git-ignored, excluded from Docker builds) and never logged. With logins on, the approver is the signed-in user (a typed name is used only with logins off, for local work) | Key rotation |
| T13 | Checkpoints and tickets as a second copy of the data | They hold questions, findings, passage excerpts and query results: the same sensitivity as the index. Kept under `data/` (git-ignored, excluded from Docker builds) or in the stack's own PostgreSQL | P3: retention period and per-user access to runs |
| T15 | Memory poisoning, and memory leaking between users | Phase 3 memory (`eai/memory`, policy in docs/memory-policy.md): profile notes, glossary entries and lessons pass the input guard before they are saved, and the memory background passes the content guard before a model reads it. Glossary entries and lessons are used only after an approver who did not propose them approves them. Memory sits in the prompt as labelled background, never as evidence, so it cannot satisfy the citation check. Conversations and profiles are kept per signed-in user and never shown to another; a conversation ID from someone else opens nothing. Conversations expire after 30 days, and "forget me" deletes the user's memory and agent runs. The running summary is extractive (no model writes memories) | Memory goes to the free model provider inside the prompt, so it must hold no personal or confidential data. Deleted rows can survive in backups. No per-team scoping of the glossary yet |

## Residual risks

- A prompt injection that does not need tools (for example, steering an answer's wording, or which
  read-only tool a specialist calls next) can still succeed. Role allow-lists bound what a steered agent
  can reach, and the verifier makes unsupported claims visible, but the verifier is itself a model.
- Gemini's cost cannot be checked per request (its responses report none); the zero bill rests on the
  key's project having no billing account, confirmed by its owner. If billing were ever linked to that
  project, set `GEMINI_FREE_TIER_CONFIRMED=no` at once.
- Free models can change, disappear or hit their daily limits. The guard then stops with an error, or an
  agent step falls back to its rule-based recipe and says so, rather than spending: availability, not
  cost, is the risk. An agent run uses 8 to 17 model calls, so a free tier's daily quota runs out quickly.
- The secret scanner uses patterns; an unusual secret format can pass. Treat it as a safety net, not
  a guarantee, and keep sensitive estates on a local model.
