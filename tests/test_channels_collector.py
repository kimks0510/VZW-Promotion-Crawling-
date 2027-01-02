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

    def test_prepaid_offers_carry_plan_and_due_at_sale(self):
        free, = ch.parse_tracfone("<p>Get a free Samsung Galaxy A17 5G with a 3-month $50 Plan.</p>")
        self.assertEqual((free["planMonthly"], free["prepayTotal"]), (16.67, 50))
        page = ("<p>iPhone 17e for $99.99. Know what</p><p>Close iPhone 16e on us or iPhone 17e "
                "$99.99 Pay first three months of $60/mo. plan service ($180 total)</p>")
        o = next(x for x in ch.parse_cricket(page) if x["model"] == "iPhone 17e")
        self.assertEqual((o["planName"], o["planMonthly"], o["prepayTotal"]),
                         ("Supreme Unlimited", 55, 180))

    def test_amazon_cards_new_unlocked_only(self):
        card = ('<div data-asin="B0ABCDEFGH" data-component-type="s-search-result"><h2>Samsung</h2>'
                '<h2>{}</h2><span class="a-offscreen">${}</span></div>')
        page = "<html>" + "".join(card.format(*x) for x in (
            ("Galaxy S26 Ultra, 256GB, Unlocked Android Smartphone", "1,099.99"),
            ("Galaxy S26 Ultra 512GB Unlocked", "1,299.99"),
            ("Galaxy S26 Ultra 256GB Unlocked (Renewed)", "799.99"),
            ("Case for Galaxy S26 Unlocked 256GB", "129.99")))
        self.assertEqual([(o["model"], o["upfrontPrice"]) for o in ch.parse_amazon(page)],
                         [("Galaxy S26 Ultra", 1099.99)])

    def test_comcast_learn_page(self):
        page = """<p>Samsung deals</p><h1>Get Samsung Galaxy Z Flip8 on us</h1>
        <p>With device protection included — only from Xfinity. Qualifying trade-in
        (any condition), new Mobile Plus line, and device payment plan required.</p>
        <p>Offer ends 1/7. Xfinity Internet required.</p>
        <h2>Get up to $1,300 off the latest Samsung Galaxy phones</h2>
        <p>New Mobile Plus line, qualifying trade-in, and device payment plan required.</p>
        <h2>Get Samsung Galaxy A37 5G on us, no trade-in needed</h2>
        <p>New Mobile Plus line and device payment plan required.</p>
        <h2>Save $300 on Samsung Galaxy smartwatches</h2>
        <p>Xfinity Diamond member exclusive. New watch line required.</p>
        <h2>Get iPhone 18 Pro Max for less than $3/mo</h2>
        <p>New Mobile Plus, qualifying trade-in, and device payment plan required.</p>
        <h2>Save up to $1,200 on iPhone Duo</h2>
        <p>New Mobile Plus line, qualifying trade-in (any condition), and device payment plan.</p>"""
        got = [(o["model"], o["category"], o["credit"], o["monthly"])
               for o in ch.parse_comcast(page, "u", "2026-12-31")]
        self.assertEqual(got, [
            ("Galaxy Z Flip8", "T/I", None, 0.0),
            ("Galaxy 최신 기종", "T/I", 1300, None),
            ("Galaxy A37 5G", "EIP", None, 0.0),
            ("iPhone 18 Pro Max", "T/I", None, 3.0),
            ("iPhone Duo", "T/I", 1200, None)])
        self.assertEqual(ch._end_date("Offers end 1/7", "2026-12-31"), "2027-01-07")

    def test_charter_third_party_tiers(self):
        block = ("Spectrum Mobile {} $1,500 $41/mo Runs on Verizon · 30GB · 30GB priority · "
                 "5GB hotspot · 480p video 36-mo credits · Checked Dec 14 $600 off with your "
                 "phone trade-in $1,500 $41/mo for 36 months ")
        page = "List price $1,000. " + "".join(
            block.format(p) for p in ("Unlimited", "Unlimited Plus", "Unlimited Plus Premium"))
        offer, = ch.parse_charter_alt(page, "Galaxy S26", "u", "2027-01-02")
        self.assertEqual([(t["label"], t["planMonthly"], t["credit"], t["monthly"])
                          for t in offer["planTiers"]],
                         [("High", 50, 600, 11.11), ("Mid", 40, 600, 11.11), ("Low", 30, 600, 11.11)])
        self.assertEqual(offer["sourceCheckedDate"], "2026-12-14")
        self.assertEqual(ch.parse_charter_alt(page, "Galaxy S26", "u", "2027-03-02"), [])

    def test_comcast_iphone_from_comparison_site(self):
        page = ("List price $1,299 Details Xfinity Mobile Plus $2,063 $57/mo Runs on Verizon · Unlimited · "
                "Unlimited priority · 50GB hotspot · 4K video New line required · Xfinity Internet required · "
                "36-mo credits · Checked Dec 14 $1,200 off with your phone trade-in")
        offer, = ch.parse_charter_alt(page, "iPhone 18 Pro Max", "u", "2026-12-30", "Comcast")
        self.assertEqual((offer["credit"], offer["monthly"], offer["category"]), (1200, 2.75, "T/I"))
        self.assertEqual(ch.parse_charter_alt(page, "x", "u", "2026-12-30"), [])

    def test_amazon_round_keeps_other_days_models(self):
        def data(date, model):
            offers = [ch._offer("Amazon", model, upfrontPrice=500.0)] if model else []
            for o in offers:
                o["sourceCheckedDate"] = date
            return {"observedDate": date, "channels": {"Amazon": ch._section("Amazon", offers, date, "u")}}
        d = ch._preserve(None, data("2026-12-30", "Galaxy S26"))
        d = ch._preserve(d, data("2026-12-31", "Galaxy A57"))
        self.assertEqual([(o["model"], o["sourceCheckedDate"]) for o in d["channels"]["Amazon"]["offers"]],
                         [("Galaxy A57", "2026-12-31"), ("Galaxy S26", "2026-12-30")])
        self.assertEqual(len(d["priceHistory"]), 2)
        d = ch._preserve(d, data("2027-01-01", None))  # refused that day
        self.assertEqual(len(d["channels"]["Amazon"]["offers"]), 2)
        d = ch._preserve(d, data("2027-01-10", "iPhone 17"))
        self.assertEqual([o["model"] for o in d["channels"]["Amazon"]["offers"]], ["iPhone 17", "Galaxy A57"])

    def test_bby_phone_missing_from_the_cards_stays_three_days(self):
        def data(date, model):
            return {"observedDate": date, "channels": {"BBY": ch._section(
                "BBY", [ch._offer("BBY", model, upfrontPrice=500.0)], date, "u")}}
        d = ch._preserve(None, data("2026-12-30", "iPhone 17"))
        d = ch._preserve(d, data("2027-01-02", "iPhone 17e"))
        self.assertEqual([(o["model"], o.get("sourceCheckedDate")) for o in d["channels"]["BBY"]["offers"]],
                         [("iPhone 17e", None), ("iPhone 17", "2026-12-30")])
        d = ch._preserve(d, data("2027-01-03", "iPhone 17e"))
        self.assertEqual([o["model"] for o in d["channels"]["BBY"]["offers"]], ["iPhone 17e"])

    def test_first_seen_carries_while_terms_match(self):
        def data(date, credit):
            return {"observedDate": date, "channels": {"Comcast": ch._section(
                "Comcast", [ch._offer("Comcast", "iPhone Duo", credit=credit)], date, "u")}}
        day1 = ch._preserve(None, data("2026-12-30", 1200))
        day2 = ch._preserve(day1, data("2026-12-31", 1200))
        day3 = ch._preserve(day2, data("2027-01-01", 900))
        seen = [d["channels"]["Comcast"]["offers"][0]["firstSeenDate"] for d in (day1, day2, day3)]
        self.assertEqual(seen, ["2026-12-30", "2026-12-30", "2027-01-01"])

    def test_bby_unlocked_price_and_comp(self):
        offers = ch.parse_bby(BBY, "galaxy s26 ultra unlocked")
        by_model = {o["model"]: o for o in offers}
        ultra = by_model["Galaxy S26 Ultra 256GB"]
        self.assertEqual(ultra["upfrontPrice"], 1049.99)
        self.assertEqual(ultra["retailPrice"], 1399.99)
        self.assertEqual(ultra["credit"], 350.0)
        self.assertEqual(ultra["channelGroup"], "NR")
        self.assertIn("iPhone 18 Pro Max 256GB", by_model)

    def test_bby_unloaded_card_does_not_take_the_next_price(self):
        page = ("<p>Samsung - Galaxy Z Fold8 Ultra 256GB (Unlocked) - Violet Shadow "
                + "Loading... " * 13 + "$1,599.99</p>")
        self.assertEqual(ch.parse_bby(page, "q"), [])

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


