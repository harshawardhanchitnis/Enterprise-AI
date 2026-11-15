CREATE TABLE landing_orders (
    ingest_seq INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    customer_id INTEGER NOT NULL,
    order_day VARCHAR(10) NOT NULL,
    gross_cents BIGINT NOT NULL,
    tax_cents BIGINT NOT NULL,
    refund_cents BIGINT
);

CREATE TABLE arrival_manifest (
    order_day VARCHAR(10) PRIMARY KEY,
    expected_orders INTEGER NOT NULL
);

CREATE TABLE staging_orders (
    ingest_seq INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL,
    customer_id INTEGER NOT NULL,
    order_day VARCHAR(10) NOT NULL,
    gross_cents BIGINT NOT NULL,
    tax_cents BIGINT NOT NULL,
    refund_cents BIGINT
);

CREATE TABLE dim_customer (
    customer_id INTEGER PRIMARY KEY,
    segment VARCHAR(40) NOT NULL
);

CREATE TABLE fact_sales (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES dim_customer(customer_id),
    order_day VARCHAR(10) NOT NULL,
    gross_cents BIGINT NOT NULL,
    tax_cents BIGINT NOT NULL,
    refund_cents BIGINT NOT NULL
);
