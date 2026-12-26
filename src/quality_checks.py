"""Cleaning and validation rules for the operational KPI pipeline.

Every rule either normalizes a value or rejects the record with a stable
reason code. Rejected records are never silently dropped: the ETL loads
them into a `rejected_records` table so the source issues stay auditable.
"""

from __future__ import annotations

import unicodedata
from datetime import datetime

CATEGORY_ALIASES = {
    "printing": "printing",
    "print": "printing",
    "access": "access",
    "acesso": "access",
    "hardware": "hardware",
    "hw": "hardware",
    "software": "software",
    "sw": "software",
    "network": "network",
    "rede": "network",
}

PRIORITY_ALIASES = {
    "low": "low",
    "baixa": "low",
    "medium": "medium",
    "media": "medium",
    "high": "high",
    "alta": "high",
    "critical": "critical",
    "critica": "critical",
}

STATUS_ALIASES = {
    "resolved": "resolved",
    "open": "open",
    "cancelled": "cancelled",
    "canceled": "cancelled",
    "active": "active",
}

DATE_FORMATS = (
    "%Y-%m-%d %H:%M:%S",
    "%d/%m/%Y %H:%M",
    "%Y/%m/%d %H:%M",
    "%Y/%m/%d",
    "%Y-%m-%d",
)


def normalize_text(value: object) -> str:
    """Lowercase, strip and remove accents for alias matching."""
    text = "" if value is None else str(value)
    text = unicodedata.normalize("NFKD", text.strip().lower())
    return "".join(char for char in text if not unicodedata.combining(char))


def normalize_category(value: object) -> str | None:
    return CATEGORY_ALIASES.get(normalize_text(value))


def normalize_priority(value: object) -> str | None:
    return PRIORITY_ALIASES.get(normalize_text(value))


def normalize_status(value: object) -> str | None:
    return STATUS_ALIASES.get(normalize_text(value))


def parse_datetime(value: object) -> datetime | None:
    text = "" if value is None else str(value).strip()
    if not text:
        return None
    for fmt in DATE_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            continue
    return None


def validate_request(row: dict, known_unit_ids: set[int]) -> str | None:
    """Return a rejection reason code, or None when the row is valid.

    Expects raw string values as read from CSV; normalization happens in
    the ETL after validation so rejected rows keep their original shape.
    """
    if not str(row.get("request_id") or "").strip():
        return "missing_request_id"

    unit_raw = str(row.get("unit_id") or "").strip()
    if not unit_raw:
        return "missing_unit"
    try:
        unit_id = int(float(unit_raw))
    except ValueError:
        return "invalid_unit"
    if unit_id not in known_unit_ids:
        return "unknown_unit"

    if not str(row.get("category") or "").strip():
        return "missing_category"
    if normalize_category(row.get("category")) is None:
        return "unknown_category"
    if normalize_priority(row.get("priority")) is None:
        return "unknown_priority"
    if normalize_status(row.get("status")) is None:
        return "unknown_status"

    created = parse_datetime(row.get("created_at"))
    if created is None:
        return "invalid_created_at"

    if normalize_status(row.get("status")) == "resolved":
        resolved = parse_datetime(row.get("resolved_at"))
        if resolved is None:
            return "missing_resolved_at"
        if resolved < created:
            return "resolved_before_created"

    return None


def validate_cost(row: dict, known_unit_ids: set[int]) -> str | None:
    unit_raw = str(row.get("unit_id") or "").strip()
    if not unit_raw:
        return "missing_unit"
    try:
        unit_id = int(float(unit_raw))
    except ValueError:
        return "invalid_unit"
    if unit_id not in known_unit_ids:
        return "unknown_unit"

    month = str(row.get("month") or "").strip()
    try:
        datetime.strptime(month, "%Y-%m")
    except ValueError:
        return "invalid_month"

    try:
        amount = float(str(row.get("amount") or "").replace(",", "."))
    except ValueError:
        return "invalid_amount"
    if amount < 0:
        return "negative_amount"

    if not str(row.get("cost_type") or "").strip():
        return "missing_cost_type"
    return None
