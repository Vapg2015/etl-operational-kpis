"""Generate reproducible synthetic operational data.

The data describes a fictional network of service units. It is generated
from scratch with a fixed seed and intentionally contains dirty records
(duplicates, nulls, inconsistent dates and divergent category spellings)
so the ETL step has real cleaning work to do.

Usage:
    python src/generate_data.py [--output-dir data] [--seed 42]
"""

from __future__ import annotations

import argparse
import csv
import random
from datetime import datetime, timedelta
from pathlib import Path

UNITS = [
    (1, "Unit Alpha", "Belo Horizonte", "Metropolitan"),
    (2, "Unit Bravo", "Contagem", "Metropolitan"),
    (3, "Unit Charlie", "Betim", "Metropolitan"),
    (4, "Unit Delta", "Nova Lima", "Metropolitan"),
    (5, "Unit Echo", "Sabara", "Metropolitan"),
    (6, "Unit Foxtrot", "Santa Luzia", "Metropolitan"),
]

# Canonical categories and the messy spellings the source system emits.
CATEGORY_VARIANTS = {
    "printing": ["printing", "Printing", "PRINTING ", " print"],
    "access": ["access", "Access", "ACCESS", "acesso"],
    "hardware": ["hardware", "Hardware", "HARDWARE ", "hw"],
    "software": ["software", "Software", "SOFTWARE", "sw"],
    "network": ["network", "Network", "NETWORK ", "rede"],
}

PRIORITY_VARIANTS = {
    "low": ["low", "Low", "LOW", "baixa"],
    "medium": ["medium", "Medium", "MEDIUM", "media"],
    "high": ["high", "High", "HIGH ", "alta"],
    "critical": ["critical", "Critical", "CRITICAL", "critica"],
}

# SLA target in hours per priority; used later by the SQL ranking.
SLA_HOURS = {"low": 72, "medium": 48, "high": 24, "critical": 8}

COST_TYPES = ["supplies", "maintenance", "outsourcing", "energy"]


def _format_date(rng: random.Random, moment: datetime) -> str:
    """Emit dates in mixed formats, like a real legacy source would."""
    fmt = rng.choice(
        ["%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%d/%m/%Y %H:%M", "%Y/%m/%d %H:%M"]
    )
    return moment.strftime(fmt)


def generate_units(rng: random.Random) -> list[dict]:
    rows = []
    for unit_id, name, city, region in UNITS:
        rows.append(
            {
                "unit_id": unit_id,
                "unit_name": name,
                "city": city,
                "region": region,
                "opened_at": f"20{rng.randint(15, 22)}-{rng.randint(1, 12):02d}-15",
                "status": rng.choice(["active", "Active", "ACTIVE"]),
            }
        )
    # Dirty: a duplicated unit row, as exported twice by the source.
    rows.append(dict(rows[0]))
    return rows


def generate_requests(rng: random.Random, total: int = 2400) -> list[dict]:
    rows: list[dict] = []
    start = datetime(2025, 1, 1)
    categories = list(CATEGORY_VARIANTS)
    priorities = list(PRIORITY_VARIANTS)
    weights = [0.42, 0.34, 0.18, 0.06]

    for index in range(1, total + 1):
        unit_id = rng.choice([u[0] for u in UNITS])
        category = rng.choices(categories, weights=[0.34, 0.22, 0.18, 0.16, 0.10])[0]
        priority = rng.choices(priorities, weights=weights)[0]
        created = start + timedelta(
            days=rng.randint(0, 364),
            hours=rng.randint(0, 23),
            minutes=rng.randint(0, 59),
        )
        # Resolution time: mostly inside the SLA, sometimes beyond it.
        sla = SLA_HOURS[priority]
        if rng.random() < 0.82:
            resolution_hours = rng.uniform(0.5, sla)
        else:
            resolution_hours = rng.uniform(sla, sla * 3)
        resolved = created + timedelta(hours=resolution_hours)
        status = rng.choices(
            ["resolved", "open", "cancelled"], weights=[0.9, 0.07, 0.03]
        )[0]

        row = {
            "request_id": f"REQ-{index:05d}",
            "unit_id": unit_id,
            "category": rng.choice(CATEGORY_VARIANTS[category]),
            "priority": rng.choice(PRIORITY_VARIANTS[priority]),
            "created_at": _format_date(rng, created),
            "resolved_at": _format_date(rng, resolved) if status == "resolved" else "",
            "status": status,
        }
        rows.append(row)

    # --- Intentional dirt -------------------------------------------------
    # Duplicated request ids (same record exported twice).
    for row in rng.sample(rows, 40):
        rows.append(dict(row))
    # Missing unit / unknown unit.
    for row in rng.sample(rows, 15):
        row["unit_id"] = ""
    for row in rng.sample(rows, 10):
        row["unit_id"] = 999
    # Missing or unknown category.
    for row in rng.sample(rows, 12):
        row["category"] = ""
    for row in rng.sample(rows, 8):
        row["category"] = "other-unknown"
    # Invalid creation date.
    for row in rng.sample(rows, 10):
        row["created_at"] = "not-a-date"
    # Resolution before creation (clock/export inconsistency).
    for row in rng.sample(rows, 10):
        row["status"] = "resolved"
        row["created_at"] = "2025-06-10 10:00:00"
        row["resolved_at"] = "2025-06-09 10:00:00"
    # Missing request id.
    for row in rng.sample(rows, 5):
        row["request_id"] = ""

    rng.shuffle(rows)
    return rows


def generate_costs(rng: random.Random) -> list[dict]:
    rows = []
    for unit_id, *_ in UNITS:
        base = rng.uniform(8000, 20000)
        for month in range(1, 13):
            for cost_type in COST_TYPES:
                amount = base * rng.uniform(0.15, 0.45)
                rows.append(
                    {
                        "unit_id": unit_id,
                        "month": f"2025-{month:02d}",
                        "cost_type": cost_type,
                        "amount": f"{amount:.2f}",
                    }
                )
    # Dirty: negative amount and an unknown unit.
    rows.append(
        {"unit_id": 1, "month": "2025-03", "cost_type": "supplies", "amount": "-120.00"}
    )
    rows.append(
        {"unit_id": 999, "month": "2025-03", "cost_type": "energy", "amount": "500.00"}
    )
    # Dirty: duplicated cost row.
    rows.append(dict(rows[0]))
    rng.shuffle(rows)
    return rows


def _write_csv(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output-dir", default="data")
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()

    rng = random.Random(args.seed)
    output = Path(args.output_dir)
    datasets = {
        "units.csv": generate_units(rng),
        "requests.csv": generate_requests(rng),
        "monthly_costs.csv": generate_costs(rng),
    }
    for filename, rows in datasets.items():
        _write_csv(output / filename, rows)
        print(f"{filename}: {len(rows)} rows")


if __name__ == "__main__":
    main()