class CharterSearchTest(unittest.TestCase):
    def test_amounts_agree_and_expire(self):
        import collect_channels as cc
        offers = cc.charter_search_offers({"Galaxy Z Fold8"}, "2027-01-03")
        self.assertEqual([o["model"] for o in offers], ["Galaxy Z Fold8 Ultra", "Galaxy Z Flip8"])
        for retail, credit, monthly, _slug in cc.CHARTER_SEARCH.values():
            self.assertAlmostEqual((retail - credit) / 36, monthly, delta=0.02)
        self.assertEqual(cc.charter_search_offers(set(), "2027-03-01"), [])

    def test_high_plan_total_follows_the_trade_in_amount(self):
        def offer(credit):
            return {"model": "Galaxy S26 Ultra", "category": "T/I", "credit": credit,
                    "monthly": 9, "retailPrice": 1400.0, "termMonths": 36,
                    "sourceCheckedDate": "2026-12-31", "planTiers": [
                        {"label": n, "credit": credit, "monthly": 9} for n in ("High", "Mid")]}
        for credit, day, high in ((740.0, "2027-01-03", (1400.0, 0.0)),
                                  (700.0, "2027-01-03", (700.0, 9)),
                                  (740.0, "2027-03-01", (740.0, 9))):
            o, = ch.charter_totals([offer(credit)], day)
            self.assertEqual((o["credit"], o["monthly"]), high)
            self.assertEqual([t["credit"] for t in o["planTiers"]], [high[0], credit])


if __name__ == "__main__":
    unittest.main()
