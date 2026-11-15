"""Verify warehouse SQL and the read-only Agent exporter against an isolated real SQL Server.

Uses a locally cached SQL Server Developer image, a temporary container and synthetic records.
It never connects to an existing customer database. The container is removed even on failure.
"""

from __future__ import annotations

import argparse
import json
import os
import secrets
import subprocess
import time
from datetime import UTC, datetime
from pathlib import Path
from uuid import uuid4

import pymssql
from export_sql_agent_metadata import snapshot

from eai.config import PROJECT_ROOT
from eai.connectors import FileContext, connector_for
from eai.operations import Catalogue

IMAGE = "mcr.microsoft.com/mssql/server:2022-latest"
JOB = "EAI synthetic warehouse verification"


def docker(*args: str, env=None) -> str:
    result = subprocess.run(["docker", *args], check=True, capture_output=True, text=True, timeout=90, env=env)
    return result.stdout.strip()


def agent_execute(cursor, statement: str, parameters: tuple) -> None:
    deadline = time.monotonic() + 60
    while True:
        try:
            cursor.execute(statement, parameters)
            return
        except pymssql.OperationalError as exc:
            # The engine accepts connections before Agent finishes initializing msdb.
            if exc.args[0] not in {14258, 22022} or time.monotonic() >= deadline:
                raise
            time.sleep(2)


