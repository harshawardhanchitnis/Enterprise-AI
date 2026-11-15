"""Build a sandbox from a SQL Server backup: restore it in a throwaway SQL Server container, copy the tables
into a read-only SQLite file, then remove the container.

Used for Microsoft's WideWorldImporters sample (MIT). SQL Server runs only while the copy is made, so the
app never needs it: the data tools query the SQLite copy, with the same checks as the PetClinic sandbox.

What the copy keeps and changes:
  * every base table of the configured schemas, except system-versioned history tables (``*_Archive``);
  * table names lose their schema (``Sales.Orders`` becomes ``Orders``); a clash stops the build;
  * spatial columns become WKT text; binary columns (photos, password hashes) are kept as empty columns,
    so the schema still matches the dependency graph; decimals become REAL, dates ISO text;
  * indexes on every ``...ID`` and ``...Date`` column of the larger tables, so joins finish within the
    sandbox's time limit.
A JSON file next to the database records the backup's SHA-256, the image, and the row counts, checked
against SQL Server's own counts.

SQL Server starts only with ``ACCEPT_EULA=Y``: the owner accepted Microsoft's SQL Server 2022 Developer
licence terms for this one-off build (Developer edition: development and testing only).
"""

from __future__ import annotations

import datetime as dt
import decimal
import hashlib
import json
import os
import secrets
import sqlite3
import subprocess
import time
import uuid
from dataclasses import dataclass
from pathlib import Path

CONTAINER = "eai-sandbox-restore"
PORT = 14330  # bound to 127.0.0.1 only
BACKUP_IN_CONTAINER = "/var/opt/mssql/backup/source.bak"
INT_TYPES = {"int", "bigint", "smallint", "tinyint", "bit"}
REAL_TYPES = {"decimal", "numeric", "money", "smallmoney", "float", "real"}
SPATIAL = {"geography", "geometry"}
BINARY = {"varbinary", "binary", "image", "timestamp", "rowversion"}
AS_TEXT = {"hierarchyid", "xml", "sql_variant"}
INDEX_MIN_ROWS = 5000


@dataclass
class RestoreReport:
    database: Path
    counts: dict[str, int]
    blanked: list[str]  # columns kept empty (binary)
    seconds: float
    left_out: list[str] = None  # schema.object left out on purpose (history tables, views)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _docker(*args: str, env: dict | None = None, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, env=env, check=check)


def _value(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, dt.datetime):
        return v.isoformat(sep=" ")
    if isinstance(v, dt.date | dt.time):
        return v.isoformat()
    if isinstance(v, bool):
        return int(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, bytes | bytearray | memoryview):
        return None
    return v


def _connect(password: str, database: str | None = None, wait_s: int = 0):
    import pymssql

    deadline = time.monotonic() + wait_s
    while True:
        try:
            return pymssql.connect(server="127.0.0.1", port=PORT, user="sa", password=password,
                                   database=database or "master", login_timeout=5, autocommit=True)
        except pymssql.Error:
            if time.monotonic() > deadline:
                raise
            time.sleep(3)


def _start_and_restore(backup: Path, image: str, db_name: str, log) -> str:
    """Start the throwaway SQL Server container and restore the backup in it; returns the session's password
    (never printed; it lives only for this build). The caller removes the container."""
    _docker("rm", "-f", CONTAINER, check=False)
    password = secrets.token_urlsafe(18) + "aA1!"
    env = {**os.environ, "MSSQL_SA_PASSWORD": password}
    _docker("run", "-d", "--name", CONTAINER, "--memory", "3g",
            "-e", "ACCEPT_EULA=Y", "-e", "MSSQL_PID=Developer", "-e", "MSSQL_SA_PASSWORD",
            "-e", "MSSQL_MEMORY_LIMIT_MB=2560", "-p", f"127.0.0.1:{PORT}:1433", image, env=env)
    try:
        log("SQL Server is starting (Developer edition, licence terms accepted by the owner)...")
        conn = _connect(password, wait_s=180)
        _docker("exec", "-u", "0", CONTAINER, "mkdir", "-p", "/var/opt/mssql/backup")
        _docker("cp", str(backup), f"{CONTAINER}:{BACKUP_IN_CONTAINER}")
        _docker("exec", "-u", "0", CONTAINER, "chmod", "-R", "a+rX", "/var/opt/mssql/backup")
        cur = conn.cursor(as_dict=True)
        cur.execute(f"RESTORE FILELISTONLY FROM DISK = N'{BACKUP_IN_CONTAINER}'")
        moves = ", ".join(f"MOVE N'{f['LogicalName']}' TO N'/var/opt/mssql/data/{db_name}_{n}'"
                          for n, f in enumerate(cur.fetchall()))
        log(f"Restoring {db_name}...")
        cur.execute(f"RESTORE DATABASE [{db_name}] FROM DISK = N'{BACKUP_IN_CONTAINER}' WITH {moves}, REPLACE")
        conn.close()
    except BaseException:
        _docker("rm", "-f", CONTAINER, check=False)
        raise
    return password


