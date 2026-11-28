import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from feeds import generate
from reconciliation import InvalidBatch, load, unmatched, unresolved_by_channel


class ReconciliationTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name)

    def test_seeded_discrepancies_and_split_payment(self):
        generate(self.folder, "initial")
        with closing(sqlite3.connect(":memory:")) as db:
            as_of, counts, duplicates = load(db, self.folder)
            cases = {
                row["order_id"]: row
                for row in db.execute("SELECT * FROM order_reconciliation WHERE ordered_on = '2026-09-05'")
            }
            self.assertEqual(as_of, "2026-09-13")
            self.assertEqual(counts["payments"]["raw"] - counts["payments"]["loaded"], 1)
            self.assertEqual([item["order"] for item in duplicates], ["O33-04"])
            self.assertEqual(
                [(item["source"], item["record"]) for item in unmatched(db)],
                [("payments", "P-ORPHAN"), ("shipments", "S-ORPHAN")],
            )
            self.assertEqual(cases["O33-03"]["settlement_state"], "Unresolved")
            self.assertEqual(cases["O33-03"]["net_variance_idr"], -125_000)
            self.assertEqual(cases["O33-04"]["settlement_state"], "Balanced")
            self.assertEqual(cases["O33-06"]["net_variance_idr"], 70_625)
            self.assertEqual(cases["O33-07"]["shipment_state"], "Overdue")
            self.assertEqual(cases["O33-08"]["late_settlement"], 1)
            split = cases["O33-00"]
            self.assertEqual(split["settled_idr"], 317_500)
            self.assertEqual(split["settlement_state"], "Balanced")
            self.assertEqual(split["week_start"], "2026-08-31")
            self.assertEqual(
                [tuple(row) for row in unresolved_by_channel(db, "2026-09-05", "2026-09-05")],
                [("App", 2, -54_375, 195_625)],
            )
            weekly = db.execute("""
                SELECT SUM(order_count), SUM(expected_net_idr), SUM(observed_net_idr), SUM(net_variance_idr),
                       SUM(pending_variance_idr), SUM(unresolved_variance_idr)
                FROM weekly_metrics
            """).fetchone()
            self.assertEqual(weekly[0], counts["orders"]["loaded"])
            self.assertEqual(weekly[2] - weekly[1], weekly[3])
            self.assertEqual(weekly[4] + weekly[5], weekly[3])

            # Check the independent source ledger, excluding the unmatched event.
            ledger_net = db.execute("""
                SELECT SUM(CASE WHEN kind = 'refund' THEN -amount_idr ELSE amount_idr END)
                FROM payments WHERE order_id IN (SELECT order_id FROM orders)
            """).fetchone()[0]
            self.assertEqual(ledger_net, weekly[2])
            shipment_control = db.execute("""
                SELECT SUM(on_time_count), SUM(shipped_count), SUM(overdue_count)
                FROM weekly_metrics WHERE week_start = '2026-08-31'
            """).fetchone()
            self.assertEqual(tuple(shipment_control), (76, 89, 1))

    def test_clean_and_next_batches(self):
        generate(self.folder, "clean")
        with closing(sqlite3.connect(":memory:")) as db:
            _, _, duplicates = load(db, self.folder)
            self.assertFalse(duplicates)
            self.assertFalse(unmatched(db))
            self.assertEqual(db.execute("SELECT SUM(unresolved_count) FROM weekly_metrics").fetchone()[0], 0)
            first_week = tuple(db.execute("""
                SELECT SUM(order_count), SUM(observed_net_idr)
                FROM weekly_metrics WHERE week_start = '2026-08-03'
            """).fetchone())
            self.assertEqual(first_week[0], 84)

        generate(self.folder, "next")
        with closing(sqlite3.connect(":memory:")) as db:
            load(db, self.folder)
            self.assertEqual(db.execute("SELECT MAX(week_start) FROM weekly_metrics").fetchone()[0], "2026-09-14")
            self.assertEqual(tuple(db.execute("""
                SELECT SUM(order_count), SUM(observed_net_idr)
                FROM weekly_metrics WHERE week_start = '2026-08-03'
            """).fetchone()), first_week)

    def test_conflicting_duplicate_rejects_batch(self):
        generate(self.folder, "clean")
        path = self.folder / "orders.csv"
        with path.open("a", encoding="utf-8") as handle:
            handle.write("O00-00,2026-08-03,Web,Metro,cancelled,300,0\n")
        with closing(sqlite3.connect(":memory:")) as db:
            with self.assertRaisesRegex(InvalidBatch, "conflicting records for O00-00"):
                load(db, self.folder)

    def test_blank_join_key_rejects_batch(self):
        generate(self.folder, "clean")
        path = self.folder / "payments.csv"
        with path.open("a", encoding="utf-8") as handle:
            handle.write("P-TEST,,2026-09-10,settlement,200\n")
        with closing(sqlite3.connect(":memory:")) as db:
            with self.assertRaisesRegex(InvalidBatch, "order_id is blank"):
                load(db, self.folder)


if __name__ == "__main__":
    unittest.main()
