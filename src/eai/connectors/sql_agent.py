"""Read SQL Server Agent job exports as metadata. Job commands are never executed."""

from __future__ import annotations

import re
from pathlib import PurePosixPath

from eai.connectors.base import FileContext, anchor_passage_id, node_id
from eai.connectors.tsql import qualify, scan
from eai.models import ConnectorResult, Edge, Node, Passage

_EXEC = re.compile(r"\bEXEC(?:UTE)?\s+(?:@\w+\s*=\s*)?(?:(?:\[?msdb\]?\.)?(?:\[?dbo\]?\.)?)"
                   r"\[?sp_(add_jobstep|add_jobschedule|add_schedule|attach_schedule|add_job)(?!\w)\]?", re.I)
_TOKEN = re.compile(r"N?'(?:''|[^'])*'|--[^\n]*|/\*.*?\*/", re.I | re.S)
_ARG = re.compile(r"@(\w+)\s*=\s*(N?'(?:''|[^'])*'|[-+]?\d+|0x[0-9a-f]+|@\w+)", re.I)
_PACKAGE = re.compile(r"([\w .-]+)\.dtsx\b", re.I)
_IS_SERVER = re.compile(r'/ISSERVER\s+[\"\']?([\\/][^\"\'\r\n]+?\.dtsx)\b', re.I)


def _calls(text: str):
    # Mask literals/comments when locating EXEC statements. Keep the original offsets.
    visible = _TOKEN.sub(lambda m: "".join("\n" if c == "\n" else " " for c in m[0]), text)
    matches = list(_EXEC.finditer(visible))
    for i, match in enumerate(matches):
        start = match.end()
        end = matches[i + 1].start() if i + 1 < len(matches) else len(text)
        stop = re.search(r";|(?m:^\s*GO\s*$)|\bEXEC(?:UTE)?\b", visible[start:end], re.I)
        if stop:
            end = start + stop.start()
        arguments = _TOKEN.sub(lambda m: " " * len(m[0]) if m[0].startswith(("--", "/*")) else m[0], text[start:end])
        args = {key.lower(): (val[val.index("'") + 1:-1].replace("''", "'") if "'" in val else val)
                for key, val in _ARG.findall(arguments)}
        yield match[1].lower(), args, text.count("\n", 0, match.start()) + 1, text.count("\n", 0, end) + 1


def _int(args: dict, key: str, default: int = 0) -> int:
    try:
        return int(args.get(key, default))
    except (TypeError, ValueError):
        return default


def _schedule(args: dict) -> str:
    freq, interval = _int(args, "freq_type"), _int(args, "freq_interval")
    every = max(1, _int(args, "freq_recurrence_factor"))
    weekdays = ", ".join(d for i, d in enumerate(("Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat")) if interval & 1 << i)
    position = {1: "first", 2: "second", 4: "third", 8: "fourth", 16: "last"}.get(_int(args, "freq_relative_interval"), "unspecified")
    day = {**dict(enumerate(("Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"), 1)),
           8: "day", 9: "weekday", 10: "weekend day"}.get(interval, "unspecified day")
    rule = {1: "once", 4: f"every {interval or 1} day(s)", 8: f"every {every} week(s) on {weekdays}",
            16: f"day {interval} every {every} month(s)", 32: f"{position} {day} every {every} month(s)",
            64: "when SQL Server Agent starts", 128: "when the computer is idle"}.get(freq, "schedule unavailable")
    if freq not in (1, 4, 8, 16, 32):
        return rule
    clock = f"{_int(args, 'active_start_time'):06}"
    units = {2: "second(s)", 4: "minute(s)", 8: "hour(s)"}
    subday = units.get(_int(args, "freq_subday_type"))
    if subday:
        end = f"{_int(args, 'active_end_time', 235959):06}"
        return f"{rule}, every {_int(args, 'freq_subday_interval')} {subday} between {clock[:2]}:{clock[2:4]} and {end[:2]}:{end[2:4]}"
    return f"{rule} at {clock[:2]}:{clock[2:4]}"


def _job_id(source: str, name: str) -> str:
    return node_id("etl", "job", f"{source}/{name.casefold()}")


