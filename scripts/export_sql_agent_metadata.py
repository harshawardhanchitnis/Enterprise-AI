"""Export selected SQL Server Agent jobs and their recorded outcomes using read-only msdb queries."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from eai.connectors.base import slugify
from eai.ingest.secrets import redact

JOBS = """
SELECT job_id, name, enabled, description
FROM msdb.dbo.sysjobs WHERE name IN ({placeholders}) ORDER BY name
"""
STEPS = """
SELECT step_id, step_name, subsystem, command, database_name, on_success_action, on_fail_action
FROM msdb.dbo.sysjobsteps WHERE job_id=%s ORDER BY step_id
"""
SCHEDULES = """
SELECT s.name, s.enabled, s.freq_type, s.freq_interval, s.freq_subday_type, s.freq_subday_interval,
       s.freq_relative_interval, s.freq_recurrence_factor, s.active_start_date, s.active_end_date,
       s.active_start_time, s.active_end_time
FROM msdb.dbo.sysschedules s
JOIN msdb.dbo.sysjobschedules j ON j.schedule_id=s.schedule_id
WHERE j.job_id=%s ORDER BY s.name
"""
HISTORY = """
SELECT TOP 20 run_status, run_date, run_time, run_duration
FROM msdb.dbo.sysjobhistory
WHERE job_id=%s AND step_id=0 AND run_status IN (0, 1, 3) AND run_date>0
ORDER BY instance_id DESC
"""


def query(connection, statement: str, args: tuple) -> list[dict]:
    with connection.cursor(as_dict=True) as cursor:
        cursor.execute(statement, args)
        return list(cursor.fetchall())


def literal(value) -> str:
    if isinstance(value, (int, bool)):
        return str(int(value))
    return "N'" + str(value or "").replace("'", "''") + "'"


def statement(name: str, values: dict) -> str:
    return f"EXEC msdb.dbo.{name} " + ", ".join(f"@{key}={literal(value)}" for key, value in values.items()) + ";"


def history_run(job: str, row: dict, zone: ZoneInfo) -> dict:
    clock = f"{row['run_time']:06}"
    started = datetime.strptime(str(row["run_date"]) + clock, "%Y%m%d%H%M%S").replace(tzinfo=zone)
    duration = int(row["run_duration"])
    elapsed = timedelta(hours=duration // 10000, minutes=(duration // 100) % 100, seconds=duration % 100)
    finished = started.astimezone(UTC) + elapsed
    return {"job": job, "finished_at": finished.isoformat(),
            "status": {0: "failed", 1: "succeeded", 3: "cancelled"}[row["run_status"]],
            "detail": "Recorded job outcome from SQL Server Agent history."}


def snapshot(connection, job_names: list[str], system: str, timezone: str) -> tuple[str, dict]:
    if not job_names or len(job_names) > 100:
        raise ValueError("Supply 1 to 100 job names.")
    zone = ZoneInfo(timezone)
    jobs = query(connection, JOBS.format(placeholders=",".join("%s" for _ in job_names)), tuple(job_names))
    missing = set(job_names) - {job["name"] for job in jobs}
    if missing:
        raise ValueError("Jobs were not found or visible: " + ", ".join(sorted(missing)))
    commands, runs, freshness = [], [], {}
    for job in jobs:
        name = job["name"]
        commands.append(statement("sp_add_job", {"job_name": name, "enabled": job["enabled"],
                                                "description": redact(job.get("description") or "")[0]}))
        for step in query(connection, STEPS, (job["job_id"],)):
            commands.append(statement("sp_add_jobstep", {"job_name": name, **step,
                                                          "command": redact(step.get("command") or "")[0]}))
        for schedule in query(connection, SCHEDULES, (job["job_id"],)):
            commands.append(statement("sp_add_jobschedule", {"job_name": name, **schedule}))
        for row in query(connection, HISTORY, (job["job_id"],)):
            runs.append(history_run(name, row, zone))
        freshness[slugify(name) + "-" + str(job["job_id"])] = {
            "title": name, "description": "Expected maximum age of a successful run. Adjust the exported target to the job SLA.",
            "job": name, "max_age_hours": 24, "assets": [],
        }
    return "\n".join(commands) + "\n", {"system": system, "sample_history": False,
                                      "observed_at": datetime.now(UTC).isoformat(), "runs": runs,
                                      "freshness": freshness}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--server", required=True)
    parser.add_argument("--system", required=True)
    parser.add_argument("--timezone", required=True, help="IANA timezone of SQL Server Agent job history")
    parser.add_argument("--job", action="append", required=True, help="Exact job name, repeat for multiple jobs")
    parser.add_argument("--out", type=Path, required=True, help="New export directory")
    args = parser.parse_args()
    if args.out.exists():
        parser.error("The output directory already exists.")
    try:
        import pymssql

        from eai.operations import Catalogue

        with pymssql.connect(server=args.server, user=os.environ.get("SQL_AGENT_USER"),
                             password=os.environ.get("SQL_AGENT_PASSWORD"), database="msdb",
                             login_timeout=10, timeout=20) as connection:
            sql, catalog = snapshot(connection, args.job, args.system, args.timezone)
        Catalogue.model_validate(catalog)
        target = args.out.absolute()
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f".{target.name}.", dir=target.parent) as stage:
            prepared = Path(stage) / "export"
            prepared.mkdir()
            (prepared / "jobs.job.sql").write_text(sql, encoding="utf-8")
            (prepared / "history.operations.json").write_text(json.dumps(catalog, indent=2) + "\n", encoding="utf-8")
            if target.exists():
                raise FileExistsError(f"The output directory already exists: {target}")
            if prepared.parent.parent.resolve() != target.parent.resolve():
                raise ValueError("The staged export must share the output directory's parent.")
            prepared.rename(target)
    except ImportError:
        parser.exit(1, 'Install the SQL Server extra with pip install -e ".[sqlserver]".\n')
    except (OSError, ValueError, ZoneInfoNotFoundError) as exc:
        parser.exit(1, f"Job metadata export failed: {exc}\n")
    print(f"Wrote metadata for {len(args.job)} job(s) to {args.out}. Freshness targets default to 24 hours.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
