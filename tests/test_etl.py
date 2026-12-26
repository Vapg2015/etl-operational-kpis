"""Tests for cleaning/validation rules and the end-to-end ETL.

Written with the standard-library unittest runner so they execute with
zero extra dependencies:

    python -m unittest discover -s tests -v
"""

from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "src"))

import etl  # noqa: E402
import generate_data  # noqa: E402
from quality_checks import (  # noqa: E402
    normalize_category,
    normalize_priority,
    parse_datetime,
    validate_cost,
    validate_request,
)

KNOWN_UNITS = {1, 2, 3}


def valid_request(**overrides) -> dict:
    row = {
        "request_id": "REQ-00001",
        "unit_id": "1",
        "category": "Printing",
        "priority": "alta",
        "created_at": "2025-01-10 09:00:00",
        "resolved_at": "2025-01-10 15:00:00",
        "status": "resolved",
    }
    row.update(overrides)
    return row


class TestNormalization(unittest.TestCase):
    def test_category_aliases_and_case(self):
        self.assertEqual(normalize_category(" PRINTING "), "printing")
        self.assertEqual(normalize_category("acesso"), "access")
        self.assertEqual(normalize_category("hw"), "hardware")
        self.assertIsNone(normalize_category("unknown-thing"))
        self.assertIsNone(normalize_category(""))

    def test_priority_aliases_in_portuguese(self):
        self.assertEqual(normalize_priority("alta"), "high")
        self.assertEqual(normalize_priority("CRÍTICA"), "critical")
        self.assertIsNone(normalize_priority("urgent"))

    def test_mixed_date_formats(self):
        self.assertIsNotNone(parse_datetime("2025-01-10 09:00:00"))
        self.assertIsNotNone(parse_datetime("10/01/2025 09:00"))
        self.assertIsNotNone(parse_datetime("2025/01/10"))
        self.assertIsNone(parse_datetime("not-a-date"))
        self.assertIsNone(parse_datetime(""))


class TestValidation(unittest.TestCase):
    def test_valid_request_passes(self):
        self.assertIsNone(validate_request(valid_request(), KNOWN_UNITS))

    def test_rejection_reasons(self):
        cases = [
            ({"request_id": ""}, "missing_request_id"),
            ({"unit_id": ""}, "missing_unit"),
            ({"unit_id": "999"}, "unknown_unit"),
            ({"category": ""}, "missing_category"),
            ({"category": "other-unknown"}, "unknown_category"),
            ({"created_at": "not-a-date"}, "invalid_created_at"),
            ({"resolved_at": "2025-01-09 09:00:00"}, "resolved_before_created"),
            ({"resolved_at": ""}, "missing_resolved_at"),
        ]
        for overrides, reason in cases:
            with self.subTest(reason=reason):
                self.assertEqual(
                    validate_request(valid_request(**overrides), KNOWN_UNITS),
                    reason,
                )

    def test_open_request_needs_no_resolution_date(self):
        row = valid_request(status="open", resolved_at="")
        self.assertIsNone(validate_request(row, KNOWN_UNITS))

    def test_cost_validation(self):
        base = {
            "unit_id": "1", "month": "2025-03",
            "cost_type": "supplies", "amount": "100.00",
        }
        self.assertIsNone(validate_cost(base, KNOWN_UNITS))
        self.assertEqual(
            validate_cost({**base, "amount": "-1"}, KNOWN_UNITS),
            "negative_amount",
        )
        self.assertEqual(
            validate_cost({**base, "unit_id": "999"}, KNOWN_UNITS),
            "unknown_unit",
        )
        self.assertEqual(
            validate_cost({**base, "month": "03/2025"}, KNOWN_UNITS),
            "invalid_month",
        )


class TestCleaning(unittest.TestCase):
    def test_deduplication_and_rejected_report(self):
        rows = [valid_request(), valid_request()]  # same request_id twice
        clean, rejected = etl.clean_requests(rows, KNOWN_UNITS)
        self.assertEqual(len(clean), 1)
        self.assertEqual(len(rejected), 1)
        self.assertEqual(rejected[0]["reason"], "duplicate_request_id")
        self.assertEqual(clean[0]["category"], "printing")
        self.assertEqual(clean[0]["priority"], "high")
        self.assertEqual(clean[0]["resolution_hours"], 6.0)


class TestEndToEnd(unittest.TestCase):
    def test_pipeline_is_reproducible_and_loads(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = tmp_path / "data"
            data_dir.mkdir()

            import random

            rng = random.Random(42)
            generate_data._write_csv(
                data_dir / "units.csv", generate_data.generate_units(rng)
            )
            generate_data._write_csv(
                data_dir / "requests.csv", generate_data.generate_requests(rng)
            )
            generate_data._write_csv(
                data_dir / "monthly_costs.csv", generate_data.generate_costs(rng)
            )

            db_path = tmp_path / "kpis.db"
            summary = etl.run(data_dir, db_path)

            self.assertGreater(summary["loaded"]["fact_request"], 2000)
            self.assertGreater(summary["rejected_total"], 0)
            self.assertEqual(summary["loaded"]["dim_unit"], 6)

            with sqlite3.connect(db_path) as conn:
                total, resolved = conn.execute(
                    "SELECT COUNT(*), SUM(status = 'resolved') "
                    "FROM fact_request"
                ).fetchone()
                rejected_rows = conn.execute(
                    "SELECT COUNT(*) FROM rejected_records"
                ).fetchone()[0]
            self.assertEqual(total, summary["loaded"]["fact_request"])
            self.assertGreater(resolved, 0)
            self.assertEqual(rejected_rows, summary["rejected_total"])


if __name__ == "__main__":
    unittest.main()
