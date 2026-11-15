# Sales reporting glossary

These definitions apply to the synthetic CommerceOps estate. Other systems need their own reviewed definitions.

## Order grain and replay

One fact row represents one order. `order_id` is the business key. A later `ingest_seq` replaces an earlier landed version; replay rows must not double count revenue. Invalid latest versions are excluded rather than silently replaced with older valid rows.

## Gross, tax, refunds and net revenue

All money is in integer USD cents. Gross includes tax. Net revenue equals gross minus included tax minus recorded refunds. Refunds are amounts excluded from revenue under this sample's convention; taxes must not be subtracted twice. Zero refund is known zero; NULL refund means unknown and is excluded. A fully refunded order contributes zero. A valid zero-value order is included in order counts.

## Customer and reporting grain

The approved join is `fact_sales.customer_id = dim_customer.customer_id`. Dimension keys are unique, preventing revenue multiplication. Unknown customers are excluded and flagged by a check. Reporting rows are grouped by day and customer segment; aggregate those rows when computing the full-period metric.

## Freshness and alerts

Freshness is measured from the last successful job completion, including when a later attempt failed. Missing history means unknown. The sample targets 24 hours. Synthetic history is evaluated at its declared snapshot time; quality queries execute at the current time. A failed input check identifies a potential report impact, not proof that invalid rows entered the warehouse.

## Shared semantic model

Commerce Sales and Revenue Review use one semantic model across two synthetic workspaces. One model definition can therefore affect both reports. Workspace inventory identifiers are synthetic, not evidence of a tenant deployment.
