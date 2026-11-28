"""Refresh the dashboard, query settlement gaps, or cross-check order totals."""

import argparse
import csv
import json
import sqlite3
import sys
import tempfile
from collections import defaultdict
from contextlib import closing
from pathlib import Path

from reconciliation import InvalidBatch, load, order_details, parse_day, unmatched, unresolved_by_channel


TEMPLATE = Path(__file__).with_name("dashboard.html")


def report_data(db, as_of, counts, duplicates):
    orders = order_details(db)
    traced_orders = {row["order_id"] for row in orders} | {item["order"] for item in duplicates}
    records = defaultdict(lambda: {"payments": [], "shipments": []})
    for source, key in (("payments", "event_id"), ("shipments", "shipment_id")):
        for row in db.execute(f"SELECT * FROM {source} ORDER BY {key}"):
            if row["order_id"] in traced_orders:
                records[row["order_id"]][source].append(dict(row))
    for order in orders:
        order["records"] = records[order["order_id"]]
    for item in duplicates:
        order = db.execute("SELECT * FROM orders WHERE order_id = ?", (item["order"],)).fetchone()
        item["order_detail"] = dict(order) if order else None
        item["records"] = records[item["order"]]
    return {
        "as_of": as_of,
        "sources": counts,
        "weekly": [dict(row) for row in db.execute("SELECT * FROM weekly_metrics ORDER BY week_start, channel, route")],
        "order_exceptions": orders,
        "duplicates": duplicates,
        "unmatched": unmatched(db),
    }


def spreadsheet_data(db, folder, as_of, start, end):
    controls = {
        row["order_id"]: dict(row)
        for row in db.execute("""
            SELECT order_id, expected_settlement_idr, approved_refund_idr, settled_idr, refunded_idr,
                   net_variance_idr, gross_gap_idr
            FROM order_reconciliation WHERE ordered_on BETWEEN ? AND ? ORDER BY order_id
        """, (start, end))
    }
    # Preserve raw text and duplicate rows for the independent browser calculation.
    def extract(source, columns, include):
        with (folder / f"{source}.csv").open(encoding="utf-8-sig", newline="") as handle:
            return [[row[column] for column in columns] for row in csv.DictReader(handle) if include(row)]

    orders = extract(
        "orders", ("order_id", "ordered_on", "channel", "status", "amount_idr", "approved_refund_idr"),
        lambda row: start <= row["ordered_on"].strip() <= end,
    )
    order_ids = {row[0].strip() for row in orders}
    payments = extract(
        "payments", ("event_id", "order_id", "kind", "amount_idr", "event_on"),
        lambda row: row["order_id"].strip() in order_ids,
    )
    return {"as_of": as_of, "start": start, "end": end, "orders": orders, "payments": payments, "sql": controls}


def publish(data, output, template=TEMPLATE):
    # Escape the opening delimiter before placing JSON inside an HTML script element.
    payload = json.dumps(data, separators=(",", ":")).replace("<", "\\u003c")
    html = template.read_text(encoding="utf-8").replace("<!--REPORT_DATA-->", payload)
    output.parent.mkdir(parents=True, exist_ok=True)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as handle:
            temp = Path(handle.name)
            handle.write(html)
        temp.replace(output)
    finally:
        if temp is not None:
            temp.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    refresh = commands.add_parser("refresh", help="validate the feeds and publish a local HTML report")
    refresh.add_argument("folder", type=Path)
    refresh.add_argument("--output", type=Path, default=Path("work/dashboard.html"))
    query = commands.add_parser("query", help="print unresolved settlement by channel as CSV")
    query.add_argument("folder", type=Path)
    query.add_argument("--start", required=True)
    query.add_argument("--end", required=True)
    spreadsheet = commands.add_parser("spreadsheet", help="generate a local spreadsheet cross-check")
    spreadsheet.add_argument("folder", type=Path)
    spreadsheet.add_argument("--start", required=True)
    spreadsheet.add_argument("--end", required=True)
    spreadsheet.add_argument("--output", type=Path, default=Path("work/spreadsheet.html"))
    args = parser.parse_args()

    try:
        if args.command != "query":
            protected = {args.folder.resolve(), *(p.resolve() for p in args.folder.iterdir())}
            if args.output.resolve() in protected:
                raise InvalidBatch("the output path would overwrite a source file")
            if args.output.suffix.lower() != ".html":
                raise InvalidBatch("the output filename must end in .html")
        with closing(sqlite3.connect(":memory:")) as db:
            as_of, counts, duplicates = load(db, args.folder)
            if args.command != "refresh":
                start, end = parse_day(args.start), parse_day(args.end)
                if start > end or str(end) > as_of:
                    raise InvalidBatch(f"{args.command} requires start ≤ end ≤ snapshot as-of date")
            if args.command == "refresh":
                data = report_data(db, as_of, counts, duplicates)
                publish(data, args.output)
                print(f"Published {args.output} as of {as_of}")
            elif args.command == "spreadsheet":
                data = spreadsheet_data(db, args.folder, as_of, str(start), str(end))
                publish(data, args.output, TEMPLATE.with_name("spreadsheet.html"))
                print(f"Published {args.output} for {start} through {end}, as of {as_of}")
            else:
                rows = unresolved_by_channel(db, str(start), str(end))
                writer = csv.writer(sys.stdout, lineterminator="\n")
                writer.writerow(column[0] for column in rows.description)
                writer.writerows(rows)
    except (InvalidBatch, OSError, UnicodeError, csv.Error, json.JSONDecodeError, sqlite3.Error) as error:
        print(f"{args.command.capitalize()} failed: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
