"""Validate snapshots and calculate order-level and weekly reporting data."""

import csv
import json
import re
import sqlite3
from datetime import date
from pathlib import Path

from feeds import FIELDS


SQL = Path(__file__).with_name("reconcile.sql").read_text(encoding="utf-8")
DATE_FIELDS = {"ordered_on", "event_on", "shipped_on", "promised_on"}
AMOUNT_FIELDS = {"amount_idr", "approved_refund_idr"}
ALLOWED_VALUES = {"status": {"paid", "cancelled"}, "kind": {"settlement", "refund"}}


class InvalidBatch(ValueError):
    """A source defect prevents publication of the batch."""


def parse_day(value):
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        raise InvalidBatch(f"expected a YYYY-MM-DD date, got {value!r}")
    try:
        return date.fromisoformat(value)
    except ValueError as error:
        raise InvalidBatch(f"invalid date {value!r}") from error


def snapshot_dates(folder):
    manifest = json.loads((folder / "snapshots.json").read_text(encoding="utf-8"))
    if not isinstance(manifest, dict) or not isinstance(manifest.get("snapshots"), dict):
        raise InvalidBatch("snapshot manifest must declare an as_of date and source snapshot dates")
    as_of = parse_day(manifest.get("as_of"))
    snapshots = {source: parse_day(manifest["snapshots"].get(source)) for source in FIELDS}
    for source, snapshot in snapshots.items():
        age = (as_of - snapshot).days
        if age < 0 or age > 1:
            raise InvalidBatch(f"{source} snapshot {snapshot} falls outside the one-day freshness window for {as_of}")
    return as_of, snapshots


def parse_row(fields, values, snapshot):
    row = {}
    for field, value in zip(fields, values, strict=True):
        value = value.strip()
        if not value:
            raise InvalidBatch(f"{field} is blank")
        if field in DATE_FIELDS:
            parsed = parse_day(value)
            if field != "promised_on" and parsed > snapshot:
                raise InvalidBatch(f"{field} is after the source snapshot date")
        if field in AMOUNT_FIELDS:
            if not re.fullmatch(r"[0-9]{1,12}", value):
                raise InvalidBatch(f"{field} must be a non-negative whole rupiah amount")
            value = int(value)
        if field in ALLOWED_VALUES and value not in ALLOWED_VALUES[field]:
            raise InvalidBatch(f"unrecognized {field} {value!r}")
        row[field] = value
    if "approved_refund_idr" in row:
        refund_limit = row["amount_idr"] if row["status"] == "paid" else 0
        if row["approved_refund_idr"] > refund_limit:
            raise InvalidBatch("approved refund exceeds the amount available to refund")
    if "event_id" in row and row["amount_idr"] == 0:
        raise InvalidBatch("payment event amount must be positive")
    return tuple(row.values())


def read_source(path, fields, snapshot):
    rows = {}
    duplicates = []
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.reader(handle, strict=True)
        if tuple(next(reader, [])) != fields:
            raise InvalidBatch(f"{path.name}: expected columns {', '.join(fields)}")
        for values in reader:
            try:
                if len(values) != len(fields):
                    raise InvalidBatch("incorrect number of columns")
                row = parse_row(fields, values, snapshot)
                key = row[0]
                if key in rows:
                    if rows[key] != row:
                        raise InvalidBatch(f"conflicting records for {key}")
                    duplicates.append({"record": key, "order": key if fields[0] == "order_id" else row[1]})
                else:
                    rows[key] = row
            except InvalidBatch as error:
                raise InvalidBatch(f"{path.name}:{reader.line_num}: {error}") from error
    return rows, duplicates


def load(db, folder):
    as_of, snapshots = snapshot_dates(folder)
    db.row_factory = sqlite3.Row
    db.executescript(SQL)
    db.execute("INSERT INTO reporting_cutoff VALUES (?)", (str(as_of),))
    counts = {}
    duplicates = []
    for source, fields in FIELDS.items():
        rows, repeated = read_source(folder / f"{source}.csv", fields, snapshots[source])
        counts[source] = {"raw": len(rows) + len(repeated), "loaded": len(rows), "snapshot": str(snapshots[source])}
        duplicates.extend({"source": source, **record} for record in repeated)
        placeholders = ", ".join("?" for _ in fields)
        try:
            db.executemany(f"INSERT INTO {source} VALUES ({placeholders})", rows.values())
        except sqlite3.IntegrityError as error:
            raise InvalidBatch(f"{source}: invalid record grain ({error})") from error

    for source, field in (("payments", "event_on"), ("shipments", "shipped_on"), ("shipments", "promised_on")):
        early = db.execute(f"""
            SELECT s.order_id FROM {source} AS s JOIN orders AS o USING (order_id)
            WHERE s.{field} < o.ordered_on LIMIT 1
        """).fetchone()
        if early:
            raise InvalidBatch(f"{source}: {field} precedes order date for {early['order_id']}")

    return str(as_of), counts, duplicates


def unmatched(db):
    exceptions = []
    for source, key, day in (("payments", "event_id", "event_on"), ("shipments", "shipment_id", "shipped_on")):
        for row in db.execute(f"""
            SELECT s.* FROM {source} AS s LEFT JOIN orders AS o USING (order_id)
            WHERE o.order_id IS NULL ORDER BY s.{day}, s.{key}
        """):
            exceptions.append({
                "source": source, "record": row[key], "order": row["order_id"],
                "date": row[day], "detail": dict(row),
            })
    return exceptions


def order_details(db):
    return [dict(row) for row in db.execute("""
        SELECT * FROM order_reconciliation
        WHERE settlement_state <> 'Balanced' OR late_settlement
           OR shipment_state IN ('Late', 'Overdue', 'Cancelled but shipped')
        ORDER BY ordered_on, order_id
    """)]


def unresolved_by_channel(db, start, end):
    return db.execute("""
        SELECT channel, COUNT(*) AS unresolved_orders,
               SUM(net_variance_idr) AS signed_variance_idr,
               SUM(gross_gap_idr) AS gross_gap_idr
        FROM order_reconciliation
        WHERE settlement_state = 'Unresolved' AND ordered_on BETWEEN ? AND ?
        GROUP BY channel
        ORDER BY gross_gap_idr DESC, channel
    """, (start, end))
