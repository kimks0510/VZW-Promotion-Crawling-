"""Hermetic tests for the manufacturer direct collector (synthetic HTML)."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect_manufacturer as cm

BUY = """
<script type="application/ld+json">
{"@type":"Product","name":"Phone X Pro","offers":[{"@type":"AggregateOffer",
"lowPrice":999,"highPrice":1999}]}
</script>
<p>Get $35–$700 off a new Phone X Pro when you trade in an older phone.</p>
<p>Apple Card Monthly Installments (ACMI) is a 0% APR payment option.</p>
"""
TRADE = """
<table><caption>Phone Trade-In Values</caption>
<tr><th>Your device</th><th>Estimated trade-in value</th></tr>
<tr><td>Phone X</td><td>Up to $700</td></tr>
<tr><td>Phone Y</td><td>Up to $1,050</td></tr>
</table>
<table><caption>Other devices</caption>
<tr><td>Galaxy Z</td><td>Up to $125</td></tr>
</table>
"""
CARRIER = "<p>Buy a Phone X and get up to $1200 in bill credits over 36 months.</p>"


class ParseTest(unittest.TestCase):
    def test_products(self):
        self.assertEqual(cm.parse_products(BUY),
                         [{"model": "Phone X Pro", "listPriceFrom": 999,
                           "listPriceTo": 1999}])

    def test_trade_in_table(self):
        rows = cm.parse_trade_in_table(TRADE)
        self.assertEqual([(r["device"], r["maxCredit"]) for r in rows],
                         [("Phone X", 700), ("Phone Y", 1050), ("Galaxy Z", 125)])
        self.assertEqual(rows[0]["category"], "Phone Trade-In Values")

    def test_financing_and_carrier(self):
        fin = cm.parse_financing(BUY)
        self.assertEqual(fin["tradeInRange"], {"min": 35, "max": 700})
        self.assertIn("0% APR", fin["aprNote"])
        offers = cm.parse_carrier_offers(CARRIER)
        self.assertEqual(offers["maxCredit"], 1200)
        self.assertEqual(len(offers["excerpts"]), 1)


class CollectTest(unittest.TestCase):
    def test_collect_apple_uses_injected_fetcher(self):
        pages = {cm.APPLE_ROUTES["buy"]: BUY, cm.APPLE_ROUTES["tradeIn"]: TRADE,
                 cm.APPLE_ROUTES["carrierOffers"]: CARRIER}
        calls = []

        def fake_fetch(url):
            calls.append(url)
            return 200, pages[url]

        record = cm.collect_apple("2026-12-30", fetcher=fake_fetch,
                                  sleep=lambda _: None)
        self.assertEqual(len(calls), 3)
        self.assertEqual(record["channel"], "manufacturer")
        self.assertFalse(record["stale"])
        self.assertEqual(record["tradeIn"]["maxCredit"], 1050)

    def test_collect_apple_blocked_returns_none(self):
        record = cm.collect_apple("2026-12-30",
                                  fetcher=lambda url: (403, ""),
                                  sleep=lambda _: None)
        self.assertIsNone(record)

    def test_samsung_probe_records_status_only(self):
        probe = cm.probe_samsung("2026-12-30",
                                 fetcher=lambda url: (403, "<html>blocked</html>"),
                                 sleep=lambda _: None)
        self.assertTrue(probe["probeOnly"])
        self.assertEqual([r["status"] for r in probe["routes"]], [403, 403])
        self.assertNotIn("blocked", str(probe))


class UpdateDatasetTest(unittest.TestCase):
    def _apple(self, date="2026-12-29"):
        return {"channel": "manufacturer", "brand": "Apple",
                "observedDate": date, "stale": False, "products": [],
                "tradeIn": {"perModelTable": [{"device": "Phone X",
                                               "maxCredit": 700}],
                            "maxCredit": 700}}

    def test_failure_preserves_previous_with_own_date(self):
        previous = {"meta": {}, "manufacturers": {"Apple": self._apple()},
                    "tradeInHistory": [{"date": "2026-12-29", "brand": "Apple",
                                        "perModelTable": []}]}
        probe = {"brand": "Samsung", "probeDate": "2026-12-30", "routes": []}
        dataset = cm.update_dataset(previous, None, probe, "2026-12-30")
        apple = dataset["manufacturers"]["Apple"]
        self.assertTrue(apple["stale"])
        self.assertEqual(apple["observedDate"], "2026-12-29")
        self.assertEqual(len(dataset["tradeInHistory"]), 1)

    def test_success_appends_history_once_per_date(self):
        probe = {"brand": "Samsung", "probeDate": "2026-12-30", "routes": []}
        dataset = cm.update_dataset(None, self._apple("2026-12-30"), probe,
                                    "2026-12-30")
        dataset = cm.update_dataset(dataset, self._apple("2026-12-30"), probe,
                                    "2026-12-30")
        self.assertEqual(len(dataset["tradeInHistory"]), 1)
        self.assertFalse(dataset["manufacturers"]["Apple"]["stale"])


if __name__ == "__main__":
    unittest.main()
