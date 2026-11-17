# Dataset portability validation — 17 November 2026

The implementation uses configured system names, indexed assets, sandbox schemas and lookup metadata. Cedarline-specific asset mappings live in the optional example configuration and demonstration declarations, not in the diagram or SQL verification code.

## Checks completed

- The Python suite passed 407 tests, with three optional tests skipped. Ruff passed.
- The Angular production build passed; all 19 frontend tests passed.
- Local Qwen 3.5 9B through Ollama answered four frozen Cedarline SQL regression questions with the reference rows: January 2025 East Reach completed orders and net sales (20; $1,940.00), April 2025 North Ridge outstanding balance ($632.34), March 2025 unresolved tickets (9), and August 2025 South Basin unplanned outages (2). These were regression checks after development, not an independent held-out accuracy estimate.
- A different logistics schema used text depot keys, not numeric region IDs. Its River Crossing question resolved key `RC` and returned 19 cartons. Unit checks reject missing, incorrect, ambiguous and exclusion filters, and exercise query repair before execution.
- Ask returned inline graph diagrams for both Cedarline and CommerceOps. Follow-up diagram requests used server conversation memory. Selecting another estate blocked a Cedarline asset trace.
- Cedarline's Outstanding Balance visual traced through its DAX measure, model, declared snapshot provenance, reporting view, warehouse fact and invoice source. Unrelated support-ticket inputs were excluded. A separate logistics test checks SQL statement separation in both upstream and downstream traces.
- The local model reviewer rejected a claim of 100 source tables when its cited excerpt contained only one campaign table definition. It accepted a report-page answer supported by its cited excerpts. A scripted API test verifies the one-correction path.
- Both Cedarline metric definitions loaded and the invoice balance reconciliation check passed.

## Interpretation and limits

An inline diagram contains indexed assets and edges. It cannot discover an unindexed estate or manufacture a missing data flow. The existing supported connectors determine which file formats can be ingested. Lookup verification requires dataset registration and currently proves simple inclusion equality for one exact display value per configured dimension; it does not prove arbitrary business logic, dates, complex predicates or aggregations correct. Unsupported predicates fail conservatively.

The citation support check is a model review against the exact cited excerpts; it can make mistakes and adds model latency. Unavailable or malformed reviewer output is labelled unchecked. The numerical answer indicator says **numbers traced** because matching result values alone does not prove the SQL answers the intended business question.

Power BI snapshot edges are declared, possible links with evidence. They establish provenance of the supplied embedded snapshots, not a verified live SQL Server connection or successful Power BI Desktop refresh. Live service and Desktop integration verification remain separate work.

See `docs/dataset-onboarding.md` for configuring another estate. Local raw acceptance output is kept outside Git at `data/portability-run/verification.json` in the feature worktree. Earlier E1/E2/E4 scores have not been replaced or reinterpreted by these regression checks.
