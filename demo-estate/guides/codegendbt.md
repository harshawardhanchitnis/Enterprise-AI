# dbt-codegen integration test onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-18` against the pinned dbt project, SQL, YAML and seed files. No data owner has approved this guide yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

Start with `integration_tests/dbt_project.yml`. This is the test project for dbt-codegen. Open the model SQL for its input, the YAML for declared descriptions, and the test SQL for the expected output. A small lineage example starts with `data__a_relation.csv`, flows through `model_data_a` and ends at `child_model`.

Sources: `data/repos/dbt-codegen/integration_tests/dbt_project.yml`, `models/model_data_a.sql`, `models/child_model.sql`, `models/schema.yml`, `seeds/data__a_relation.csv`.

## Naming conventions for models, seeds and sources

`ref(...)` resolves to an upstream model or seed relation. The SQL in `model_data_a` calls `ref('data__a_relation')` to read the seed relation `data__a_relation`. The SQL in `child_model` calls `ref('model_data_a')` to read `model_data_a`. `source(...)` takes the logical source name declared in YAML and the declared table name. `model_from_source` calls `source('codegen_integration_tests__data_source_schema', 'codegen_integration_tests__data_source_table')` to read the fixture source table. Its physical schema comes from `target.schema` plus the suffix in `source.yml`. The seed config uses a `raw_data` schema setting.

Sources: `data/repos/dbt-codegen/integration_tests/dbt_project.yml`, `models/source.yml`, `models/model_from_source.sql`, `models/model_data_a.sql`, `models/child_model.sql`.

## Traps that change the answer

- Read the adapter branch for the selected dbt target. `model_struct.sql` has a BigQuery branch that builds an `analytics` struct and an alternate branch that selects fixture columns. `model_repeated.sql` also changes its shape by adapter.
- `SELECT *` in `model_from_source` passes through the source. `source.yml` describes `my_integer_col` and `my_bool_col`. Treat that as the declared documentation. Check the actual relation definition for additional columns.
- `model_incremental` declares incremental materialization. This fixture selects a constant ID. It contains no business refresh schedule or change-capture rule.
- The test with `generate_unit_test_template` compares generated YAML with a stored expected string via `assert_equal`. The generated template describes a test. That string comparison does not attest to warehouse data quality.

Sources: `data/repos/dbt-codegen/integration_tests/models/model_struct.sql`, `model_repeated.sql`, `model_from_source.sql`, `source.yml`, `model_incremental.sql`, `tests/test_generate_unit_test_template_model_from_source.sql`.

## What the indexed graph can tell you

The connector can trace the seed, model and child dependency and the declared source reference. For an adapter-dependent branch, the graph marks the reference as possible. Follow the stored source excerpt and check the target before interpreting it as the compiled query.

Sources: `docs/new-sources.md` (dbt lineage), `data/repos/dbt-codegen/integration_tests/models/model_struct.sql`, `models/model_data_a.sql`, `models/child_model.sql`.

## Verification and who to ask

The examples above come from the pinned integration fixtures. This guide used static inspection and did not run dbt against an adapter. There is no production warehouse or dbt schedule configured for this system. The indexed fixture files give no named data owner. Ask the capstone team about the indexed scope and the dbt-codegen project about upstream fixtures.

Sources: `config/settings.yaml`, `scripts/fetch_demo_estate.py` (dbt-codegen checkout), `data/repos/dbt-codegen/integration_tests/dbt_project.yml`.
