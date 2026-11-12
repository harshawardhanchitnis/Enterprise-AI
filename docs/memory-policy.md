# Memory policy

What the assistant keeps between questions, who can see it, how long it is kept, and how to delete it.
The code is `src/eai/memory/service.py`; the settings are the `memory:` block of `config/settings.yaml`.

## What is kept

| What | Written by | Seen by | Kept for |
|---|---|---|---|
| **Your conversations**: the last 3 turns word for word, and a running summary of older turns | the assistant, after each answer that was not refused | you only | 30 days after the last turn |
| **Your profile**: a default system, brief or detailed answers, up to 10 short notes | you only, on the Memory tab | you only | until you change it or ask to be forgotten |
| **Team glossary**: terms and what they mean here ("DW" = WideWorldImportersDW) | proposed by a developer, data or approver user | every signed-in user | until an approver removes it |
| **Lessons**: short team knowledge ("front-desk numbers come from v_owner_contacts") | proposed by a developer, data or approver user | every signed-in user | until an approver removes it |

With logins off, everything is kept under one user, `local`.

**What memory never does:**
- **Infer things about you.** The profile holds only what you typed into it.
- **Ask a model to write memories.** The running summary is extractive: each older question, and the
  first line of its answer. Building it costs no model call and adds nothing the conversation did not
  say.
- **Act as evidence.** Memory goes into the prompt inside a `<background>` block labelled "from memory,
  not evidence". Claims in an answer still need citations to passages, and the citation check ignores
  memory.
- **Use a glossary entry or lesson before approval.** It is used only after an approver who did not
  propose it approves it, and approving needs the approver role.
- **Keep a refused question.** A question the guard refused is not remembered.

## How memory is used in an answer

For each question the server builds the memory context:
- **The conversation's last turns** replace the history the browser sent.
- **Follow-ups** ("which columns does it return?") get the subjects of the earlier turns added to the
  search. Subjects are code names in backticks, dotted names such as `analytics.v_owner_contacts`, and
  CamelCase names.
- **An approved glossary term** found in the question adds its meaning to the search terms and to the
  background.
- **Up to 3 approved lessons** that share at least two words with the question go into the background.
- **Your default system** scopes the search when you have not chosen a system for the question.

The done event of every answer says what memory added (turns, summary, profile, glossary terms,
lessons, search terms), and the Ask tab shows it under the answer.

## Memory poisoning

Memory is text that later reaches a prompt, so it is guarded twice:
- **On the way in.** Profile notes, glossary terms and meanings, and lessons pass the input guard (code
  rules plus the classifier). Text that looks like an instruction to the assistant is refused with
  "Memory holds facts about you and the estate, not instructions."
- **On the way out.** The background block passes the content guard before the model reads it, like
  any retrieved passage. A removal is recorded with passage `memory`.

Approval is the third check: nothing team-wide is used until a second person approves it.

## Where it is stored, and what leaves the machine

- **Locally:** SQLite at `data/memory.db`. **In Docker:** the PostgreSQL service, through LangGraph's
  store. The data folder is git-ignored.
- **Memory is part of the prompt.** The background block goes to the model with the question, and the
  model is a free model at OpenRouter or Gemini's free tier. Do not put personal or confidential details
  in profile notes, the glossary or lessons. Gemini may receive only the public demo estate. A
  confidential estate needs a model that runs locally, and that applies to its memory too.

## Forget me

The Memory tab's **Forget me** (type "forget me" to confirm), or `POST /api/memory/forget` with
`{"confirm": "forget me"}`:

| Deleted | Anonymised | Kept, and why |
|---|---|---|
| your profile; all your conversations; your glossary and lesson proposals still waiting for approval; your agent runs (their saved checkpoints and the record of who started them) | approved glossary entries and lessons you proposed or approved: your name becomes "(forgotten user)", and the team keeps the entry | the audit log of tool calls, the approval decisions with their approver, and filed change tickets. They are security records: who approved which change must survive a deletion request. The audit log can contain search text derived from your questions. |

Deleting one conversation (the Delete link on the Memory tab, or
`DELETE /api/memory/conversations/{id}`) removes it alone.

**Limits:**
- Backups and PostgreSQL's own files may keep deleted rows until they are rotated or vacuumed.
- Conversations past 30 days are deleted when they are next read and in a sweep at every API start.
  There is no timer in between.
- "Forget me" covers only memory and agent runs, not the sign-in account. `eai users disable <name>`
  stops an account from signing in; there is no command to delete one yet.

## The API

| Call | Who | What |
|---|---|---|
| `GET /api/memory` | any signed-in user | your profile, your conversations, your proposals |
| `PUT /api/memory/profile` | any signed-in user | set your profile (notes pass the input guard) |
| `DELETE /api/memory/conversations/{id}` | the conversation's owner | delete one conversation |
| `POST /api/memory/forget` | any signed-in user, for themselves | forget me |
| `GET /api/memory/glossary`, `GET /api/memory/lessons` | any signed-in user | entries, `?status=proposed\|approved` |
| `POST /api/memory/glossary`, `POST /api/memory/lessons` | developer, data or approver | propose (passes the input guard) |
| `POST /api/memory/{glossary\|lessons}/{key}/decide` | approver, not the proposer | `{"approve": true}` approves; `false` rejects and deletes |

`POST /api/chat` takes an optional `conversation_id`. Without one it starts a conversation and returns
the new ID in its done event.

## Turning it off

`memory.enabled: false` in `config/settings.yaml`, or `EAI_MEMORY=off`. Then the API keeps nothing, the
Memory tab is hidden, and the chat uses only the history the browser sends.

## Memory on vs off

`eai memory-eval` asks 7 scenarios twice: once with what memory would hold, once without. Add
`--answers` to ask the free model too. The results are in [phase3-gate.md](phase3-gate.md#memory-on-vs-off-12-november-2026).
