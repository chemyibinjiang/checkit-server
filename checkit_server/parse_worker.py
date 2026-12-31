"""Bounded parsing subprocess. Only serialized material, never a model credential."""

import base64
from collections import defaultdict
import csv
import io
import json
import math
from pathlib import Path
import sys


def grouped_readings(data, suffix):
    """Compare two estimands only for a table with explicit grouping and unit IDs."""
    table = csv.reader(
        io.StringIO(data.decode("utf-8-sig")),
        delimiter="," if suffix == ".csv" else "\t",
    )
    columns = [c.strip().lower() for c in next(table)]
    if len(columns) != 3 or len(set(columns)) != 3:
        return None

    def one(names):
        return next(i for i, name in enumerate(columns) if name in names)

    group = one({"group", "treatment", "condition", "组别", "分组"})
    unit = one(
        {
            "sample_id",
            "unit_id",
            "electrode",
            "electrode_id",
            "specimen_id",
            "样品编号",
            "电极编号",
        }
    )
    value = one({"reading", "measurement", "value", "读数", "测量值"})
    buckets = defaultdict(lambda: defaultdict(list))
    for i, row in enumerate(table):
        if not row:
            continue
        if i >= 50000 or len(row) != 3:
            return None
        key, identifier, number = (
            row[group].strip(),
            row[unit].strip(),
            float(row[value]),
        )
        if not key or not identifier or len(key) > 80 or not math.isfinite(number):
            return None
        buckets[key][identifier].append(number)
    if not 1 <= len(buckets) <= 16:
        return None
    result = []
    for name, items in buckets.items():
        units = [math.fsum(v) / len(v) for v in items.values()]
        readings = [x for v in items.values() for x in v]
        result.append(
            dict(
                group=name,
                readings=len(readings),
                units=len(units),
                mean_per_reading=math.fsum(readings) / len(readings),
                mean_equal_weight_per_unit=math.fsum(units) / len(units),
            )
        )
    return {
        "unit_column": columns[unit],
        "groups": result,
        "note": "Sensitivity check only. Verify independent units and weighting against the design.",
    }


def checks(files):
    from .skill.duplicates import audit

    evidence = []
    for i, (name, raw) in enumerate(files):
        suffix = Path(name).suffix.lower()
        if suffix not in {".csv", ".tsv"}:
            continue
        item = {"file": name}
        # No original path is used for I/O. The parent owns and removes the work directory.
        tmp = Path.cwd() / f"table{i}{suffix}"
        if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
            raw = raw.decode("utf-16").encode("utf-8")
        tmp.write_bytes(raw)
        try:
            item["duplicate_screen"] = audit(
                {"sources": [{"file": tmp.name}]}, Path.cwd()
            )
        except (ValueError, UnicodeError, csv.Error, OSError):
            item["duplicate_screen"] = {"status": "not_tested"}
        try:
            comparison = grouped_readings(raw, suffix)
            if comparison:
                item["weighting"] = comparison
        except (ValueError, UnicodeError, OverflowError, StopIteration, csv.Error):
            pass
        evidence.append(item)
    return evidence


def main():
    if sys.platform.startswith("linux"):
        import resource

        resource.setrlimit(resource.RLIMIT_AS, (768 * 1024**2,) * 2)
        resource.setrlimit(resource.RLIMIT_CPU, (24, 25))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    from .ingest import extract

    args = json.loads(sys.stdin.buffer.read())
    files = [(n, base64.b64decode(v, validate=True)) for n, v in args["files"]]
    tables = []
    parsed = extract(
        files, vision=args["vision"], max_chars=args["max_chars"], tables=tables
    )
    parsed["checks"] = checks(tables)
    sys.stdout.buffer.write(
        json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode()
    )


if __name__ == "__main__":
    try:
        main()
    except Exception:
        sys.exit(2)
