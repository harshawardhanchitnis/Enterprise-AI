IF DB_NAME() <> N'CedarlineTempSample'
    THROW 50000, N'Select the dedicated CedarlineTempSample database first.', 1;

SELECT COUNT(*) AS source_tables FROM sys.tables WHERE schema_id = SCHEMA_ID('src');

SELECT COUNT(*) AS warehouse_tables FROM sys.tables WHERE schema_id = SCHEMA_ID('dw');

SELECT COUNT(*) AS reporting_views FROM sys.views WHERE schema_id = SCHEMA_ID('bi');

SELECT SUM(completed_orders) AS completed_orders, SUM(net_usd) AS completed_net_sales_usd FROM [bi].[v_sales_month_region];

SELECT SUM(gross_usd) AS gross_billed_usd, SUM(applied_usd) AS cash_applied_usd, SUM(outstanding_usd) AS outstanding_usd FROM [bi].[v_billing_month_region];

SELECT SUM(resolved) AS tickets_resolved FROM [dw].[fact_ticket];

SELECT SUM(unplanned) AS unplanned_outages FROM [bi].[v_outages_month_region];

SELECT COUNT(*) AS invoice_balance_errors FROM [dw].[fact_invoice] WHERE outstanding_cents < 0 OR outstanding_cents <> gross_cents - applied_cents - credit_cents;

SELECT month_label, region_id, completed_orders, net_usd FROM [bi].[v_sales_month_region] ORDER BY month_label, region_id;
