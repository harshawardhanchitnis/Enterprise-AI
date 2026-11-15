-- Synthetic orders include a replay of order 1002, a missing refund value and an unknown customer.
INSERT INTO dim_customer (customer_id, segment) VALUES (1, 'Retail'), (2, 'Wholesale');
-- The second file is deliberately one distinct order short of its expected arrival manifest.
INSERT INTO arrival_manifest (order_day, expected_orders) VALUES ('2026-11-12', 2), ('2026-11-13', 4);
INSERT INTO landing_orders (ingest_seq, order_id, customer_id, order_day, gross_cents, tax_cents, refund_cents) VALUES
    (1, 1001, 1, '2026-11-12', 12000, 2000, 0),
    (2, 1002, 2, '2026-11-12', 24000, 4000, 0),
    (3, 1002, 2, '2026-11-12', 24000, 4000, 3000),
    (4, 1003, 1, '2026-11-13', 6000, 1000, 0),
    (5, 1004, 1, '2026-11-13', 3600, 600, NULL),
    (6, 1005, 99, '2026-11-13', 2400, 400, 0);
