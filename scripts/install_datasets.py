"""Install the shared sample databases from datasets/ into data/sandbox/, where config/settings.yaml expects them.

    python scripts/install_datasets.py            # the three sample databases (checked against datasets/SHA256SUMS.txt)
    python scripts/install_datasets.py --fetch    # also fetch the public source projects into data/repos

The Cedarline package needs no install: it is the "Sample Data/" folder in the repository. Existing files with
the right checksum are left alone; a file with a different checksum is replaced only with --force.
"""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "datasets"
TARGET = ROOT / "data" / "sandbox"


def sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def expected() -> dict[str, str]:
    sums = {}
    for line in (SOURCE / "SHA256SUMS.txt").read_text(encoding="utf-8").splitlines():
        digest, _, name = line.partition("  ")
        sums[name.removesuffix(" (inside the zip)")] = digest
    return sums


def install(name: str, digest: str, force: bool, unzip: bool = False) -> str:
    target = TARGET / name
    if target.exists() and sha256(target) == digest:
        return f"{name}: already installed"
    if target.exists() and not force:
        return f"{name}: a different copy exists; left alone (use --force to replace it)"
    with tempfile.NamedTemporaryFile(prefix=f".{name}.", dir=TARGET, delete=False) as dst:
        temporary = Path(dst.name)
        try:
            if unzip:
                with zipfile.ZipFile(SOURCE / "sandbox" / f"{name}.zip") as archive, archive.open(name) as src:
                    shutil.copyfileobj(src, dst, 1 << 20)
            else:
                with (SOURCE / "sandbox" / name).open("rb") as src:
                    shutil.copyfileobj(src, dst, 1 << 20)
            dst.close()
            if sha256(temporary) != digest:
                raise SystemExit(f"{name}: checksum mismatch. The existing copy was preserved.")
            temporary.replace(target)
        finally:
            dst.close()
            temporary.unlink(missing_ok=True)
    return f"{name}: installed"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--force", action="store_true", help="replace an existing copy with a different checksum")
    parser.add_argument("--fetch", action="store_true", help="also run scripts/fetch_demo_estate.py")
    args = parser.parse_args()
    sums = expected()
    for name, digest in sums.items():  # the packed files (the unzipped database is checked after install)
        if (SOURCE / name).exists() and sha256(SOURCE / name) != digest:
            raise SystemExit(f"datasets/{name} does not match datasets/SHA256SUMS.txt.")
    TARGET.mkdir(parents=True, exist_ok=True)
    for name in ("petclinic.db", "commerceops.db", "wideworldimporters.json"):
        print(install(name, sums[f"sandbox/{name}"], args.force))
    print(install("wideworldimporters.db", sums["sandbox/wideworldimporters.db"], args.force, unzip=True))
    if args.fetch:
        return subprocess.call([sys.executable, str(ROOT / "scripts" / "fetch_demo_estate.py")])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
