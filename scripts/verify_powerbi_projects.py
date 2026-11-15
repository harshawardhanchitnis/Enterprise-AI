"""Validate PBIP JSON schemas, local bindings and supported TMDL parsing; does not run Desktop."""

from __future__ import annotations

import argparse
import hashlib
import json
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from urllib.parse import urlparse

import httpx
from jsonschema.validators import validator_for
from referencing import Registry, Resource
from referencing.jsonschema import DRAFT7

from eai.config import PROJECT_ROOT
from eai.connectors import FileContext, connector_for


def validate(roots: list[Path], cache: Path, offline: bool = False) -> dict:
    cache.mkdir(parents=True, exist_ok=True)

    def label(path):
        try:
            return str(path.relative_to(PROJECT_ROOT))
        except ValueError:
            return str(path)

    @lru_cache(maxsize=200)
    def schema(uri):
        url = urlparse(uri)
        if url.scheme != "https" or url.hostname != "developer.microsoft.com" or not url.path.startswith("/json-schemas/"):
            raise ValueError("Only published Microsoft JSON schemas are accepted.")
        path = cache / (hashlib.sha256(uri.encode()).hexdigest() + ".json")
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
        if offline:
            raise ValueError(f"Schema is absent from the offline cache: {uri}")
        response = httpx.get(uri, timeout=20, follow_redirects=True)
        response.raise_for_status()
        data = response.json()
        path.write_text(json.dumps(data), encoding="utf-8")
        return data

    registry = Registry(retrieve=lambda uri: Resource.from_contents(schema(uri), default_specification=DRAFT7))
    checked, projects, models, errors = [], [], [], []
    for root in roots:
        if not root.is_dir():
            errors.append({"file": str(root), "error": "Project directory is missing."})
            continue
        for path in sorted(root.rglob("*")):
            if path.suffix not in {".json", ".pbip", ".pbir", ".pbism", ".tmdl"}:
                continue
            try:
                if path.suffix == ".tmdl":
                    parsed = connector_for(path.name).parse(FileContext(
                        source="verification", path=path.relative_to(root).as_posix(),
                        text=path.read_text(encoding="utf-8-sig"), root=root, abs_path=path))
                    models.append({"file": label(path), "passages": len(parsed.passages)})
                    continue
                value = json.loads(path.read_text(encoding="utf-8-sig"))
                if uri := value.get("$schema"):
                    definition = schema(uri)
                    violations = list(validator_for(definition)(definition, registry=registry).iter_errors(value))
                    errors.extend({"file": str(path), "error": error.message} for error in violations)
                    checked.append({"file": label(path), "schema": uri, "valid": not violations})
                if path.suffix == ".pbip":
                    for artifact in value.get("artifacts", []):
                        report = (path.parent / artifact["report"]["path"]).resolve()
                        if not (report / "definition.pbir").is_file():
                            raise ValueError("PBIP references a missing report definition.")
                        projects.append(label(path))
                if path.name == "definition.pbir":
                    binding = value.get("datasetReference", {}).get("byPath", {}).get("path")
                    if binding and not ((path.parent / binding).resolve() / "definition.pbism").is_file():
                        raise ValueError("Report references a missing shared semantic model.")
            except Exception as exc:
                errors.append({"file": str(path), "error": type(exc).__name__ + ": " + str(exc)})
    if not projects or not checked:
        errors.append({"file": "inputs", "error": "No PBIP project or schema-bearing JSON definition was checked."})
    return {"status": "failed" if errors else "passed", "verified_at": datetime.now(UTC).isoformat(),
            "json_definitions": checked, "projects": projects, "tmdl_files": models, "errors": errors,
            "desktop_open_and_refresh": "unverified", "service_account_connection": "unverified",
            "limits": "Schema, local binding and parser checks do not execute Microsoft Power BI Desktop, M or DAX."}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", action="append", type=Path)
    parser.add_argument("--cache", type=Path, default=PROJECT_ROOT / "data/verification/powerbi-schemas")
    parser.add_argument("--offline", action="store_true")
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    roots = args.root or [PROJECT_ROOT / "demo-estate/powerbi", PROJECT_ROOT / "demo-estate/commerce/powerbi"]
    result = validate(roots, args.cache, args.offline)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    print(f"Power BI file checks {result['status']}: {len(result['json_definitions'])} JSON definitions, "
          f"{len(result['projects'])} projects, {len(result['errors'])} errors. Desktop refresh remains unverified.")
    for error in result["errors"]:
        print(error)
    return int(bool(result["errors"]))


if __name__ == "__main__":
    raise SystemExit(main())
