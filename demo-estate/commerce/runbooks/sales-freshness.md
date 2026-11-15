# Commerce sales freshness runbook

The Commerce warehouse load is scheduled daily at 02:30. Its first step calls the CommerceDaily SSIS package. The second checks daily sales through dbo.VerifySales. The report expects a successful run within 24 hours.

For a stale report, inspect the latest job outcome and then the latest success. Check the landing file, rejected refund and customer records, and the approved daily sales view. The Finance Review and Commerce Operations workspaces share the Commerce Sales Model.

The catalogue's recorded job outcomes are synthetic. The SQLite warehouse is rebuilt from seed and load scripts independently of those historical records. The newest replay wins by ingest sequence. Missing refunds and unknown customer IDs are excluded. Review the number of rejected rows before relying on the net revenue result.

Net revenue is gross value less included tax and recorded refunds. The daily reporting view joins to the existing customer dimension. Units are USD cents.

## File arrival and daily checks

Before the 02:30 load, check that the expected input file exists and was updated within the agreed window. `scripts/check-arrival.ps1` is a read-only example for an operator; indexing it does not execute it. Compare distinct arrived order IDs with `arrival_manifest` so duplicate replays cannot disguise a missing order. The synthetic 13 November arrival is one order short.

Run the quality checks after landing and after the warehouse load. Investigate missing orders, duplicate keys, unknown customers and NULL refunds before trusting a report. The warehouse's duplicate check must pass. A failed input check can affect either report because both use the shared model; invalid rows may have been excluded, so inspect the loaded facts before declaring an incorrect report total.

## Alerts and investigation

Treat a missing/stale file, an input-quality failure or a freshness age above 24 hours as an investigation trigger. These checks display results when requested; no notification delivery service is configured. Follow the failed check's linked assets, potentially affected reports and runbook. Inspect the latest job outcome, the last successful completion, file arrival, rejected rows, warehouse row counts and reporting view in that order. Record findings before rerunning a production job; this assistant does not start production jobs.
