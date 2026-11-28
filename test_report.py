import json
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from feeds import generate


class ReportTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(dir=Path.cwd())
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.folder = self.root / "snapshot"
        self.output = self.root / "report.html"
        generate(self.folder, "initial")

    def run_report(self, command, *args):
        return subprocess.run(
            [sys.executable, str(Path(__file__).with_name("report.py")), command, str(self.folder), *args],
            capture_output=True, text=True,
        )

    def refresh(self):
        return self.run_report("refresh", "--output", str(self.output))

    def payload(self):
        html = self.output.read_text(encoding="utf-8")
        payload = re.search(r'<script id="report-data" type="application/json">(.*?)</script>', html)
        return json.loads(payload.group(1))

    def test_failed_refresh_preserves_report_and_valid_batch_recovers(self):
        first = self.refresh()
        self.assertEqual(first.returncode, 0, first.stderr)
        self.assertEqual(self.payload()["as_of"], "2026-09-13")
        original = self.output.read_bytes()
        self.assertEqual(self.refresh().returncode, 0)
        self.assertEqual(self.output.read_bytes(), original)

        generate(self.folder, "next")
        path = self.folder / "snapshots.json"
        manifest = json.loads(path.read_text(encoding="utf-8"))
        manifest["snapshots"]["payments"] = "2026-09-13"
        path.write_text(json.dumps(manifest), encoding="utf-8")
        stale = self.refresh()
        self.assertEqual(stale.returncode, 1)
        self.assertIn("payments snapshot", stale.stderr)
        self.assertEqual(self.output.read_bytes(), original)

        generate(self.folder, "next")
        with (self.folder / "payments.csv").open("a", encoding="utf-8") as handle:
            handle.write("P-MALFORMED,O00-01,2026-08-05,settlement,one hundred\n")
        malformed = self.refresh()
        self.assertEqual(malformed.returncode, 1)
        self.assertIn("whole rupiah amount", malformed.stderr)
        self.assertEqual(self.output.read_bytes(), original)

        generate(self.folder, "next")
        recovered = self.refresh()
        self.assertEqual(recovered.returncode, 0, recovered.stderr)
        self.assertEqual(self.payload()["as_of"], "2026-09-20")
        self.assertEqual(sum(row["order_count"] for row in self.payload()["weekly"]), 651)

    def test_query_date_boundaries(self):
        result = self.run_report("query", "--start", "2026-09-05", "--end", "2026-09-05")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.splitlines()[1:], ["App,2,-54375,195625"])
        beyond = self.run_report("query", "--start", "2026-09-05", "--end", "2026-09-30")
        self.assertEqual(beyond.returncode, 1)
        self.assertIn("snapshot as-of date", beyond.stderr)

    def test_spreadsheet_preserves_raw_duplicates_and_independent_sql_control(self):
        result = self.run_report("spreadsheet", "--start", "2026-09-05", "--end", "2026-09-05",
                                 "--output", str(self.output))
        self.assertEqual(result.returncode, 0, result.stderr)
        data = self.payload()
        self.assertEqual(len(data["orders"]), 14)
        self.assertEqual({row[1] for row in data["orders"]}, {"2026-09-05"})
        self.assertEqual(sum(row[0] == "PO33-04-0" for row in data["payments"]), 2)
        self.assertEqual(data["sql"]["O33-04"]["net_variance_idr"], 0)
        self.assertEqual(data["sql"]["O33-03"]["net_variance_idr"], -125_000)
        self.assertEqual(data["sql"]["O33-06"]["net_variance_idr"], 70_625)


if __name__ == "__main__":
    unittest.main()