class SqlAgentConnector:
    name = "sql-agent"
    extensions = (".job.sql",)
    binary = False

    def parse(self, ctx: FileContext) -> ConnectorResult:
        result = ConnectorResult()
        jobs: dict[str, str] = {}
        schedules: dict[str, str] = {}
        current: str | None = None
        for operation, args, lo, hi in _calls(ctx.text):
            job_name = args.get("job_name") or (jobs.get(args["job_id"].casefold()) if args.get("job_id") else current)
            if operation == "add_job":
                if not job_name:
                    continue
                current = job_name
                jobs[args.get("job_id", "\0").casefold()] = current
                enabled = _int(args, "enabled", 1) != 0
                self._emit(result, ctx, _job_id(ctx.source, job_name), "job", job_name, lo, hi,
                           f"SQL Server Agent job {job_name} ({'enabled' if enabled else 'disabled'}). {args.get('description', '')}",
                           {"enabled": enabled})
            elif operation == "add_jobstep" and job_name and args.get("step_name"):
                self._step(result, ctx, args, job_name, lo, hi)
            elif operation in ("add_schedule", "add_jobschedule") and args.get("name"):
                name = args["name"]
                scope = job_name if operation == "add_jobschedule" else ""
                sid = node_id("etl", "schedule", f"{ctx.source}/{scope or 'shared'}/{name.casefold()}")
                schedules[args.get("schedule_id", name)] = sid
                schedules[name] = sid
                cadence = _schedule(args)
                pid = self._emit(result, ctx, sid, "schedule", name, lo, hi, f"SQL Agent schedule {name}: {cadence}.",
                                 {"cadence": cadence, "enabled": _int(args, "enabled", 1) != 0,
                                  "active_start_date": args.get("active_start_date"), "active_end_date": args.get("active_end_date")})
                if scope:
                    result.edges.append(Edge(src=_job_id(ctx.source, scope), dst=sid, type="scheduled_by", evidence=pid))
            elif operation == "attach_schedule" and job_name:
                key = args.get("schedule_name") or args.get("schedule_id", "")
                sid = schedules.get(key, node_id("etl", "schedule", f"{ctx.source}/shared/{key.casefold()}"))
                result.edges.append(Edge(src=_job_id(ctx.source, job_name), dst=sid, type="scheduled_by",
                                         evidence=anchor_passage_id(ctx.source, ctx.commit, ctx.path, f"attach-{lo}")))
                result.passages.append(Passage(id=result.edges[-1].evidence, source=ctx.source, path=ctx.path,
                                               layer="etl", language="tsql", kind="schedule", symbol=job_name,
                                               start_line=lo, end_line=hi, commit=ctx.commit, commit_date=ctx.commit_date,
                                               text=f"SQL Agent job {job_name} attaches schedule {key}."))
        return result

    @staticmethod
    def _emit(result, ctx, nid, kind, name, lo, hi, text, props) -> str:
        pid = anchor_passage_id(ctx.source, ctx.commit, ctx.path, f"{kind}-{lo}")
        result.nodes.append(Node(id=nid, kind=kind, layer="etl", name=name, source=ctx.source, path=ctx.path,
                                 passage_id=pid, props=props))
        result.passages.append(Passage(id=pid, source=ctx.source, path=ctx.path, layer="etl", language="tsql",
                                       kind=kind, symbol=name, start_line=lo, end_line=hi, commit=ctx.commit,
                                       commit_date=ctx.commit_date, text=text, node_id=nid))
        return pid

    def _step(self, result, ctx, args: dict, job: str, lo: int, hi: int) -> None:
        name, command = args["step_name"], args.get("command", "")
        database = args.get("database_name") or ctx.database
        jid = _job_id(ctx.source, job)
        if not any(n.id == jid for n in result.nodes):
            self._emit(result, ctx, jid, "job", job, lo, hi, f"SQL Agent job {job}; job definition outside this export.",
                       {"external": True})
        sid = node_id("etl", "job_step", f"{ctx.source}/{job.casefold()}/{_int(args, 'step_id', lo)}")
        subsystem = args.get("subsystem", "TSQL")
        pid = self._emit(result, ctx, sid, "job_step", f"{job} / {name}", lo, hi,
                         f"SQL Agent job {job}, step {name} ({subsystem}), database {database or 'unspecified'}.\n{command}",
                         {"step": _int(args, "step_id", lo), "subsystem": subsystem, "database": database,
                          "on_success": _int(args, "on_success_action"), "on_failure": _int(args, "on_fail_action")})
        result.edges.append(Edge(src=jid, dst=sid, type="runs_step", evidence=pid))
        if subsystem.upper() == "TSQL":
            refs = scan(command)
            dynamic = refs.dynamic or type(refs)()
            for label, kind, verified, possible in (
                ("calls", "procedure", refs.calls, dynamic.calls),
                ("reads", "table", refs.reads, dynamic.reads),
                ("writes", "table", refs.writes, dynamic.writes),
            ):
                for obj in sorted(verified | possible):
                    dst = node_id("data", kind, qualify(obj, database, "tsql"))
                    result.edges.append(Edge(src=sid, dst=dst, type=label, evidence=pid,
                                             confidence="verified" if obj in verified else "possible"))
        package = _IS_SERVER.search(command) or _PACKAGE.search(command)
        if package:
            path = package[1].replace("\\", "/").strip()
            stem = PurePosixPath(path).stem
            result.edges.append(Edge(src=sid, dst=node_id("etl", "package_ref", stem.casefold()), type="calls",
                                     evidence=pid, confidence="possible"))
