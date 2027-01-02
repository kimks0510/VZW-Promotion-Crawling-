import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import check_freshness as fresh  # noqa: E402


class FreshnessTest(unittest.TestCase):
    def run_days(self, rows):
        state = {}
        for today, read, credit in rows:
            payload = [{"model": "P", "credit": credit, "observedDate": read}]
            state = fresh.check({"Verizon": (read, payload)}, state, today)
        return state["Verizon"]

    def test_new_date_on_old_values_is_noticed(self):
        rows = [(f"2027-01-{d:02}", f"2027-01-{d:02}", 100) for d in range(1, 8)]
        self.assertIsNone(self.run_days(rows)["problem"])
        rows.append(("2027-01-08", "2027-01-08", 100))
        self.assertEqual(self.run_days(rows)["problem"], "unchanged")
        rows.append(("2027-01-09", "2027-01-09", 200))
        self.assertEqual((self.run_days(rows)["problem"], self.run_days(rows)["changedDate"]),
                         (None, "2027-01-09"))

    def test_source_not_read_for_two_days(self):
        self.assertIsNone(self.run_days([("2027-01-02", "2027-01-01", 1)])["problem"])
        self.assertEqual(self.run_days([("2027-01-03", "2027-01-01", 1)])["problem"], "unread")
        self.assertEqual(self.run_days([("2027-01-03", None, 1)])["problem"], "unread")


if __name__ == "__main__":
    unittest.main()
