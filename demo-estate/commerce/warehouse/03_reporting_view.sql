CREATE VIEW v_daily_sales AS
SELECT f.order_day, c.segment, COUNT(*) AS order_count,
       SUM(f.gross_cents - f.tax_cents - f.refund_cents) AS net_revenue_cents
FROM fact_sales AS f JOIN dim_customer AS c ON f.customer_id = c.customer_id
GROUP BY f.order_day, c.segment;