def warehouse_table_name(qualified: str) -> str:
    """The sandbox name of a warehouse table: Fact.Sale -> Fact_Sale. The transactional tables lose their
    schema (Sales.Orders -> Orders); warehouse tables keep theirs in the name, so the two never clash and a
    reader can tell which database a table came from."""
    schema, _, table = qualified.partition(".")
    return f"{schema}_{table}".replace(" ", "_")


def add_warehouse_tables(backup: Path, database: Path, image: str, db_name: str, tables: list[str], log=print,
                         connect=None) -> dict:
    """Copy the listed tables (Schema.Table) of a second backup, the data warehouse, into an existing sandbox
    file, beside the transactional tables. Returns what was copied, also written into the sandbox's JSON.

    connect: for tests, a function returning a DB-API connection to an already restored database; without it
    the backup is restored in the throwaway SQL Server container, as for the transactional database."""
    t0 = time.monotonic()
    if not database.is_file():
        raise FileNotFoundError(f"{database} does not exist: build the transactional sandbox first.")
    digest = None
    if connect is None:
        if not backup.is_file():
            raise FileNotFoundError(f"Backup not found: {backup}")
        log(f"Backup {backup.name}: SHA-256 {(digest := _sha256(backup))[:16]}...")
        password = _start_and_restore(backup, image, db_name, log)

        def connect():
            return _connect(password, db_name)
    names = {t: warehouse_table_name(t) for t in tables}
    existing = sqlite3.connect(database)
    try:
        taken = {r[0].lower() for r in existing.execute("SELECT name FROM sqlite_master WHERE type IN ('table','view')")}
    finally:
        existing.close()
    clash = sorted(n for n in names.values() if n.lower() in taken and n.lower() not in _own_tables(database))
    if clash:
        raise ValueError(f"The sandbox already has tables named {clash}: warehouse tables must not replace them.")
    tmp = database.with_suffix(".building")
    tmp.write_bytes(database.read_bytes())  # the sandbox in use is replaced only when the copy is complete
    counts, blanked, coverage = {}, [], {}
    try:
        conn = connect()
        out = sqlite3.connect(tmp)
        try:
            cur = conn.cursor(as_dict=True)
            for qualified, target in names.items():
                sch, _, tbl = qualified.partition(".")
                out.execute(f'DROP TABLE IF EXISTS "{target}"')
                counts[target] = _copy_table(conn, cur, out, sch, tbl, target, blanked, log)
                for col in [r[1] for r in out.execute(f'PRAGMA table_info("{target}")')]:
                    if col == "Date" or col.endswith("Date Key"):
                        lo, hi = out.execute(f'SELECT MIN("{col}"), MAX("{col}") FROM "{target}"').fetchone()
                        coverage[f"{qualified}.{col}"] = [lo, hi]
            out.commit()
        finally:
            out.close()
            conn.close()
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise
    finally:
        if digest is not None:
            _docker("rm", "-f", CONTAINER, check=False)
    tmp.replace(database)
    meta_path = database.with_suffix(".json")
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    meta["warehouse"] = {"source": backup.name, "source_sha256": digest, "database": db_name,
                         "built_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
                         "tables": counts, "qualified": {q.lower(): n for q, n in names.items()},
                         "coverage": coverage, "blanked_columns": blanked}
    meta_path.write_text(json.dumps(meta, indent=2), encoding="utf-8")
    return {**meta["warehouse"], "seconds": round(time.monotonic() - t0, 1)}


