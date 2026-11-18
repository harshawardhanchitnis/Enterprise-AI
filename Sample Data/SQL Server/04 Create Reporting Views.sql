IF DB_NAME() <> N'CedarlineTempSample'
    THROW 50000, N'Select the dedicated CedarlineTempSample database first.', 1;

SET XACT_ABORT ON;

BEGIN TRANSACTION;

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_date] AS
SELECT date_key, year_no, month_no, month_label, quarter_no FROM [dw].[dim_date];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_region] AS
SELECT region_id, region_name FROM [dw].[dim_region];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_plan] AS
SELECT plan_id, plan_name, service_tier, download_mbps FROM [dw].[dim_plan];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_channel] AS
SELECT channel_id, channel_name FROM [dw].[dim_channel];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_priority] AS
SELECT priority_id, priority_name, target_minutes FROM [dw].[dim_priority];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_sales] AS
SELECT line_id, order_id, date_key, region_id, plan_id, channel_id, order_status, quantity, CAST(gross_cents / 100.0 AS DECIMAL(20,2)) AS gross_usd, CAST(discount_cents / 100.0 AS DECIMAL(20,2)) AS discount_usd, CAST(net_cents / 100.0 AS DECIMAL(20,2)) AS net_usd FROM [dw].[fact_sale_line];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_billing] AS
SELECT invoice_id, date_key, region_id, plan_id, invoice_status, CAST(subtotal_cents / 100.0 AS DECIMAL(20,2)) AS subtotal_usd, CAST(tax_cents / 100.0 AS DECIMAL(20,2)) AS tax_usd, CAST(gross_cents / 100.0 AS DECIMAL(20,2)) AS gross_usd, CAST(applied_cents / 100.0 AS DECIMAL(20,2)) AS applied_usd, CAST(credit_cents / 100.0 AS DECIMAL(20,2)) AS credit_usd, CAST(outstanding_cents / 100.0 AS DECIMAL(20,2)) AS outstanding_usd FROM [dw].[fact_invoice];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_tickets] AS
SELECT ticket_id, date_key, region_id, priority_id, category, resolved, resolution_minutes, met_target, satisfaction_score FROM [dw].[fact_ticket];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_outages] AS
SELECT outage_id, date_key, region_id, network_node_id, cause, planned, duration_minutes, affected_customers, customer_minutes FROM [dw].[fact_outage];';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_sales_month_region] AS
SELECT d.month_label, f.region_id, COUNT(DISTINCT f.order_id) AS completed_orders, SUM(f.net_usd) AS net_usd
FROM [bi].[v_sales] f JOIN [dw].[dim_date] d ON d.date_key = f.date_key
WHERE f.order_status = ''Completed''
GROUP BY d.month_label, f.region_id;';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_billing_month_region] AS
SELECT d.month_label, f.region_id, COUNT(*) AS invoices, SUM(f.gross_usd) AS gross_usd, SUM(f.applied_usd) AS applied_usd, SUM(f.credit_usd) AS credit_usd, SUM(f.outstanding_usd) AS outstanding_usd
FROM [bi].[v_billing] f JOIN [dw].[dim_date] d ON d.date_key = f.date_key
GROUP BY d.month_label, f.region_id;';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_tickets_month_region] AS
SELECT d.month_label, f.region_id, COUNT(*) AS tickets, SUM(f.resolved) AS resolved, AVG(f.resolution_minutes * 1.0) AS avg_resolution_minutes, SUM(COALESCE(f.met_target, 0)) AS met_target
FROM [bi].[v_tickets] f JOIN [dw].[dim_date] d ON d.date_key = f.date_key
GROUP BY d.month_label, f.region_id;';

EXEC sys.sp_executesql N'CREATE VIEW [bi].[v_outages_month_region] AS
SELECT d.month_label, f.region_id, COUNT(*) AS outages, SUM(CASE WHEN f.planned = 0 THEN 1 ELSE 0 END) AS unplanned, SUM(f.customer_minutes) AS customer_minutes
FROM [bi].[v_outages] f JOIN [dw].[dim_date] d ON d.date_key = f.date_key
GROUP BY d.month_label, f.region_id;';

COMMIT TRANSACTION;
