"""Fetch the public parts of the demo estate into data/repos (they are not committed to this repository).

Usage: python scripts/fetch_demo_estate.py
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WWI = "samples/databases/wide-world-importers"

# name: (git URL, licence file to verify, sparse paths (folders or files) or None for the whole repository)
REPOS = {
    "spring-petclinic": ("https://github.com/spring-projects/spring-petclinic.git", "LICENSE.txt", None),
    "sql-server-samples": (
        "https://github.com/microsoft/sql-server-samples.git",
        "license.txt",
        [f"{WWI}/wwi-ssdt", f"{WWI}/wwi-dw-ssdt", f"{WWI}/wwi-ssis", f"{WWI}/power-bi-dashboards"],
    ),
    # The REST version of PetClinic, for its OpenAPI specification only (Apache 2.0).
    "spring-petclinic-rest": (
        "https://github.com/spring-petclinic/spring-petclinic-rest.git",
        "LICENSE.txt",
        ["src/main/resources/openapi.yml"],
    ),
}


def run(*args: str) -> None:
    subprocess.run(list(args), check=True)


def main() -> int:
    target_root = ROOT / "data" / "repos"
    target_root.mkdir(parents=True, exist_ok=True)
    for name, (url, licence, sparse) in REPOS.items():
        dest = target_root / name
        if dest.exists():
            print(f"{name}: already present at {dest}")
        elif sparse:
            print(f"{name}: sparse clone of {url}")
            run("git", "clone", "--depth", "1", "--filter=blob:none", "--sparse", url, str(dest))
            patterns = [f"/{licence}"] + [f"/{p}" if "." in p.rsplit("/", 1)[-1] else f"/{p}/" for p in sparse]
            run("git", "-C", str(dest), "sparse-checkout", "set", "--no-cone", *patterns)
        else:
            print(f"{name}: cloning {url}")
            run("git", "clone", "--depth", "1", url, str(dest))
        lic = dest / licence
        if not lic.exists():
            print(f"{name}: licence file {licence} not found; check before indexing", file=sys.stderr)
            return 1
        text = lic.read_text(encoding="utf-8", errors="replace")
        kind = "MIT" if "MIT License" in text else ("Apache 2.0" if "Apache License" in text else "see file")
        commit = subprocess.run(["git", "-C", str(dest), "rev-parse", "--short", "HEAD"], capture_output=True,
                                text=True, check=False).stdout.strip()
        print(f"{name}: commit {commit}; licence: {kind} ({licence})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
