-- Shop schema; a semicolon inside a comment; must not split anything
CREATE TABLE customers (
  id            BIGINT PRIMARY KEY,
  full_name     TEXT NOT NULL,
  email_address TEXT,
  phone         TEXT DEFAULT 'n/a; unknown'
);

CREATE TABLE orders (
  id          BIGINT PRIMARY KEY,
  customer_id BIGINT REFERENCES customers (id),
  total       NUMERIC(10, 2)
);

CREATE INDEX idx_orders_customer ON orders (customer_id);

CREATE FUNCTION order_count(c BIGINT) RETURNS BIGINT AS $$
  SELECT COUNT(*) FROM orders WHERE customer_id = c;
$$ LANGUAGE sql;
