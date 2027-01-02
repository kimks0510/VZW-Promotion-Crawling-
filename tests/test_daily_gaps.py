import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import daily_gaps


class DailyGapsTest(unittest.TestCase):
    def test_only_sources_without_todays_data_are_missing(self):
        today = "2027-01-02"
        fresh = {"observedDate": today, "stale": False}
        files = {
            "att-snapshot.json": {"meta": {"snapshotDate": today}, "promotions": [1],
                                  "preservedBrands": ["Apple"]},
            "tmobile-snapshot.json": {"meta": {"snapshotDate": today}, "promotions": [1]},
            "manufacturer-direct.json": {"manufacturers": {"Apple": fresh}},
            "channels.json": {"channels": {"BBY": {**fresh, "stale": True}, "Dish": fresh}},
            "plan-catalog.json": {"carriers": {"AT&T": {"checkedDate": today}}},
            "ca/canada.json": {"observedDate": today, "bell": {"stale": False}},
            "verizon-lookups.json": {"productPages": today, "models": {
                "A": {"date": today, "offers": [["p", 900]]}}},
            "verizon-deep-promotions-by-model.json": {"promotions": [
                {"headlineModel": "A", "brand": "Apple", "headlineCredit": 900,
                 "legacy": {"promoType": "BIC", "promotionId": "p"}}]},
        }
        kept = daily_gaps.DATA
        with tempfile.TemporaryDirectory() as folder:
            daily_gaps.DATA = Path(folder)
            try:
                everything = daily_gaps.gaps(today)
                (Path(folder) / "ca").mkdir()
                for name, value in files.items():
                    (Path(folder) / name).write_text(json.dumps(value), encoding="utf-8")
                found = daily_gaps.gaps(today)
            finally:
                daily_gaps.DATA = kept
        self.assertTrue(all(everything.values()))
        self.assertEqual([n for n, gap in found.items() if gap], ["att", "channels"])


if __name__ == "__main__":
    unittest.main()
