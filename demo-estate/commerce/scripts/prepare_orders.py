"""Example producer used as indexed evidence. Connections are provided by the caller."""

import pandas as pd
import requests


def land_orders(connection):
    """Append an approved CSV to the landing table of the supplied connection."""
    orders = pd.read_csv("drops/orders.csv")
    orders.to_sql("landing_orders", connection, schema="dbo", if_exists="append", index=False)


def collect_fulfilment():
    """Read the inbound file and look up fulfilment status from the demo HTTP contract."""
    rows = pd.read_csv("drops/fulfilment.csv")
    return rows


def status():
    """A fixed endpoint is visible in static source."""
    return requests.get("https://fulfilment.example.test/order-status", timeout=5)


def publish_tax_review(connection):
    """Prepare a review table and an optional file extract for analysts."""
    sales = pd.read_sql_query(
        "SELECT s.order_id, s.gross_cents, s.tax_cents FROM dbo.fact_sales AS s", connection
    )
    customers = pd.read_sql_query(
        "SELECT f.order_id, c.segment FROM dbo.fact_sales AS f JOIN dbo.dim_customer AS c "
        "ON f.customer_id = c.customer_id", connection
    )
    review = sales.merge(customers, on="order_id").rename(columns={"tax_cents": "included_tax_cents"})
    review.to_sql("tax_review", connection, schema="dbo", if_exists="replace", index=False)
    review.to_csv("exports/tax-review.csv", index=False)


def inspect_custom_query(connection, query):
    """The caller chooses the statement, so the source cannot prove a target."""
    return pd.read_sql_query(query, connection)
