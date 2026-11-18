# PetClinic onboarding guide (draft)

Status: draft. This guide was written and checked on `2026-11-18`. Query totals were checked with read-only SELECTs in `data/sandbox/petclinic.db`, and application and report details against the files below. No data owner has approved this guide yet. Where this guide and a source file disagree, the source file wins.

## First day and where to start

Use `analytics.v_visits_by_month` for volume by month and pet type, `analytics.v_owner_contacts` for the front desk, and `analytics.v_vet_specialty_counts` for rota questions. For a form or field change, begin with the Spring controller and follow its entity mapping to the PostgreSQL DDL. For REST clients, open the separate PetClinic REST OpenAPI file and check the route there.

Sources: `demo-estate/analytics/views.sql`, `demo-estate/docs/glossary.md`, `data/repos/spring-petclinic/README.md`, `data/repos/spring-petclinic-rest/src/main/resources/openapi.yml`.

## Naming conventions and request paths

Under `org.springframework.samples.petclinic.owner`, `OwnerController` handles the owner screens and uses `OwnerRepository.findByLastNameStartingWith` for the owner search. `VisitController` handles the MVC form at `/owners/{ownerId}/pets/{petId}/visits/new`. `Visit` maps to `visits`. `Pet` maps to `pets`, and `pets.owner_id` points to `owners.id`. The REST spec describes `/owners/{ownerId}/pets/{petId}/visits` separately. The PostgreSQL views use the `analytics.` prefix. Use bare `v_…` view names in SQLite.

Sources: `data/repos/spring-petclinic/src/main/java/org/springframework/samples/petclinic/owner/OwnerController.java`, `OwnerRepository.java`, `VisitController.java`, `Pet.java`, `Visit.java`, `data/repos/spring-petclinic/src/main/resources/db/postgres/schema.sql`, `data/repos/spring-petclinic-rest/src/main/resources/openapi.yml`, `demo-estate/analytics/views.sql`, `data/sandbox/petclinic.db`.

## Traps that change the answer

- The visits view has one row per active month and pet type. Use `SUM(visit_count)` for visits. The model's `Average Visits per Month` uses distinct months present in the current filter context. A calendar average with zero-visit months needs a date series and an explicit fill with zero.
- The owner contact view starts with owners and left joins pets. Use `COUNT(p.id)` per owner to get zero for an owner with no pets. Joining visits can multiply pet rows.
- A specialist is a vet with at least one specialty. In SQLite use `SELECT COUNT(*) FROM v_vet_specialty_counts WHERE specialty_count > 0`. The view has one row per vet. If you join `vets v` to `vet_specialties`, use `COUNT(DISTINCT v.id)`. A plain `COUNT(*)` after that join or a sum of `specialty_count` counts specialty links.
- `Owners Without Phone` tests for a blank or empty telephone in the model. The PostgreSQL column allows NULL. The sandbox has no NULL or empty phone values.

Sources: `demo-estate/analytics/views.sql`, `data/repos/spring-petclinic/src/main/resources/db/postgres/schema.sql`, `demo-estate/powerbi/ClinicOperations.SemanticModel/definition/tables/Visits by Month.tmdl`, `Owner Contacts.tmdl`, `Vet Specialties.tmdl`, `data/sandbox/petclinic.db`.

## Definitions and dates

A visit belongs to a pet and is dated by `visits.visit_date`. The monthly view groups by the first day of the visit's month. It does not use `pets.birth_date`. The web form for creating a visit requires a future date. Older seeded visits still exist for reporting. Read `pet_type` from `types.name` via `pets.type_id`.

Sources: `data/repos/spring-petclinic/src/main/java/org/springframework/samples/petclinic/owner/VisitController.java`, `data/repos/spring-petclinic/src/main/resources/db/postgres/data.sql`, `demo-estate/analytics/views.sql`.

## Check your query against the sample

| Read-only SELECT result | Expected |
|---|---:|
| `COUNT(*)` from `owners` and `pets` | `10` owners, `13` pets |
| `COUNT(*)` from `visits` and `SUM(visit_count)` from `v_visits_by_month` | `4` each |
| First and last `visits.visit_date` | `2008-09-04` and `2011-03-04` |
| `COUNT(*)` from `v_vet_specialty_counts` | `6` vets |
| Vets with `specialty_count > 0` and total specialty links | `4` specialists, `5` links |
| `AVG(pet_count)` from `v_owner_contacts` | `1.30` pets per owner |
| Owners with a NULL or empty telephone in `v_owner_contacts` | `0` |

Sources: `data/sandbox/petclinic.db`, `data/repos/spring-petclinic/src/main/resources/db/postgres/data.sql`, `demo-estate/analytics/views.sql`.

## How reports get their data

`ClinicOperations.pbip` points to the clinic report and its semantic model. The model imports the PostgreSQL analytics views and `public.types`. The default model parameters are `localhost` and `petclinic`. The standard Spring application profile uses H2. To refresh the clinic model, set up its PostgreSQL source with the analytics views applied.

Sources: `demo-estate/powerbi/ClinicOperations.pbip`, `demo-estate/powerbi/ClinicOperations.Report/definition.pbir`, `demo-estate/powerbi/ClinicOperations.SemanticModel/definition/expressions.tmdl` and `tables/*.tmdl`, `data/repos/spring-petclinic/README.md`.

## Verification and who to ask

The sandbox query totals and the report definitions are available for inspection. Desktop opening and refresh remain unverified. The sources give no clinic data owner or deployed BI refresh schedule. For the sample, show the capstone team which source, route, or measure you used.

Sources: `data/sandbox/petclinic.db`, `docs/estate-operations.md`, `demo-estate/docs/glossary.md`, `demo-estate/powerbi/ClinicOperations.SemanticModel/definition/expressions.tmdl`.
