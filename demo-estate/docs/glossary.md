# Clinic glossary

Team-written project context for the PetClinic demo estate. The assistant indexes this file so
answers can use the clinic's own vocabulary.

## Owner

A person who brings pets to the clinic. Owners have a name, address, city and a 10-digit
telephone number, and can own several pets. Stored in the `owners` table.

## Pet

An animal registered to exactly one owner. A pet has a name, a birth date and a pet type.
Pet names must be unique for the same owner.

## Pet type

The species of a pet, such as cat, dog or hamster. Pet types are a fixed list kept in the
`types` table; the web forms convert between the type name and the stored record.

## Visit

One appointment for one pet on a given date, with a free-text description of what happened.
Visits are the clinic's main activity measure and drive the monthly visits report.

## Vet and specialty

A vet is a clinic doctor. A vet can have several specialties (radiology, surgery, dentistry);
the link lives in `vet_specialties`. Vets without specialties are general practitioners.

## Analytics views

Reporting reads the `analytics` schema, never the transactional tables directly:
`v_visits_by_month` for visit volume, `v_owner_contacts` for the front-desk call list and
`v_vet_specialty_counts` for rota planning.
