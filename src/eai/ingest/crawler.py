"""Finds the files a source includes and attaches commit and date metadata to each one."""

from __future__ import annotations

import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

SKIP_DIRS = {".git", "node_modules", "target", "build", "dist", ".venv", "venv", ".idea", ".gradle", "__pycache__"}


def glob_to_regex(pattern: str) -> re.Pattern:
    out, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            out, i = out + ".*", i + 2
        elif pattern[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif pattern[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(pattern[i]), i + 1
    return re.compile("^" + out + "$")


def iter_files(root: Path, include: list[str], exclude: list[str]) -> list[str]:
    inc = [glob_to_regex(p) for p in include]
    exc = [glob_to_regex(p) for p in exclude]
    out: list[str] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = sorted(d for d in dirnames if d not in SKIP_DIRS)
        for fn in sorted(filenames):
            rel = Path(dirpath, fn).relative_to(root).as_posix()
            if any(r.match(rel) for r in inc) and not any(r.match(rel) for r in exc):
                out.append(rel)
    return out


def git_metadata(root: Path) -> dict[str, tuple[str, str]]:
    """Last commit hash and ISO date for every tracked file, from one `git log` call."""
    try:
        out = subprocess.run(
            ["git", "-C", str(root), "log", "--relative", "--format=__C__%H|%cI", "--name-only"],
            capture_output=True, text=True, timeout=120, check=True, encoding="utf-8",
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    meta: dict[str, tuple[str, str]] = {}
    current: tuple[str, str] | None = None
    for line in out.splitlines():
        if line.startswith("__C__"):
            h, d = line[5:].split("|", 1)
            current = (h, d)
        elif line.strip() and current and line.strip() not in meta:
            meta[line.strip()] = current
    return meta


def file_date(path: Path) -> str:
    return datetime.fromtimestamp(path.stat().st_mtime, tz=UTC).isoformat(timespec="seconds")
