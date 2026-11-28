"""Generate and describe synthetic commerce feeds."""

import argparse
import csv
import json
from datetime import date, timedelta
from pathlib import Path


FIELDS = {
    "orders": ("order_id", "ordered_on", "channel", "route", "status", "amount_idr", "approved_refund_idr"),
    "payments": ("event_id", "order_id", "event_on", "kind", "amount_idr"),
    "shipments": ("shipment_id", "order_id", "shipped_on", "promised_on"),
}
FIRST_DAY = date(2026, 8, 3)
CUTOFFS = {"clean": date(2026, 9, 13), "initial": date(2026, 9, 13), "next": date(2026, 9, 20)}


def generate(folder, scenario):
    cutoff = CUTOFFS[scenario]
    folder.mkdir(parents=True, exist_ok=True)
    rows = {source: [] for source in FIELDS}
    for index in range((cutoff - FIRST_DAY).days + 1):
        day = FIRST_DAY + timedelta(days=index)
        for number in range(12 + index // 14):
            key = f"O{index:02d}-{number:02d}"
            channel = ("App", "Web", "Partner")[number % 3]
            route = ("Metro", "Regional")[number % 2]
            cancelled = (index + number) % (8 if index >= 28 and channel == "Partner" else 19) == 0
            amount = 90_000 + 17_500 * ((index + number * 3) % 20)
            refund = amount // 4 if not cancelled and (index + number) % 13 == 0 else 0
            suspect = scenario != "clean" and index == 33
            rows["orders"].append((key, day, channel, route, "cancelled" if cancelled else "paid", amount, refund))
            if cancelled:
                continue
            if not (suspect and number == 3):
                parts = (amount // 2, amount - amount // 2) if number % 5 == 0 else (amount,)
                for part, value in enumerate(parts):
                    event_day = day + timedelta(days=5 if suspect and number == 8 else 2)
                    if event_day <= cutoff:
                        event = (f"P{key}-{part}", key, event_day, "settlement", value)
                        rows["payments"].append(event)
                        if suspect and number == 4:
                            rows["payments"].append(event)
            if refund and not (suspect and number == 6) and day + timedelta(days=3) <= cutoff:
                rows["payments"].append((f"R{key}", key, day + timedelta(days=3), "refund", refund))
            if not (suspect and number == 7):
                promised = day + timedelta(days=3)
                delay = 3 if route == "Regional" and index >= 28 and number % 5 == 1 else 0
                shipped = day + timedelta(days=2 + delay)
                if shipped <= cutoff:
                    rows["shipments"].append((f"S{key}", key, shipped, promised))

    if scenario != "clean":
        rows["payments"].append(("P-ORPHAN", "O-UNKNOWN", date(2026, 9, 10), "settlement", 112_500))
        rows["shipments"].append(("S-ORPHAN", "O-UNKNOWN", date(2026, 9, 10), date(2026, 9, 11)))

    # Publish the feed manifest last. It declares snapshot dates independently of event dates.
    for source, fields in FIELDS.items():
        with (folder / f"{source}.csv").open("w", encoding="utf-8", newline="") as handle:
            writer = csv.writer(handle)
            writer.writerow(fields)
            writer.writerows(rows[source])
    manifest = {"as_of": str(cutoff), "snapshots": dict.fromkeys(FIELDS, str(cutoff))}
    (folder / "snapshots.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--scenario", choices=CUTOFFS, default="initial")
    args = parser.parse_args()
    generate(args.folder, args.scenario)
