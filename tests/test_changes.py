"""Approved changes applied to a sandbox copy: the rename rules, the plan, the apply step and its checks."""

from __future__ import annotations

import hashlib

import pytest

from eai.changes import apply_plan, find_rename, plan_rename
from eai.changes.rename import ChangeError, java_rename, plan_summary, sql_rename
from eai.graph import GraphStore


def test_a_rename_request_needs_the_new_name():
    assert find_rename("If I rename owners.telephone to phone_number, what breaks?") == ("owners", "telephone", "phone_number")
    assert find_rename("rename the telephone column in owners to owners.phone_number") == ("owners", "telephone", "phone_number")
    assert find_rename("ALTER TABLE public.owners RENAME COLUMN telephone TO phone") == ("public.owners", "telephone", "phone")
    assert find_rename("If I rename owners.telephone, what breaks?") is None  # no new name: impact only, no patch
    assert find_rename("rename owners.telephone to telephone") is None


def test_sql_rename_changes_the_table_and_its_readers_but_keeps_view_output_names():
    script = """-- owners; the word telephone in a comment stays
CREATE TABLE owners (
  id INT PRIMARY KEY,
  telephone TEXT DEFAULT 'telephone'
);
CREATE INDEX idx_owner_phone ON owners (telephone);
INSERT INTO owners (id, telephone) VALUES (1, 'telephone');
UPDATE owners SET telephone = NULL WHERE telephone = '';
CREATE VIEW v AS SELECT o.id, o.telephone, COALESCE(o.telephone, '') AS t2, o.telephone AS phone
FROM owners o JOIN pets p ON p.owner_id = o.id GROUP BY o.id, o.telephone;
CREATE VIEW only_owners AS SELECT telephone FROM owners;
CREATE VIEW vets_too AS SELECT telephone FROM owners o JOIN vets v ON v.id = o.id;
CREATE TABLE calls (owner_phone TEXT REFERENCES owners (telephone));
SELECT telephone FROM vets;
"""
    out = sql_rename(script, "owners", "telephone", "phone_number")
    assert "-- owners; the word telephone in a comment stays" in out  # comments untouched
    assert "phone_number TEXT DEFAULT 'telephone'" in out  # strings untouched
    assert "ON owners (phone_number)" in out and "INSERT INTO owners (id, phone_number) VALUES (1, 'telephone')" in out
    assert "UPDATE owners SET phone_number = NULL WHERE phone_number = ''" in out
    assert "SELECT o.id, o.phone_number AS telephone, COALESCE(o.phone_number, '') AS t2, o.phone_number AS phone" in out
    assert "GROUP BY o.id, o.phone_number;" in out
    assert "CREATE VIEW only_owners AS SELECT phone_number AS telephone FROM owners;" in out
    assert "CREATE VIEW vets_too AS SELECT telephone FROM owners o JOIN vets" in out  # unqualified, two tables: left
    assert "REFERENCES owners (phone_number)" in out
    assert out.rstrip().endswith("SELECT telephone FROM vets;")  # another table's column of the same name
    assert sql_rename(out, "owners", "telephone", "phone_number") == out.replace(
        "SELECT telephone FROM owners o JOIN", "SELECT telephone FROM owners o JOIN")  # nothing more to rename


def test_sql_rename_keeps_windows_line_endings():
    script = "CREATE TABLE owners (\r\n  telephone TEXT\r\n);\r\n"
    assert sql_rename(script, "owners", "telephone", "phone") == "CREATE TABLE owners (\r\n  phone TEXT\r\n);\r\n"


@pytest.mark.parametrize("before, after", [
    ("\t@Column\n\tprivate String telephone;", '\t@Column(name = "phone")\n\tprivate String telephone;'),
    ("\t@Column(nullable = false)\n\tprivate String telephone;",
     '\t@Column(name = "phone", nullable = false)\n\tprivate String telephone;'),
    ('\t@Column(name = "telephone", length = 20)\n\t@NotBlank\n\tprivate String telephone;',
     '\t@Column(name = "phone", length = 20)\n\t@NotBlank\n\tprivate String telephone;'),
])
def test_java_rename_maps_the_field_to_the_new_column_and_keeps_its_name(before, after):
    head = "package a;\n\nimport jakarta.persistence.Column;\n\nclass Owner {\n"
    assert java_rename(head + before + "\n}\n", "telephone", "telephone", "phone") == head + after + "\n}\n"


def test_java_rename_adds_the_annotation_and_its_import_when_missing():
    src = "package a;\n\nimport jakarta.persistence.Entity;\n\n@Entity\nclass Owner {\n    private String telephone;\n}\n"
    out = java_rename(src, "telephone", "telephone", "phone")
    assert '    @Column(name = "phone")\n    private String telephone;' in out
    assert "import jakarta.persistence.Entity;\nimport jakarta.persistence.Column;\n" in out


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_a_rename_plan_is_applied_to_a_sandbox_copy_and_checked(indexed, tmp_path):
    settings, _ = indexed
    graph = GraphStore(settings.graph_db_url)
    plan = plan_rename(settings, graph, "customers", "phone", "phone_number")
    changed = {f["path"]: f for f in plan["files"]}
    assert set(changed) == {"db/schema.sql", "views.sql", "src/com/acme/shop/Customer.java"}
    assert "c.phone_number AS phone" in changed["views.sql"]["diff"]
    assert '@Column(name = "phone_number")' in changed["src/com/acme/shop/Customer.java"]["diff"]
    assert "rename customers.phone to phone_number in 3 files" in plan_summary(plan)
    originals = {p: _sha(s.path / p) for s in settings.sources for p in changed if (s.path / p).exists()}

    result = apply_plan(settings, plan, "CHG-9001", root=tmp_path)
    status = {c["name"]: c["status"] for c in result["checks"]}
    assert result["ok"] and result["files_changed"] == 3, result
    assert status["Approved edits applied exactly"] == "passed" and status["Re-parsed graph"] == "passed"
    assert status["Nothing left to rename"] == "passed" and status["Java compiled"] == "skipped"
    copy = tmp_path / "CHG-9001" / "shop" / "db" / "schema.sql"
    assert "phone_number" in copy.read_text(encoding="utf-8")
    assert {p: _sha(s.path / p) for s in settings.sources for p in changed if (s.path / p).exists()} == originals
    assert apply_plan(settings, plan, "CHG-9001", root=tmp_path) == result  # idempotent: the first result


def test_a_file_changed_after_approval_is_not_applied(indexed, tmp_path):
    settings, _ = indexed
    plan = plan_rename(settings, GraphStore(settings.graph_db_url), "customers", "phone", "phone_number")
    plan["files"][0]["before_sha"] = "0" * 64  # as if the file had changed since the patch was approved
    result = apply_plan(settings, plan, "CHG-9002", root=tmp_path)
    applied = next(c for c in result["checks"] if c["name"] == "Approved edits applied exactly")
    assert not result["ok"] and applied["status"] == "failed" and "changed since" in applied["detail"]


def test_a_rename_plan_refuses_unknown_columns_and_names_in_use(indexed):
    settings, _ = indexed
    graph = GraphStore(settings.graph_db_url)
    with pytest.raises(ChangeError) as e:
        plan_rename(settings, graph, "customers", "fax", "fax_number")
    assert e.value.code == "unknown_column"
    with pytest.raises(ChangeError) as e:
        plan_rename(settings, graph, "customers", "phone", "email_address")
    assert e.value.code == "name_taken"
    with pytest.raises(ChangeError) as e:
        plan_rename(settings, graph, "customers", "phone", "phone number")
    assert e.value.code == "bad_name"
