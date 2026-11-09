"""Secret scanning at ingestion. Fake secrets are assembled at run time so no token-shaped string is
committed to the repository."""

from __future__ import annotations

import yaml

from eai.config import load_settings
from eai.ingest.pipeline import collect
from eai.ingest.secrets import find_secrets, redact

A40 = "A1b2C3d4E5f6G7h8I9j0" * 2
OR_KEY = "sk-" + "or-v1-" + "0123456789abcdef" * 4
GH_TOKEN = "gh" + "p_" + A40
AWS = "AK" + "IA" + "ABCDEFGHIJKLMNOP"
PEM = "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEow\n-----END " + "RSA PRIVATE KEY-----"


def test_known_secret_formats_are_found_and_redacted():
    text = (f"key={OR_KEY}\ntoken: {GH_TOKEN}\naws {AWS}\n{PEM}\n"
            f'db.password = "{"Sup3r" + "Secret!"}"\n'
            f"Server=db;Database=x;User Id=sa;Password={'p4ss' + 'word9'};\n"
            f"postgres://app:{'hunter' + '22'}@localhost/db\n")
    clean, kinds = redact(text)
    assert set(kinds) == {"openrouter_key", "github_token", "aws_access_key", "private_key", "assigned_secret",
                          "connection_password", "url_credentials"}
    for secret in (OR_KEY, GH_TOKEN, AWS, "MIIEow", "Sup3rSecret!", "p4ssword9", "hunter22"):
        assert secret not in clean
    assert "[REDACTED:openrouter_key]" in clean and "postgres://app:[REDACTED:url_credentials]@localhost" in clean


def test_names_that_merely_mention_passwords_are_not_findings():
    harmless = [
        "String password = form.getPassword();",
        "[HashedPassword] VARBINARY (MAX) NULL,",
        "Data Source=.;Initial Catalog=WideWorldImporters;Integrated Security=SSPI;",
        'password: "${DB_PASSWORD}"', 'api_key = "<your-key>"', "Password=changeme;",
        "EXEC Website.ChangePassword @PersonID, @OldPassword, @NewPassword;",
    ]
    for line in harmless:
        assert find_secrets(line) == [], line


def test_ingestion_redacts_before_indexing(tmp_path):
    src = tmp_path / "docs"
    src.mkdir()
    (src / "setup.md").write_text(f"# Setup\n\nUse the key {OR_KEY} for the demo.\n", encoding="utf-8")
    cfg = {"version": 1, "paths": {"data_dir": str(tmp_path), "index_dir": str(tmp_path / "index"),
                                   "graph_db": f"sqlite:///{(tmp_path / 'g.db').as_posix()}"},
           "sources": [{"name": "docs", "path": str(src), "include": ["*.md"]}]}
    path = tmp_path / "settings.yaml"
    path.write_text(yaml.safe_dump(cfg), encoding="utf-8")
    raw, report = collect(load_settings(path))
    assert all(OR_KEY not in p.text for p in raw.passages)
    assert any("[REDACTED:openrouter_key]" in p.text for p in raw.passages)
    assert report.secrets == {"docs": {"openrouter_key": 1}}
