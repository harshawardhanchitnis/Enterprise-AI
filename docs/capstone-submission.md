# Capstone submission and viva

Use [the one-command start](../README.md#start-the-capstone-stack) for the review. The data comes from public and synthetic samples. [Source provenance](../demo-estate/LICENSES.md) · [Dataset inventory](../datasets/README.md)

## Architecture

```mermaid
flowchart TD
    U["Browser: select a system and ask"] --> F["FastAPI: roles, input guard, streamed events"]
    F --> R["Scoped retrieval: BM25, Qdrant, fusion, reranker"]
    F --> A["LangGraph: supervisor, specialists, verifier"]
    R --> E["Citable passages and dependency graph"]
    A --> H["Permission and budget hooks"]
    H --> M["Four authenticated MCP HTTP services"]
    M --> E
    M --> D["Read-only sample databases"]
    A --> P["Exact-payload approval for change tickets"]
    P --> W["Mock tracker and audit store"]
    F --> O["Prometheus metrics and metadata-only traces"]
    A --> O
    O --> G["Grafana dashboard and trace explorer"]
    I["One-time bootstrap: fetch, install, index and seed"] --> E
    I --> D
```

## Numbered walkthrough

1. Open the web app and sign in with the generated developer/data user. Select Cedarline in **Search in**. Ask what one row in `dw.fact_sale_line` means. Open a citation and check the definition in the excerpt.
2. Ask for the Collection Rate for West Hills in Q2 2025. Read the date and region filters in the generated SQL. Compare with the independently checked 88.531580% for this sample.
3. Open **Data flow** for Cedarline. Trace from a source table through the warehouse and a reporting view to the model and visual. Switch to PetClinic and inspect the column-impact evidence for `owners.telephone`.
4. Open **Agent team**. Ask about the same impact and let the team propose a mock change ticket. Use the approver account to inspect the exact payload. Edit it and show the original approval is void. Approve the revised payload and resume the run. Check the audit record and ticket count.
5. Show the operations dashboard and the trace for a recent run. Demonstrate the API-down alert with the local review stack, then restore the API and show recovery.
6. Present the E1–E4 results alongside their limitations. Show one case where the verifier or safety controls still fell short.

## Submission files

| Item | Location |
| --- | --- |
| README and startup | [README](../README.md) |
| Clean-machine install | [MacBook result and evidence](deployment.md#clean-install-on-a-macbook-23-november-2026) · [failed and replayed CI gate](deployment.md#development-evaluation-gate) |
| Architecture and numbered walkthrough | This page and [agent workflow](agent-graph.md) |
| Threat model and memory policy | [One-page threat model](submission/threat-model.pdf) · [one-page memory policy](submission/memory-policy.pdf) |
| Evaluation report and experiment log | [Evaluation report](submission/evaluation-report.pdf) · [configuration results](evaluation-report.md#6-held-out-results) · [Gemini results](gemini-flash-lite-evaluation.md) · [experiment log](experiment-log.md) |
| Contributions | [Contribution log](submission/contribution-log.md) |
| Viva slides | [Review slides](submission/viva-slides.pdf) |
| Backup recording | `Enterprise AI - Backup Demo.mp4` in the delivery folder. This earlier app recording covers the core demonstration through the security section. |

Each team member should be ready to explain their part, redraw the architecture and distinguish the decisions made by models, code and people.
