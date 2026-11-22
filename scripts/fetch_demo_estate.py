"""Fetch the public parts of the demo estate into data/repos (they are not committed to this repository).

Usage: python scripts/fetch_demo_estate.py [name ...]      (no name: every repository)
       python scripts/fetch_demo_estate.py --backups       (the WideWorldImporters SQL Server backups, ~170 MB)

A repository with a pinned commit is fetched at exactly that commit, and the script fails if the checkout
resolves to anything else. The resolved commits and licences are written to data/repos/fetched.json.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WWI = "samples/databases/wide-world-importers"
SHOPIZER_JAVA = "src/main/java/com/salesmanager"

# name: (git URL, licence file to verify, sparse patterns (folders, files, "!excluded/") or None for the whole
# repository, pinned commit or None for the default branch's head)
REPOS = {
    "spring-petclinic": ("https://github.com/spring-projects/spring-petclinic.git", "LICENSE.txt", None, None),
    "sql-server-samples": (
        "https://github.com/microsoft/sql-server-samples.git",
        "license.txt",
        [f"{WWI}/wwi-ssdt", f"{WWI}/wwi-dw-ssdt", f"{WWI}/wwi-ssis", f"{WWI}/power-bi-dashboards"],
        None,
    ),
    # The REST version of PetClinic, for its OpenAPI specification only (Apache 2.0).
    "spring-petclinic-rest": (
        "https://github.com/spring-petclinic/spring-petclinic-rest.git",
        "LICENSE.txt",
        ["src/main/resources/openapi.yml"],
        None,
    ),
    # Shopizer (Apache 2.0), release line 3.2.7: the orders feature only. Upstream "3.2.7" is a branch, not a
    # tag, so the pin is the commit that branch pointed to on 15 November 2026.
    "shopizer": (
        "https://github.com/shopizer-ecommerce/shopizer.git",
        "LICENSE.md",
        [f"sm-shop/{SHOPIZER_JAVA}/shop/store/api/v1/order",            # OrderApi and the other order endpoints
         f"sm-shop/{SHOPIZER_JAVA}/shop/store/controller/order",        # OrderFacade and its implementation
         f"sm-shop/{SHOPIZER_JAVA}/shop/store/facade/order",            # the v1 OrderFacade implementation
         f"sm-shop-model/{SHOPIZER_JAVA}/shop/store/controller/order",  # the v1 OrderFacade interface
         f"sm-core/{SHOPIZER_JAVA}/core/business/services/order",       # OrderService and its implementation
         f"sm-core/{SHOPIZER_JAVA}/core/business/repositories/order",   # OrderRepository (Spring Data + custom)
         f"sm-core-model/{SHOPIZER_JAVA}/core/model/order"],            # the Order entity and its parts
        "6a4a0a65a3408ee8f62597b51d1b3aac24b77dee",
    ),
    # Data Warehouse and Analytics Project (MIT): T-SQL medallion warehouse, SSIS packages, a Power BI report.
    # SSIS build copies (obj/, bin/) are left out. The CSVs under datasets/ are fetched but not indexed.
    "sql_data_warehouse_project": (
        "https://github.com/Anikalfa/sql_data_warehouse_project.git",
        "LICENSE",
        ["*", "!obj/", "!bin/"],
        "24772712c7200498601fdde77ddef15b4506cd1d",
    ),
    "dbt-codegen": (
        "https://github.com/dbt-labs/dbt-codegen.git",
        "LICENSE",
        ["integration_tests/dbt_project.yml", "integration_tests/models", "integration_tests/seeds",
         "integration_tests/tests"],
        "ec19358e76edf09db8ab1a11d69fa3140c6c08d4",
    ),
    # Dagster's "assets + dbt + Python" example (Apache 2.0): Python orchestration that loads raw data, runs dbt
    # models and fits a forecast. A kind of pipeline none of the other estates has. The lock file is left out.
    "dagster-example": (
        "https://github.com/dagster-io/dagster.git",
        "LICENSE",
        ["examples/assets_dbt_python/README.md", "examples/assets_dbt_python/assets_dbt_python",
         "examples/assets_dbt_python/dbt_project", "examples/assets_dbt_python/pyproject.toml"],
        "939bd1ea940e326044090aa4f25b79962c9c3fd4",
    ),
    "wwi-docs": (
        "https://github.com/MicrosoftDocs/sql-docs.git",
        "LICENSE",
        ["docs/samples/wide-world-importers*.md"],
        "b2c0f105ac46c2886471d04548b55bdc2d7409e4",
    ),
}


# Microsoft's WideWorldImporters backups (MIT), from the official release. Each download is checked against
# its SHA-256; they go to data/wwi-backup, which is not in version control.
WWI_RELEASE = "https://github.com/Microsoft/sql-server-samples/releases/download/wide-world-importers-v1.0"
BACKUPS = {
    "WideWorldImporters-Full.bak": "e842bad6ce02f74f166947e559dab1b476edd7eaae3da2ab9e3f522f1dd87124",
    "WideWorldImportersDW-Full.bak": "e2f4a37c2db3aa494ca8f7bee2f52372b3d2cceac2ec7e3aa3b140bd1e77bee5",
}


def fetch_backups() -> int:
    import hashlib
    import urllib.request

    folder = ROOT / "data" / "wwi-backup"
    folder.mkdir(parents=True, exist_ok=True)
    failed = False
    for name, expected in BACKUPS.items():
        dest = folder / name
        if not dest.exists():
            print(f"{name}: downloading from {WWI_RELEASE}")
            part = dest.with_suffix(".part")
            urllib.request.urlretrieve(f"{WWI_RELEASE}/{name}", part)  # noqa: S310 (a fixed https address)
            part.replace(dest)
        digest = hashlib.sha256()
        with dest.open("rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                digest.update(chunk)
        ok = digest.hexdigest() == expected
        failed |= not ok
        print(f"{name}: {dest.stat().st_size} bytes; SHA-256 {'matches' if ok else 'DOES NOT MATCH'} {expected[:16]}...")
    return 1 if failed else 0


def allow_long_paths() -> None:
    """Windows: Microsoft's sample has files deeper than the 260-character path limit, and git refuses to write
    them ("Filename too long") unless core.longpaths is on. Turn it on for this script's git calls only, through
    git's environment configuration, so nobody's global git settings change."""
    if os.name != "nt" or "GIT_CONFIG_COUNT" in os.environ:
        return
    os.environ.update(GIT_CONFIG_COUNT="1", GIT_CONFIG_KEY_0="core.longpaths", GIT_CONFIG_VALUE_0="true")


def run(*args: str) -> None:
    subprocess.run(list(args), check=True)


def git(dest: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(dest), *args], capture_output=True, text=True, check=False).stdout.strip()


def sparse_patterns(licence: str, sparse: list[str]) -> list[str]:
    out = [f"/{licence}"]
    for p in sparse:
        if p == "*":
            out.append("/*")
        elif p.startswith("!"):
            out.append(p)  # an exclusion, anywhere in the tree
        else:
            out.append(f"/{p}" if "." in p.rsplit("/", 1)[-1] else f"/{p}/")
    return out


def fetch(name: str, target_root: Path) -> dict | None:
    url, licence, sparse, pin = REPOS[name]
    dest = target_root / name
    env = {**os.environ, "MSYS_NO_PATHCONV": "1"}  # Git Bash must not rewrite the leading "/" of a pattern
    if dest.exists():
        print(f"{name}: already present at {dest}")
    elif pin:
        print(f"{name}: fetching {url} at {pin[:12]}")
        dest.mkdir(parents=True)
        run("git", "-C", str(dest), "init", "-q")
        run("git", "-C", str(dest), "remote", "add", "origin", url)
        run("git", "-C", str(dest), "fetch", "-q", "--depth", "1", "--filter=blob:none", "origin", pin)
        if sparse:
            subprocess.run(["git", "-C", str(dest), "sparse-checkout", "set", "--no-cone",
                            *sparse_patterns(licence, sparse)], check=True, env=env)
        run("git", "-C", str(dest), "checkout", "-q", "FETCH_HEAD")
    elif sparse:
        print(f"{name}: sparse clone of {url}")
        run("git", "clone", "--depth", "1", "--filter=blob:none", "--sparse", url, str(dest))
        subprocess.run(["git", "-C", str(dest), "sparse-checkout", "set", "--no-cone",
                        *sparse_patterns(licence, sparse)], check=True, env=env)
    else:
        print(f"{name}: cloning {url}")
        run("git", "clone", "--depth", "1", url, str(dest))
    commit = git(dest, "rev-parse", "HEAD")
    if pin and commit != pin:
        print(f"{name}: checked out {commit}, but the pin is {pin}", file=sys.stderr)
        return None
    lic = dest / licence
    if not lic.exists():
        print(f"{name}: licence file {licence} not found; check before indexing", file=sys.stderr)
        return None
    text = lic.read_text(encoding="utf-8", errors="replace")
    kind = "MIT" if "MIT License" in text else ("Apache 2.0" if "Apache License" in text else "see file")
    if text.startswith("Attribution 4.0 International"):
        kind = "CC BY 4.0"
    files = sum(1 for f in dest.rglob("*") if f.is_file() and ".git" not in f.relative_to(dest).parts)
    print(f"{name}: commit {commit[:12]}{' (pinned)' if pin else ''}; licence: {kind} ({licence}); {files} files")
    return {"url": url, "commit": commit, "pinned": bool(pin), "licence": kind, "licence_file": licence, "files": files}


def main(names: list[str]) -> int:
    if names == ["--backups"]:
        return fetch_backups()
    allow_long_paths()
    unknown = [n for n in names if n not in REPOS]
    if unknown:
        print(f"Unknown repository: {', '.join(unknown)}. Known: {', '.join(REPOS)}", file=sys.stderr)
        return 2
    target_root = ROOT / "data" / "repos"
    target_root.mkdir(parents=True, exist_ok=True)
    record_path = target_root / "fetched.json"
    record = json.loads(record_path.read_text(encoding="utf-8")) if record_path.exists() else {}
    failed = False
    for name in names or list(REPOS):
        entry = fetch(name, target_root)
        if entry is None:
            failed = True
        else:
            record[name] = entry
    record_path.write_text(json.dumps(record, indent=1), encoding="utf-8")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
