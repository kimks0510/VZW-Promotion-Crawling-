import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect_channels as ch  # noqa: E402

BOOST = """
<p>iPhone 16e on us $0.00 $599.99 With device trade-in when you prepay
for 2 months of our Unlimited Premium Plan.</p>
<p>Samsung Galaxy A27 5G Free $379.99 When you prepay for 2 months of
our $60 Unlimited Premium Plan and keep your number.</p>
<p>Apple iPhone 17e $199.99 $699.99 When you prepay for 2 months of
our Unlimited Premium Plan and keep your number.</p>
"""

CRICKET = """
<table><tr><td>Samsung Galaxy A37</td><td>$0</td>
<td>See Samsung Galaxy A37 details</td></tr></table>
<p>Samsung Galaxy A37 when you switch to Cricket on a Supreme Unlimited
plan Ends 1/7/27</p>
<p>iPhone 16e on us and iPhone 17e for $99.99.</p>
"""

TRACFONE = """
<p>Get a free Samsung Galaxy A17 5G with a 3-month $50 Plan.</p>
<p>iPhone 16e Just $249</p>
"""

CABLE = """
<p>Galaxy S26 Ultra $1,000 off with Unlimited Plus Premium.</p>
<p>iPhone 18 Pro Max On us with eligible trade-in on Unlimited Plus
Premium.</p>
<p>Galaxy A37 free with Unlimited.</p>
"""

BBY = """
<p>Samsung - Galaxy S26 Ultra 256GB (Unlocked) - Black Rating 4.9
Year-End Deal $1,049.99 Save $350 Comp. Value: $1,399.99</p>
<p>Apple - iPhone 18 Pro Max 256GB (Unlocked) - Silver Rating 4.9
$1,199.99 Save $100 Comp. Value: $1,299.99</p>
"""


class ChannelsCollectorTest(unittest.TestCase):
    def test_boost_samsung_and_apple_upfront(self):
        offers = ch.parse_boost(BOOST)
        brands = {o["brand"] for o in offers}
        self.assertEqual(brands, {"Samsung", "Apple"})
        a27 = next(o for o in offers if "A27" in o["model"])
        self.assertEqual(a27["upfrontPrice"], 0.0)
        self.assertEqual(a27["retailPrice"], 379.99)
        self.assertEqual(a27["channelGroup"], "STR")
        self.assertEqual(a27["account"], "Dish")
        iphone = next(o for o in offers if o["model"] == "iPhone 16e")
        self.assertEqual(iphone["category"], "T/I")

    def test_cricket_parent_and_end_date(self):
        offers = ch.parse_cricket(CRICKET)
        models = {o["model"] for o in offers}
        self.assertIn("Galaxy A37", models)
        self.assertIn("iPhone 16e", models)
        self.assertIn("iPhone 17e", models)
        a37 = next(o for o in offers if o["model"] == "Galaxy A37")
        self.assertEqual(a37["parentCarrier"], "AT&T")
        self.assertEqual(a37["upfrontPrice"], 0.0)
        self.assertEqual(a37["statedEndDate"], "1/7/27")

    def test_tracfone_bundle_headlines(self):
        offers = ch.parse_tracfone(TRACFONE)
        by_model = {o["model"]: o for o in offers}
        self.assertEqual(by_model["Galaxy A17 5G"]["upfrontPrice"], 0.0)
        self.assertEqual(by_model["Galaxy A17 5G"]["parentCarrier"], "Verizon")
        self.assertEqual(by_model["iPhone 16e"]["upfrontPrice"], 249.0)

    def test_cable_bill_credit_broadband(self):
        offers = ch.parse_cable("Charter", CABLE, ch.CHARTER_URL)
        by_model = {o["model"]: o for o in offers}
        self.assertEqual(by_model["Galaxy S26 Ultra"]["credit"], 1000.0)
        self.assertEqual(by_model["Galaxy S26 Ultra"]["termMonths"], 36)
        self.assertTrue(by_model["Galaxy S26 Ultra"]["requiresBroadband"])
        self.assertIn("iPhone 18 Pro Max", by_model)
        self.assertEqual(by_model["iPhone 18 Pro Max"]["category"], "T/I")
        self.assertIn("Galaxy A37", by_model)

    def test_bby_unlocked_price_and_comp(self):
        offers = ch.parse_bby(BBY, "galaxy s26 ultra unlocked")
        by_model = {o["model"]: o for o in offers}
        ultra = by_model["Galaxy S26 Ultra 256GB"]
        self.assertEqual(ultra["upfrontPrice"], 1049.99)
        self.assertEqual(ultra["retailPrice"], 1399.99)
        self.assertEqual(ultra["credit"], 350.0)
        self.assertEqual(ultra["channelGroup"], "NR")
        self.assertIn("iPhone 18 Pro Max 256GB", by_model)

    def test_preserve_previous_on_empty_fresh(self):
        previous = {
            "observedDate": "2026-12-29",
            "channels": {"Cricket": {"stale": False, "probeOnly": False,
                                     "observedDate": "2026-12-29",
                                     "offers": [{"model": "Galaxy A37",
                                                 "brand": "Samsung",
                                                 "upfrontPrice": 0.0}]}},
            "priceHistory": [],
        }
        fresh = {"observedDate": "2026-12-30",
                 "channels": {"Cricket": ch._section("Cricket", [],
                                                     "2026-12-30", "")},
                 "probes": []}
        dataset = ch._preserve(previous, fresh)
        kept = dataset["channels"]["Cricket"]
        self.assertTrue(kept["stale"])
        self.assertEqual(kept["observedDate"], "2026-12-29")
        self.assertEqual(len(kept["offers"]), 1)

    def test_price_history_appends(self):
        fresh = {"observedDate": "2026-12-30",
                 "channels": {"BBY": ch._section(
                     "BBY", ch.parse_bby(BBY, "q"), "2026-12-30", "")},
                 "probes": []}
        dataset = ch._preserve({"channels": {}, "priceHistory": []}, fresh)
        self.assertEqual(len(dataset["priceHistory"]), 2)
        again = ch._preserve(dataset, fresh)
        self.assertEqual(len(again["priceHistory"]), 2)  # no duplicates

    def test_collect_probes_all_channels(self):
        pages = {ch.BOOST_URL: BOOST, ch.CRICKET_URL: CRICKET,
                 ch.TRACFONE_URL: TRACFONE, ch.CHARTER_URL: CABLE}

        def fetcher(url):
            if "bestbuy" in url:
                return 200, BBY
            if url in pages:
                return 200, pages[url]
            return 403, ""

        dataset = ch.collect_channels("2026-12-30", fetcher=fetcher,
                                      sleep=lambda s: None)
        self.assertEqual(set(dataset["channels"]),
                         {"Charter", "Dish", "Cricket", "Comcast",
                          "Tracfone", "BBY", "Amazon"})
        self.assertTrue(dataset["channels"]["Comcast"]["probeOnly"])
        self.assertTrue(dataset["channels"]["Amazon"]["probeOnly"])
        for account in ("Charter", "Dish", "Cricket", "Tracfone", "BBY"):
            offers = dataset["channels"][account]["offers"]
            brands = {o["brand"] for o in offers}
            self.assertIn("Samsung", brands, account)
            self.assertIn("Apple", brands, account)


if __name__ == "__main__":
    unittest.main()
