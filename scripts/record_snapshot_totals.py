"""Publish explicitly selected sums from an approved CSV as a citable snapshot artifact."""

from __future__ import annotations

import argparse
import csv
import hashlib
import io
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path


def record(source: Path, fields: dict[str, str]) -> dict:
    if source.stat().st_size > 10_000_000:
        raise ValueError('Snapshot input exceeds 10 MB.')
    raw = source.read_bytes()
    reader = csv.DictReader(io.StringIO(raw.decode('utf-8-sig')))
    if not fields or any(col not in (reader.fieldnames or []) for col in fields.values()):
        raise ValueError('Every selected input column must be present in the CSV header.')
    totals = dict.fromkeys(fields, Decimal(0))
    rows = 0
    for row in reader:
        rows += 1
        for key, column in fields.items():
            value = Decimal(row[column])
            if not value.is_finite():
                raise ValueError(f'Non-finite input in {column} at CSV record {rows}.')
            totals[key] += value
    return {'recorded_at': datetime.now(UTC).isoformat(timespec='seconds'),
            'snapshot_provenance': {'file': source.name, 'sha256': hashlib.sha256(raw).hexdigest(),
                                    'rows': rows, 'method': 'Decimal sum of each explicitly named column', 'columns': fields},
            'reference_totals': {key: str(value) for key, value in totals.items()}}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('csv', type=Path)
    parser.add_argument('--sum', action='append', metavar='METRIC_KEY=CSV_COLUMN', required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    fields = dict(item.split('=', 1) for item in args.sum if '=' in item)
    if len(fields) != len(args.sum) or any(not re.fullmatch(r'[a-z][a-z0-9_]*', k) for k in fields):
        parser.error('Each sum needs a distinct snake_case metric key and a CSV column.')
    if not args.out.name.endswith('.validation.json'):
        parser.error('The output must end in .validation.json.')
    args.out.write_text(json.dumps(record(args.csv, fields), indent=2) + '\n', encoding='utf-8')


if __name__ == '__main__':
    main()
