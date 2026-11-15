-- Declared schema of the optional review extract.
CREATE TABLE tax_review (
    order_id INTEGER,
    gross_cents INTEGER,
    included_tax_cents INTEGER,
    segment VARCHAR(40)
);
