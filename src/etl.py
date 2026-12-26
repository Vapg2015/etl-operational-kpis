"""ETL pipeline: raw CSVs -> cleaned SQLite analytical tables.

Stages:
    extract   read the three raw CSV files as text (no implicit casting)
    transform normalize categories/priorities/status, parse mixed date
              formats, deduplicate and validate every record
    load      write dim_unit, fact_request, fact_monthly_cost and
              rejected_records into a local SQLite database

Rejected records are loaded with a reason code instead of being dropped,
so data-quality issues remain visible and countable.

Usage:
    python src/etl.py [--data-dir data] [--db data/kpis.db]
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parent))

from quality_checks import (  # noqa: E402
    normalize_category,
    normalize_priority,
    normalize_status,
    parse_datetime,
    validate_cost,
    validate_request,
)

SCHEMA = """
DROP TABLE IF EXISTS dim_unit;
DROP TABLE IF EXISTS fact_request;
DROP TABLE IF EXISTS fact_monthly_cost;
DROP TABLE IF EXISTS rejected_records;

CREATE TABLE dim_unit (
    unit_id   INTEGER PRIMARY KEY,
    unit_name TEXT NOT NULL,
    city      TEXT,
    region    TEXT,
    opened_at TEXT,
    status    TEXT
);

CREATE TABLE fact_request (
    request_id       TEXT PRIMARY KEY,
    unit_id          INTEGER NOT NULL REFERENCES dim_unit(unit_id),
    category         TEXT NOT NULL,
    priority         TEXT NOT NULL,
    status           TEXT NOT NULL,
    created_at       TEXT NOT NULL,
    resolved_at      TEXT,
    resolution_hours REAL
);

CREATE TABLE fact_monthly_cost (
    unit_id   INTEGER NOT NULL REFERENCES dim_unit(unit_id),
    month     TEXT NOT NULL,
    cost_type TEXT NOT NULL,
    amount    REAL NOT NULL,
    PRIMARY KEY (unit_id, month, cost_type)
);

CREATE TABLE rejected_records (
    source    TEXT NOT NULL,
    record_id TEXT,
    reason    TEXT NOT NULL,
    raw_json  TEXT NOT NULL
);
"""


def _read_csv(path: Path) -> list[dict]:
    frame = pd.read_csv(path, dtype=str, keep_default_na=False)
    return frame.to_dict("records")


def clean_units(rows: list[dict]) -> tuple[list[dict], list[dict]]:
    clean, rejected, seen = [], [], set()
    for row in rows:
        unit_id = int(float(row["unit_id"]))
        if unit_id in seen:
            rejected.append(
                {"source": "units", "record_id": str(unit_id),
                 "reason": "duplicate_unit", "raw": row}
            )
            continue
        seen.add(unit_id)
        clean.append(
            {
                "unit_id": unit_id,
                "unit_name": row["unit_name"].strip(),
                "city": row["city"].strip(),
                "region": row["region"].strip(),
                "opened_at": row["opened_at"].strip(),
                "status": normalize_status(row["status"]) or "active",
            }
        )
    return clean, rejected


def clean_requests(
    rows: list[dict], known_unit_ids: set[int]
) -> tuple[list[dict], list[dict]]:
    clean, rejected, seen = [], [], set()
    for row in rows:
        reason = validate_request(row, known_unit_ids)
        request_id = str(row.get("request_id") or "").strip()
        if reason is None and request_id in seen:
            reason = "duplicate_request_id"
        if reason is not None:
            rejected.append(
                {"source": "requests", "record_id": request_id or None,
                 "reason": reason, "raw": row}
            )
            continue
        seen.add(request_id)
        created = parse_datetime(row["created_at"])
        resolved = parse_datetime(row["resolved_at"])
        clean.append(
            {
                "request_id": request_id,
                "unit_id": int(float(row["unit_id"])),
                "category": normalize_category(row["category"]),
                "priority": normalize_priority(row["priority"]),
                "status": normalize_status(row["status"]),
                "created_at": created.strftime("%Y-%m-%d %H:%M:%S"),
                "resolved_at": (
                    resolved.strftime("%Y-%m-%d %H:%M:%S") if resolved else None
                ),
                "resolution_hours": (
                    round((resolved - created).total_seconds() / 3600, 2)
                    if resolved
                    else None
                ),
            }
        )
    return clean, rejected


def clean_costs(
    rows: list[dict], known_unit_ids: set[int]
) -> tuple[list[dict], list[dict]]:
    clean, rejected, seen = [], [], set()
    for row in rows:
        reason = validate_cost(row, known_unit_ids)
        key = (row["unit_id"], row["month"], row["cost_type"])
        if reason is None and key in seen:
            reason = "duplicate_cost"
        if reason is not None:
            rejected.append(
                {"source": "monthly_costs", "record_id": str(key),
                 "reason": reason, "raw": row}
            )
            continue
        seen.add(key)
        clean.append(
            {
                "unit_id": int(float(row["unit_id"])),
                "month": row["month"].strip(),
                "cost_type": row["cost_type"].strip().lower(),
                "amount": float(str(row["amount"]).replace(",", ".")),
            }
        )
    return clean, rejected


def load(db_path: Path, units, requests, costs, rejected) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path) as conn:
        conn.executescript(SCHEMA)
        conn.executemany(
            "INSERT INTO dim_unit VALUES (:unit_id, :unit_name, :city, "
            ":region, :opened_at, :status)",
            units,
        )
        conn.executemany(
            "INSERT INTO fact_request VALUES (:request_id, :unit_id, "
            ":category, :priority, :status, :created_at, :resolved_at, "
            ":resolution_hours)",
            requests,
        )
        conn.executemany(
            "INSERT INTO fact_monthly_cost VALUES (:unit_id, :month, "
            ":cost_type, :amount)",
            costs,
        )
        conn.executemany(
            "INSERT INTO rejected_records VALUES (?, ?, ?, ?)",
            [
                (r["source"], r["record_id"], r["reason"],
                 json.dumps(r["raw"], ensure_ascii=False))
                for r in rejected
            ],
        )


def run(data_dir: Path, db_path: Path) -> dict:
    raw_units = _read_csv(data_dir / "units.csv")
    raw_requests = _read_csv(data_dir / "requests.csv")
    raw_costs = _read_csv(data_dir / "monthly_costs.csv")

    units, rejected = clean_units(raw_units)
    known_unit_ids = {unit["unit_id"] for unit in units}
    requests, rejected_requests = clean_requests(raw_requests, known_unit_ids)
    costs, rejected_costs = clean_costs(raw_costs, known_unit_ids)
    rejected += rejected_requests + rejected_costs

    load(db_path, units, requests, costs, rejected)

    return {
        "raw": {
            "units": len(raw_units),
            "requests": len(raw_requests),
            "monthly_costs": len(raw_costs),
        },
        "loaded": {
            "dim_unit": len(units),
            "fact_request": len(requests),
            "fact_monthly_cost": len(costs),
        },
        "rejected_total": len(rejected),
        "rejected_by_reason": dict(Counter(r["reason"] for r in rejected)),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", default="data")
    parser.add_argument("--db", default="data/kpis.db")
    args = parser.parse_args()

    summary = run(Path(args.data_dir), Path(args.db))
    print(json.dumps(summary, indent=2))


if __name__ == "__main__":
    main()
