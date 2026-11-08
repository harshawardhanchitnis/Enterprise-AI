CREATE VIEW reporting.v_customer_phones AS
SELECT c.full_name, c.phone
FROM customers c;

CREATE VIEW reporting.v_order_totals AS
SELECT c.full_name, SUM(o.total) AS lifetime_total
FROM orders o
JOIN customers c ON c.id = o.customer_id
GROUP BY c.full_name;
