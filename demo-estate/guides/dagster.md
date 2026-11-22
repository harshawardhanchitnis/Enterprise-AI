# Dagster orders example onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-23` against the pinned Python and dbt files. No data owner has approved this guide yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

This is Dagster's "assets + dbt + Python" example: an orders pipeline that runs in Python, transforms in dbt and stores everything in a local DuckDB file. Start with `assets_dbt_python/definitions.py`. It lists every asset group, the two jobs, the two schedules, the freshness-check sensor and the resources (DuckDB, a file store for the model, the dbt command line).

The flow, end to end:

1. `raw_data.py` makes two Python assets, `users` (1,000 random users at four companies, about 0.2% flagged as test users) and `orders` (10,000 random orders). They are stored as `duckdb.raw_data.users` and `duckdb.raw_data.orders`.
2. dbt reads them as the sources `raw_data.orders` and `raw_data.users` (`models/sources.yml`). `orders_cleaned` adds `order_total = quantity * purchase_price`; `users_cleaned` drops test users.
3. `orders_augmented` joins orders to users to add `company`. `order_stats`, `sku_stats` and `company_stats` count orders and sum revenue; `daily_order_summary` renames `order_stats` for the forecast; `company_perf` and `top_users` rank companies and users by revenue.
4. `forecasting.py` reads `daily_order_summary`, fits an exponential curve (`order_forecast_model`, stored with the file IO manager, not in DuckDB), and writes `predicted_orders` for the next 30 days under `duckdb.forecasting`.
5. The dbt model `all_orders` reads that forecast back as the source `forecasting.predicted_orders`.

Sources: `assets_dbt_python/definitions.py`, `assets/raw_data.py`, `assets/dbt.py`, `assets/forecasting.py`, `dbt_project/models/sources.yml`, `dbt_project/models/**/*.sql`.

## Jobs, schedules and freshness

- `everything_everywhere_job` selects every asset and runs `@weekly`.
- `refresh_forecast_model_job` selects `order_forecast_model` and everything upstream of it, and runs `@daily`. It does not select `predicted_orders`, which is downstream of the model.
- A freshness check marks `predicted_orders` stale when it has not been updated for 2 days; the sensor runs that check even if the asset itself fails.
- dbt runs as one Dagster asset group through `dbt build` (`assets/dbt.py`). dbt models are keyed under `duckdb.dbt_schema`, sources under `duckdb`.

Sources: `assets_dbt_python/definitions.py`, `assets/dbt.py`, `assets/forecasting.py`.

## Traps that change the answer

- **`date` is a day of the month, not a date.** `orders_cleaned` computes `extract('day' from dt) as "date"`, a number from 1 to 31. `schema.yml` describes it as "The UTC day when this order was placed" with type timestamp, which does not match the SQL. So `order_stats`, `sku_stats`, `company_stats` and `daily_order_summary` group orders from different months into the same day number, and the forecast is fitted on those 31 groups.
- **Test users are removed from users, not from orders.** `users_cleaned` drops `is_test_user` rows, but `orders_cleaned` keeps every order. In `orders_augmented` (a left join) a test user's orders stay in with an empty `company`, so they count in `order_stats` and `sku_stats` but fall into a blank company in `company_stats`.
- **`company_perf` carries a comment saying it "doesn't really do anything"**: it re-sums `company_stats` by company.
- **`pct_revenue` in `top_users`** divides a user's revenue by `max(c.total_revenue)` of their company from `company_perf`, so it is a share of the company's revenue, not of all revenue.
- **The data is random.** `utils.random_data` draws new random orders on every run (dates from 2022-01-01 to the run time, skewed towards recent days), so no number is stable between runs. There is no database file in the index; answer with the logic, not with figures.

Sources: `dbt_project/models/cleaned/orders_cleaned.sql`, `cleaned/schema.yml`, `cleaned/users_cleaned.sql`, `analytics/*.sql`, `marketing/company_perf.sql`, `marketing/top_users.sql`, `assets_dbt_python/utils.py`.

## What the indexed graph can tell you

The dbt connector links each model to the models and sources it reads through `ref()` and `source()`, so "what uses `orders_augmented`?" and "where does `top_users` get its revenue?" can be traced in the graph. The Python assets are indexed as code: their dependencies (`AssetIn`, `key_prefix`, the dbt asset key for `daily_order_summary`) are in the passages, but they are not graph edges, so follow the cited code for the Python half of the flow.

Sources: `docs/new-sources.md`, `assets/forecasting.py`, `assets/dbt.py`.

## Verification and who to ask

The examples above come from static inspection of the pinned files; this guide did not run Dagster or dbt. There is no data owner: this is a public example from the Dagster project. Ask the capstone team about the indexed scope and the Dagster project about the upstream example.

Sources: `config/settings.yaml`, `scripts/fetch_demo_estate.py` (dagster-example checkout).