def _own_tables(database: Path) -> set[str]:
    """Warehouse tables an earlier build put into this sandbox (they may be replaced)."""
    try:
        meta = json.loads(database.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    return {n.lower() for n in (meta.get("warehouse") or {}).get("tables", {})}


def restore_backup_to_sqlite(backup: Path, database: Path, image: str, db_name: str, schemas: list[str],
                             log=print, keep_container: bool = False) -> RestoreReport:
    t0 = time.monotonic()
    if not backup.is_file():
        raise FileNotFoundError(f"Backup not found: {backup}")
    log(f"Backup {backup.name}: SHA-256 {(digest := _sha256(backup))[:16]}...")
    password = _start_and_restore(backup, image, db_name, log)
    try:
        report = _copy(password, db_name, schemas, database, log)
    finally:
        if not keep_container:
            _docker("rm", "-f", CONTAINER, check=False)
    image_id = _docker("image", "inspect", image, "--format", "{{.Id}}", check=False).stdout.strip()
    meta = {"source": backup.name, "source_sha256": digest, "image": image, "image_id": image_id,
            "database": db_name, "schemas": schemas, "built_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
            "tables": report.counts, "blanked_columns": report.blanked, "left_out": report.left_out}
    database.with_suffix(".json").write_text(json.dumps(meta, indent=2), encoding="utf-8")
    report.seconds = round(time.monotonic() - t0, 1)
    return report


def _copy_table(conn, cur, out: sqlite3.Connection, sch: str, tbl: str, target: str, blanked: list[str], log) -> int:
    """Copy one table into the SQLite file as `target`; returns its row count, checked against SQL Server's."""
    # CLR types (geography, hierarchyid) share one system type with no name: fall back to the user type
    cur.execute("""SELECT c.name, COALESCE(TYPE_NAME(c.system_type_id), TYPE_NAME(c.user_type_id)) AS ty
                   FROM sys.columns c
                   WHERE c.object_id = OBJECT_ID(%s) ORDER BY c.column_id""", (f"[{sch}].[{tbl}]",))
    cols = cur.fetchall()
    if not cols:
        raise ValueError(f"{sch}.{tbl} is not a table of the restored database.")
    select, decl = [], []
    for c in cols:
        name, ty = c["name"], c["ty"].lower()
        q = f"[{name}]"
        if ty in SPATIAL:
            select.append(f"{q}.STAsText() AS {q}")
        elif ty in BINARY:
            select.append(f"NULL AS {q}")
            blanked.append(f"{sch}.{tbl}.{name}")
        elif ty in AS_TEXT:
            select.append(f"CAST({q} AS nvarchar(max)) AS {q}")
        else:
            select.append(q)
        affinity = "INTEGER" if ty in INT_TYPES else "REAL" if ty in REAL_TYPES else "TEXT"
        decl.append(f'"{name}" {affinity}')
    out.execute(f'CREATE TABLE "{target}" ({", ".join(decl)})')
    rows = conn.cursor()
    rows.execute(f"SELECT {', '.join(select)} FROM [{sch}].[{tbl}]")
    insert = f'INSERT INTO "{target}" VALUES ({", ".join("?" * len(cols))})'
    n = 0
    while batch := rows.fetchmany(5000):
        out.executemany(insert, [tuple(_value(v) for v in r) for r in batch])
        n += len(batch)
    cur.execute(f"SELECT COUNT_BIG(*) AS n FROM [{sch}].[{tbl}]")
    expected = cur.fetchone()["n"]
    if n != expected:
        raise ValueError(f"{sch}.{tbl}: copied {n} rows, SQL Server has {expected}")
    if n >= INDEX_MIN_ROWS:
        for c in cols:
            if c["name"].endswith(("ID", "Date", " Key")):
                out.execute(f'CREATE INDEX "ix_{target}_{c["name"]}" ON "{target}" ("{c["name"]}")')
    log(f"  {sch}.{tbl}: {n} rows")
    return n


def _copy(password: str, db_name: str, schemas: list[str], database: Path, log) -> RestoreReport:
    conn = _connect(password, db_name)
    cur = conn.cursor(as_dict=True)
    marks = ", ".join(f"'{s}'" for s in schemas)
    cur.execute(f"""SELECT s.name AS sch, t.name AS tbl FROM sys.tables t JOIN sys.schemas s ON s.schema_id = t.schema_id
                    WHERE s.name IN ({marks}) AND t.temporal_type <> 1 AND t.is_ms_shipped = 0 ORDER BY s.name, t.name""")
    tables = [(r["sch"], r["tbl"]) for r in cur.fetchall()]
    # What the copy leaves out of these schemas on purpose (history tables, views): the agents' graph-vs-database
    # check must not report those as missing from the database.
    cur.execute(f"""SELECT s.name AS sch, o.name AS obj FROM sys.objects o JOIN sys.schemas s ON s.schema_id = o.schema_id
                    LEFT JOIN sys.tables t ON t.object_id = o.object_id
                    WHERE s.name IN ({marks}) AND (o.type = 'V' OR t.temporal_type = 1) ORDER BY s.name, o.name""")
    left_out = [f"{r['sch']}.{r['obj']}" for r in cur.fetchall()]
    names = [t for _, t in tables]
    clash = {n for n in names if names.count(n) > 1}
    if clash:
        raise ValueError(f"Table names clash once schemas are dropped: {sorted(clash)}")
    database.parent.mkdir(parents=True, exist_ok=True)
    tmp = database.with_suffix(".building")
    tmp.unlink(missing_ok=True)
    out = sqlite3.connect(tmp)
    counts, blanked = {}, []
    try:
        for sch, tbl in tables:
            counts[tbl] = _copy_table(conn, cur, out, sch, tbl, tbl, blanked, log)
        out.commit()
    finally:
        out.close()
        conn.close()
    tmp.replace(database)
    return RestoreReport(database=database, counts=counts, blanked=blanked, seconds=0.0, left_out=left_out)
