-- Sample rows for the mini shop schema, in PostgreSQL syntax as the PetClinic scripts write them.
CREATE TABLE IF NOT EXISTS deliveries (
  id           SERIAL PRIMARY KEY,
  order_id     BIGINT REFERENCES orders (id),
  delivered_on DATE
);

INSERT INTO customers VALUES (1, 'Ada Lovelace', 'ada@example.com', '555-0100');
INSERT INTO customers VALUES (2, 'Alan Turing', NULL, '555-0101');
INSERT INTO customers VALUES (3, 'Grace Hopper', 'grace@example.com', '555-0102') ON CONFLICT DO NOTHING;
INSERT INTO orders VALUES (10, 1, 25.50);
INSERT INTO orders VALUES (11, 1, 74.50);
INSERT INTO orders VALUES (12, 3, 10.00);
INSERT INTO deliveries VALUES (default, 10, '2024-01-15');
INSERT INTO deliveries VALUES (default, 11, '2024-01-28');
INSERT INTO deliveries VALUES (default, 12, '2024-02-03');

CREATE VIEW reporting.v_deliveries_by_month AS
SELECT date_trunc('month', d.delivered_on) AS delivery_month, COUNT(*) AS deliveries
FROM deliveries d
GROUP BY date_trunc('month', d.delivered_on);