def verify(image: str) -> dict:
    container = "eai-estate-verification-" + uuid4().hex[:12]
    password = "Eai!" + secrets.token_hex(20)
    env = {**os.environ, "MSSQL_SA_PASSWORD": password}
    image_id = docker("image", "inspect", "--format", "{{.Id}}", image)
    created = False
    connection = None
    try:
        docker("run", "--pull=never", "--name", container, "--label", "eai.purpose=estate-verification",
               "-d", "-p", "127.0.0.1::1433", "-e", "ACCEPT_EULA=Y", "-e", "MSSQL_PID=Developer",
               "-e", "MSSQL_AGENT_ENABLED=true", "-e", "TZ=Etc/UTC", "-e", "MSSQL_SA_PASSWORD", image, env=env)
        created = True
        port = int(docker("port", container, "1433/tcp").rsplit(":", 1)[1])
        print("Starting an isolated SQL Server Developer instance with SQL Server Agent…", flush=True)
        deadline = time.monotonic() + 120
        while time.monotonic() < deadline:
            try:
                connection = pymssql.connect(server="127.0.0.1", port=port, user="sa", password=password,
                                              autocommit=True, login_timeout=3, timeout=20)
                break
            except pymssql.Error:
                time.sleep(2)
        if connection is None:
            raise TimeoutError("The isolated SQL Server did not become ready within 120 seconds.")
        root = PROJECT_ROOT / "demo-estate/commerce/warehouse"
        with connection.cursor() as cursor:
            cursor.execute("SELECT @@VERSION")
            version = cursor.fetchone()[0]
            cursor.execute("CREATE DATABASE CommerceOps")
            cursor.execute("USE CommerceOps")
            for name in ("00_schema.sql", "01_seed.sql", "02_load.sql", "03_reporting_view.sql"):
                cursor.execute((root / name).read_text(encoding="utf-8"))
            cursor.execute("SELECT COALESCE(SUM(net_revenue_cents), 0) FROM dbo.v_daily_sales")
            revenue = cursor.fetchone()[0]
            cursor.execute("SELECT COALESCE(SUM(net_revenue_cents), 0) FROM dbo.v_daily_sales WHERE order_day='2026-11-13'")
            daily_revenue = cursor.fetchone()[0]
            cursor.execute("SELECT COUNT(*) FROM dbo.fact_sales")
            facts = cursor.fetchone()[0]
            if (revenue, daily_revenue, facts) != (32000, 5000, 3):
                raise AssertionError("The real SQL Server warehouse differs from the expected fixture results.")
            catalogue = Catalogue.model_validate_json((root.parent / "retail.operations.json").read_text())
            quality = {}
            for key, definition in catalogue.checks.items():
                cursor.execute(definition.sql)
                quality[key] = cursor.fetchone()[0]
            if quality != {"missing_daily_orders": 1, "duplicate_orders": 1, "missing_refunds": 1,
                           "missing_customers": 1, "clean_fact": 0}:
                raise AssertionError("Real SQL Server quality results differ from the expected seeded failures.")
            cursor.execute("CREATE DATABASE CommerceEdgeCases")
            cursor.execute("USE CommerceEdgeCases")
            cursor.execute((root / "00_schema.sql").read_text())
            cursor.execute((root / "03_reporting_view.sql").read_text())
            cursor.execute("INSERT INTO dim_customer VALUES (1, 'Retail'), (2, 'Wholesale')")
            cases = json.loads((PROJECT_ROOT / "tests/fixtures/commerce_cases.json").read_text())
            cases_checked = []
            for case in cases:
                cursor.execute("DELETE FROM fact_sales; DELETE FROM staging_orders; DELETE FROM landing_orders;")
                if case["rows"]:
                    cursor.executemany("INSERT INTO landing_orders VALUES (%s, %s, %s, %s, %s, %s, %s)", case["rows"])
                cursor.execute((root / "02_load.sql").read_text())
                cursor.execute("SELECT order_id FROM fact_sales ORDER BY order_id")
                order_ids = [row[0] for row in cursor.fetchall()]
                cursor.execute("SELECT COALESCE(SUM(net_revenue_cents), 0) FROM v_daily_sales")
                actual = cursor.fetchone()[0]
                if (order_ids, actual) != (case["orders"], case["net"]):
                    raise AssertionError(f"Real SQL Server disagrees with synthetic case: {case['name']}")
                cases_checked.append({"name": case["name"], "status": "passed", "net_revenue_cents": actual})
            cursor.execute("USE msdb")
            agent_execute(cursor, "EXEC dbo.sp_add_job @job_name=%s, @enabled=1, @description=N'Synthetic verification fixture'", (JOB,))
            agent_execute(cursor, """EXEC dbo.sp_add_jobstep @job_name=%s, @step_name=N'Validate warehouse',
                @subsystem=N'TSQL', @database_name=N'CommerceOps',
                @command=N'IF (SELECT SUM(net_revenue_cents) FROM dbo.v_daily_sales) <> 32000 THROW 51000, ''Revenue mismatch'', 1;'""", (JOB,))
            agent_execute(cursor, """EXEC dbo.sp_add_jobschedule @job_name=%s, @name=N'Verification daily schedule',
                @freq_type=4, @freq_interval=1, @active_start_time=23000""", (JOB,))
            agent_execute(cursor, "EXEC dbo.sp_add_jobserver @job_name=%s", (JOB,))
            agent_execute(cursor, "EXEC dbo.sp_start_job @job_name=%s", (JOB,))
            print("Warehouse results match. Waiting for the real Agent job outcome…", flush=True)
            deadline = time.monotonic() + 60
            outcome = None
            while time.monotonic() < deadline:
                cursor.execute("""SELECT TOP 1 h.run_status FROM dbo.sysjobhistory h
                    JOIN dbo.sysjobs j ON h.job_id=j.job_id WHERE j.name=%s AND h.step_id=0
                    ORDER BY h.instance_id DESC""", (JOB,))
                outcome = cursor.fetchone()
                if outcome:
                    break
                time.sleep(1)
            if not outcome or outcome[0] != 1:
                raise AssertionError("The real SQL Server Agent job did not record a successful completion.")
        sql, history = snapshot(connection, [JOB], "commerceops", "UTC")
        Catalogue.model_validate(history)
        parsed = connector_for("export.job.sql").parse(FileContext(
            source="commerceops", path="export.job.sql", text=sql, sql_dialect="tsql", database="CommerceOps"))
        if not any(n.kind == "schedule" for n in parsed.nodes):
            raise AssertionError("The actual Agent export did not preserve its schedule.")
        if not any(e.dst == "data:view:commerceops.dbo.v_daily_sales" or
                   e.dst == "data:table:commerceops.dbo.v_daily_sales" for e in parsed.edges):
            raise AssertionError("The actual Agent export did not preserve its SQL dependency.")
        if not history["runs"] or history["runs"][0]["status"] != "succeeded":
            raise AssertionError("The read-only Agent exporter lost the executed job history.")
        return {"status": "passed", "verified_at": datetime.now(UTC).isoformat(), "image_id": image_id,
                "engine": version, "data": "synthetic CommerceOps fixture",
                "warehouse": {"facts": facts, "net_revenue_cents": revenue, "date_slice_cents": daily_revenue},
                "quality_checks": quality, "accounting_edge_cases": cases_checked,
                "agent": {"job_created_and_executed": True, "schedule_parsed": True,
                          "sql_dependency_parsed": True, "history": history["runs"]},
                "limits": ["SQL Server Developer in an isolated local container; no customer instance tested.",
                           "The Agent step executes T-SQL. SSIS runtime execution is not tested.",
                           "Power BI Service and Desktop are separate integration checks."]}
    finally:
        if connection is not None:
            connection.close()
        if created:
            docker("rm", "-f", container)
            print("Removed the isolated verification container.", flush=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", default=IMAGE, help="Locally cached SQL Server Developer image")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    try:
        result = verify(args.image)
    except (OSError, subprocess.SubprocessError, pymssql.Error, ValueError, AssertionError, TimeoutError) as exc:
        result = {"status": "failed", "verified_at": datetime.now(UTC).isoformat(),
                  "error": type(exc).__name__ + ": " + str(exc)}
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"SQL Server verification {result['status']}. Evidence: {args.out}")
    return 0 if result["status"] == "passed" else 1


if __name__ == "__main__":
    raise SystemExit(main())
