"""Versioned job history, data quality checks and business definitions for read-only demo databases."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from pathlib import PurePosixPath
from typing import Literal, NamedTuple

from pydantic import AwareDatetime, BaseModel, Field, field_validator

from eai.config import Settings


class Asset(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    description: str = Field(min_length=1, max_length=2000)
    assets: list[str] = Field(default_factory=list, max_length=30)


class MetricIntent(BaseModel):
    required: list[list[str]] = Field(min_length=1, max_length=8)
    vocabulary: list[str] = Field(default_factory=list, max_length=50)
    allow_top: bool = False


class Metric(Asset):
    sql: str = Field(min_length=1, max_length=8000)
    unit: str = Field(max_length=40)
    aliases: list[str] = Field(default_factory=list, max_length=20)
    joins: list[str] = Field(default_factory=list, max_length=20)
    intent: MetricIntent | None = None
    powerbi: tuple[str, str] | None = None
    period_column: str | None = Field(default=None, pattern=(
        r"^(?:[A-Za-z_]\w*|\[[A-Za-z_][\w ]*\])(?:\.(?:[A-Za-z_]\w*|\[[A-Za-z_][\w ]*\]))?$"))


class QualityCheck(Asset):
    sql: str = Field(min_length=1, max_length=8000)
    expected: int


class JobRun(BaseModel):
    job: str = Field(min_length=1, max_length=120)
    finished_at: AwareDatetime
    status: Literal["succeeded", "failed", "cancelled"]
    detail: str = Field(default="", max_length=2000)


class Freshness(Asset):
    job: str = Field(min_length=1, max_length=120)
    max_age_hours: int = Field(gt=0, le=8760)


class OperationalNote(Asset):
    document: str = Field(min_length=1, max_length=300)

    @field_validator("document")
    @classmethod
    def relative_markdown(cls, value: str) -> str:
        path = PurePosixPath(value.replace("\\", "/"))
        if path.is_absolute() or ".." in path.parts or ":" in value or path.suffix.lower() not in {".md", ".markdown"}:
            raise ValueError("Operational notes must reference a relative Markdown file within the source.")
        return path.as_posix()


class Catalogue(BaseModel):
    system: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,64}$")
    sample_history: bool = False
    observed_at: AwareDatetime | None = None
    metrics: dict[str, Metric] = Field(default_factory=dict)
    checks: dict[str, QualityCheck] = Field(default_factory=dict)
    freshness: dict[str, Freshness] = Field(default_factory=dict)
    runs: list[JobRun] = Field(default_factory=list)
    runbooks: dict[str, OperationalNote] = Field(default_factory=dict)
    glossary: dict[str, OperationalNote] = Field(default_factory=dict)


def catalogues(settings: Settings):
    """Only explicitly configured catalogue files may supply executable SQL definitions."""
    from eai.ingest.crawler import iter_files

    for src in settings.sources:
        if not src.path.exists():
            continue
        patterns = [p for p in src.include if "*" in p or p.endswith(".operations.json")]
        if not patterns:
            continue
        for rel in iter_files(src.path, patterns, src.exclude):
            if not rel.endswith(".operations.json"):
                continue
            data = Catalogue.model_validate_json((src.path / rel).read_text(encoding="utf-8-sig"))
            if data.system != src.system:
                raise ValueError(f"{src.name}/{rel}: catalogue system does not match configured system")
            yield src, rel, data


def definition_list(settings: Settings, system: str | None = None) -> list[dict]:
    return [{"id": key, "system": c.system, "title": m.title, "description": m.description, "unit": m.unit}
            for _, _, c in catalogues(settings) if system in (None, c.system) for key, m in c.metrics.items()]


def _metric_candidates(settings, system=None, candidates=None):
    return [(rel, c, key, m) for _, rel, c in catalogues(settings)
            if system in (c.system, None) and (not candidates or c.system in candidates) for key, m in c.metrics.items()]


def choose_metric(settings: Settings, question: str, system: str | None = None,
                  candidates: list[str] | None = None, metric: str | None = None):
    allowed = _metric_candidates(settings, system, candidates)
    if metric is not None:
        matches = [(rel, c.system, key, m) for rel, c, key, m in allowed if key == metric]
        if len(matches) != 1:
            raise KeyError(f"Metric '{metric}' is unknown or ambiguous for this system.")
        return matches[0]
    # Only exact supported questions use curated SQL. Extra dates, grouping or filters cannot be ignored.
    normalized = " ".join(question.casefold().strip(" ?.").split())
    matches = [(rel, c.system, key, m) for rel, c, key, m in allowed
               if normalized in {" ".join(a.casefold().strip(" ?.").split()) for a in m.aliases}]
    return matches[0] if len(matches) == 1 else None


class MetricRequest(NamedTuple):
    curated: tuple
    start: date | None
    end: date | None
    limit: int | None


_INTENT_FILLER = set('a an the and or in of for during calendar year was were is are what which how much '
                     'give show me tell with had has have their its name total highest largest greatest most '
                     'top by per each all warehouse data sale'.split())


def route_metric(settings: Settings, question: str, system=None, candidates=None) -> MetricRequest | None:
    """A closed, opt-in grammar over versioned metric metadata; no model and no stored results.

    Only an optional calendar year and numeric top-N are supported. Unknown words, exclusions,
    fiscal periods, dates, extra numbers and ambiguous definitions fall back to the regular SQL path.
    They are never silently dropped from a business question.
    """
    from eai.data_answers import _singular

    if any(op in question for op in '%=<>+*/$-') or any(ch.isalpha() and not ch.isascii() for ch in question):
        return None  # do not discard operators, non-English filters or geography names while tokenising
    if not re.search(r'^\s*(?:which|what|show|give|tell|how\s+much)\b', question, re.I):
        return None
    if re.search(r'^\s*(?:which|what)\s+(?:data\s+)?warehouse\s+(?:has|had|is|was)\b', question, re.I):
        return None
    if re.search(r'^\s*(?:is|was|are|were|has|have|had|did|does|do|can|will)\b', question, re.I):
        return None  # a yes/no proposition is not a request for a ranked metric table
    if re.search(r'\b(?:which|what)\s+(?:calendar\s+)?years?\b', question, re.I):
        return None  # do not substitute a state ranking when the requested output is a year
    words = {_singular(w) for w in re.findall(r'[A-Za-z_]+', question)}
    years = re.findall(r'\b(?:19|20)\d{2}\b', question)
    top = re.search(r'\btop\s+(\d{1,3})\b', question, re.I)
    if len(years) > 1:
        return None
    allowed_numbers = set(years + ([top[1]] if top else []))
    if set(re.findall(r'\d+', question)) != allowed_numbers:
        return None
    ranked = bool(words & {'highest', 'largest', 'greatest', 'most'})
    if (top or ranked) and words & {'each', 'all'}:
        return None
    limit = int(top[1]) if top else 1 if ranked else None
    if limit is not None and not 1 <= limit <= 200:
        return None
    found = []
    for rel, c, key, metric in _metric_candidates(settings, system, candidates):
        intent = metric.intent
        if intent is None or (limit is not None and not intent.allow_top):
            continue
        groups = [{_singular(w) for w in group} for group in intent.required]
        if not all(group & words for group in groups):
            continue
        vocabulary = _INTENT_FILLER | {_singular(c.system)} | set().union(*groups) | {
            _singular(w) for w in intent.vocabulary}
        if words - vocabulary or (years and not metric.period_column):
            continue
        year = int(years[0]) if years else None
        found.append(MetricRequest((rel, c.system, key, metric), date(year, 1, 1) if year else None,
                                   date(year, 12, 31) if year else None, limit))
    return found[0] if len(found) == 1 else None


def metric_context(settings: Settings, system: str) -> str:
    """Definitions and vetted joins available to the SQL writer for this system."""
    definitions = [
        f"{m.title} ({m.unit}): {m.description}\nApproved query: {m.sql}\n"
        + "\n".join(f"Approved join: {join}" for join in m.joins)
        for _, _, _, m in _metric_candidates(settings, system)
    ]
    return "\n\n".join(definitions)[:8000]


def metric_sql(metric: Metric, start: date | None = None, end: date | None = None) -> str:
    if start and end and start > end:
        raise ValueError("Start date must be on or before the end date.")
    # The definition is a query over the approved, period-grained view. API dates are parsed to date objects.
    sql = metric.sql.strip().rstrip(";")
    if not start and not end:
        return sql
    if "/*period*/" not in sql or not metric.period_column:
        raise ValueError("This metric has no supported date filter.")
    dates = ([f"{metric.period_column} >= '{start.isoformat()}'"] if start else []) + (
        [f"{metric.period_column} <= '{end.isoformat()}'"] if end else [])
    return sql.replace("/*period*/", "AND " + " AND ".join(dates))


def quality_report(settings: Settings, system: str, as_of: datetime | None = None, graph=None) -> dict:
    from eai.sandbox import SandboxDB, SandboxError

    box = settings.sandboxes(built_only=True).get(system)
    if box is None:
        raise KeyError(f"No built sample database for {system}. Run eai sandbox build --system {system}.")
    db = SandboxDB(box.database, box.max_rows, box.timeout_ms, box.dialect)
    checked_at = datetime.now(UTC).isoformat()
    checks, freshness, runs, knowledge = [], [], [], []
    impact_cache: dict[tuple[str, ...], dict] = {}

    def impact(assets: list[str]) -> dict:
        key = tuple(sorted(set(assets)))
        if key not in impact_cache:
            from eai.workspaces import affected_reports

            impact_cache[key] = affected_reports(graph, assets) if graph is not None else {
                "reports": [], "truncated": False, "unresolved_assets": assets, "available": False,
            }
        return impact_cache[key]

    for source, path, c in catalogues(settings):
        if c.system != system:
            continue
        for kind, entries in (("runbook", c.runbooks), ("glossary", c.glossary)):
            knowledge.extend({"id": f"doc:{kind}:{source.name}/{key}", "kind": kind, **note.model_dump()}
                             for key, note in entries.items())
        for key, definition in c.checks.items():
            try:
                result = db.select(definition.sql, max_rows=2)
                if result.truncated or len(result.rows) != 1 or len(result.columns) != 1 or type(result.rows[0][0]) is not int:
                    raise ValueError("A check must return a single integer.")
                value = result.rows[0][0]
                current = {"actual": value, "status": "passed" if value == definition.expected else "failed"}
            except (SandboxError, ValueError) as exc:
                current = {"status": "error", "error": str(exc)}
            checks.append({"id": key, **definition.model_dump(exclude={"sql"}), "source": path,
                           "checked_at": checked_at, "impact": impact(definition.assets), **current})
        snapshot_time = as_of or c.observed_at or datetime.now(UTC)
        history = sorted((r for r in c.runs if r.finished_at <= snapshot_time), key=lambda r: r.finished_at, reverse=True)
        runs.extend({**r.model_dump(mode="json"), "source": path, "sample": c.sample_history} for r in history)
        for key, rule in c.freshness.items():
            successful = next((r for r in history if r.job.casefold() == rule.job.casefold() and r.status == "succeeded"), None)
            age = snapshot_time - successful.finished_at if successful else None
            freshness.append({"id": key, **rule.model_dump(), "source": path, "sample": c.sample_history,
                              "checked_at": checked_at, "impact": impact(rule.assets),
                              "as_of": snapshot_time.isoformat(), "last_success": successful.finished_at.isoformat() if successful else None,
                              "age_hours": round(age.total_seconds() / 3600, 1) if age is not None else None,
                              "status": "unknown" if age is None else "stale" if age > timedelta(hours=rule.max_age_hours) else "fresh"})
    runs.sort(key=lambda r: datetime.fromisoformat(r["finished_at"]), reverse=True)
    for row in checks + freshness:
        row["knowledge"] = [note for note in knowledge if set(note["assets"]) & set(row["assets"])]
    return {"system": system, "checked_at": checked_at, "checks": checks, "freshness": freshness,
            "runs": runs[:50], "knowledge": knowledge}
