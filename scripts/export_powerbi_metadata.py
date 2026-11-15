"""Export read-only Power BI workspace metadata for explicit workspace IDs."""

from __future__ import annotations

import argparse
import json
import os
import tempfile
import time
from pathlib import Path
from uuid import UUID

import httpx

from eai.connectors.powerbi_workspace import powerbi_inventory

ENDPOINT = "https://api.powerbi.com/v1.0/myorg/admin/workspaces"


def scan_workspaces(client: httpx.Client, workspaces: list[str], wait: float = 120,
                    poll_interval: float = 3) -> dict:
    ids = list(dict.fromkeys(str(UUID(w)) for w in workspaces))
    if not 1 <= len(ids) <= 100:
        raise ValueError("Supply 1 to 100 workspace IDs.")
    result = client.post(f"{ENDPOINT}/getInfo", params={"lineage": "true"}, json={"workspaces": ids})
    result.raise_for_status()
    scan_id = str(UUID(result.json()["id"]))
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        result = client.get(f"{ENDPOINT}/scanStatus/{scan_id}")
        result.raise_for_status()
        status = result.json()["status"]
        if status == "Succeeded":
            result = client.get(f"{ENDPOINT}/scanResult/{scan_id}")
            result.raise_for_status()
            payload = powerbi_inventory(result.json())
            return {"workspaces": [w for w in payload["workspaces"] if str(UUID(w["id"])) in ids]}
        if status not in {"NotStarted", "Running"}:
            raise RuntimeError(f"Power BI scan ended with status {status}.")
        time.sleep(min(poll_interval, max(0, deadline - time.monotonic())))
    raise TimeoutError("The Power BI scan did not complete in time.")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workspace", nargs="+", help="Approved workspace UUIDs")
    parser.add_argument("--out", type=Path, required=True, help="New .powerbi.json file to create")
    args = parser.parse_args()
    if not args.out.name.lower().endswith(".powerbi.json"):
        parser.error("The output file must end in .powerbi.json.")
    if args.out.exists():
        parser.error("The output file already exists.")
    token = os.environ.get("POWERBI_METADATA_TOKEN", "").strip()
    if not token:
        parser.error("Set POWERBI_METADATA_TOKEN with a Power BI metadata-scanning token.")
    try:
        with httpx.Client(headers={"Authorization": f"Bearer {token}"}, timeout=20, follow_redirects=False) as client:
            export = scan_workspaces(client, args.workspace)
        target = args.out.absolute()
        target.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(prefix=f".{target.stem}.", dir=target.parent) as stage:
            prepared = Path(stage) / target.name
            prepared.write_text(json.dumps(export, indent=2) + "\n", encoding="utf-8")
            if target.exists():
                raise FileExistsError(f"The output file already exists: {target}")
            if prepared.parent.parent.resolve() != target.parent.resolve():
                raise ValueError("The staged export must share the output file's parent.")
            prepared.rename(target)
    except (RuntimeError, OSError, httpx.HTTPError, KeyError, ValueError) as exc:
        parser.exit(1, f"Metadata export failed: {exc}\n")
    print(f"Wrote {len(export['workspaces'])} approved workspace(s) to {args.out}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
