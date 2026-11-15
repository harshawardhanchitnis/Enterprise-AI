-- Local replay of the data-movement steps. The sandbox rebuild runs these in a transaction.
INSERT INTO staging_orders (ingest_seq, order_id, customer_id, order_day, gross_cents, tax_cents, refund_cents)
SELECT ingest_seq, order_id, customer_id, order_day, gross_cents, tax_cents, refund_cents
FROM landing_orders;

INSERT INTO fact_sales (order_id, customer_id, order_day, gross_cents, tax_cents, refund_cents)
SELECT s.order_id, s.customer_id, s.order_day, s.gross_cents, s.tax_cents, s.refund_cents
FROM (
    SELECT staging_orders.*, ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY ingest_seq DESC) AS latest
    FROM staging_orders
) AS s
JOIN dim_customer AS c ON s.customer_id = c.customer_id
WHERE s.latest = 1 AND s.refund_cents IS NOT NULL
  AND s.gross_cents >= s.tax_cents + s.refund_cents AND s.tax_cents >= 0 AND s.refund_cents >= 0;
