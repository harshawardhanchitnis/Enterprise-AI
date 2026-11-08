-- Team-authored analytics layer over the Spring PetClinic schema (PostgreSQL).
-- These views feed the clinic operations reports and give the knowledge graph a
-- code -> table -> view chain to trace for change-impact questions.

CREATE SCHEMA IF NOT EXISTS analytics;

-- Monthly visit volume per pet type, for capacity planning.
CREATE OR REPLACE VIEW analytics.v_visits_by_month AS
SELECT date_trunc('month', v.visit_date) AS visit_month,
       t.name                          AS pet_type,
       COUNT(*)                        AS visit_count
FROM visits v
JOIN pets p  ON p.id = v.pet_id
JOIN types t ON t.id = p.type_id
GROUP BY date_trunc('month', v.visit_date), t.name;

-- Owner contact sheet with pet counts, used by the front desk to call owners about due visits.
CREATE OR REPLACE VIEW analytics.v_owner_contacts AS
SELECT o.id                                AS owner_id,
       o.first_name || ' ' || o.last_name  AS owner_name,
       o.city,
       o.telephone,
       COUNT(p.id)                         AS pet_count
FROM owners o
LEFT JOIN pets p ON p.owner_id = o.id
GROUP BY o.id, o.first_name, o.last_name, o.city, o.telephone;

-- Number of specialties per vet, for rota planning.
CREATE OR REPLACE VIEW analytics.v_vet_specialty_counts AS
SELECT vt.id                                AS vet_id,
       vt.first_name || ' ' || vt.last_name AS vet_name,
       COUNT(vs.specialty_id)               AS specialty_count
FROM vets vt
LEFT JOIN vet_specialties vs ON vs.vet_id = vt.id
GROUP BY vt.id, vt.first_name, vt.last_name;
