import sys
import json
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect_canada as cc  # noqa: E402

BELL = """
<h3 class="small-title">Samsung Galaxy S26 Ultra</h3>
<p>$ 0 down</p><p>$ 25 24 monthly payments</p>
<p>Requires an eligible 2-year rate plan starting at $90.00/mo.
At the end of the 2-year term, pay $960.00 (0% APR) or return your phone.</p>
<p>full price: $ 2,480 NOW SAVE $ 1,880 .20 Over 24 months on SmartPay</p>
<h3 class="small-title">iPhone 18 Pro Max</h3>
<p>$ 0 down</p><p>$ 37 .46 24 monthly payments</p>
<p>Requires an eligible 2-year rate plan starting at $90.00/mo.
At the end of the 2-year term, pay $1,054.92 (0% APR) or return your phone.</p>
"""

APPLE_CA = """
<table><tr><td>iPhone 17 Pro Max</td><td>Up to $1500</td></tr>
<tr><td>Galaxy S22 Ultra</td><td>Up to $125</td></tr></table>
"""


class CanadaCollectorTest(unittest.TestCase):
    def test_samsung_values_and_history(self):
        page = """const tradeValues = { smartphone: {
            "Galaxy Z Fold 6 5G 256GB": 770, "Galaxy Z Fold 6 5G 1024GB": 915,
            "GALAXY S21 PLUS 5G 256GB": 145, "Galaxy S24 Fan Edition 5G 128GB": 415,
            "Note 10 Plus 512GB": 85, }, tablet: { "Galaxy Tab S9 128GB": 210 } };"""
        values = cc.parse_samsung_ca_values(page)
        self.assertEqual({v["device"]: v["value"] for v in values}, {
            "Galaxy Z Fold6": 915, "Galaxy S21+": 145, "Galaxy S24 FE": 415, "Galaxy Note10+": 85})
        self.assertEqual(cc.parse_samsung_ca_values("<html></html>"), [])
        old = {"tradeInValueHistory": [{"brand": "Apple", "device": "iPhone 17", "condition": "good",
                                        "value": 855, "first": "2026-12-30", "last": "2027-01-01"}]}
        got = cc.track_trade_values(old, {"manufacturers": {
            "AppleCA": {"stale": True, "tradeIn": {"perModelTable": []}},
            "SamsungCA": {"stale": False, "tradeInValues": values}}}, "2027-01-02")["tradeInValueHistory"]
        self.assertEqual(got[0]["last"], "2027-01-01")  # not read today: its date stays
        self.assertEqual(len(got), 5)

    def test_apple_guide_list(self):
        rows = "".join(f"<tr><td>iPhone {n}</td><td>Up to ${n}0</td></tr>" for n in range(11, 31))
        page = ("<p>listed when we checked it on October 20, 2026. iPhone Apple's top</p><table>" + rows
                + "<tr><td>iPhone SE (3rd generation)</td><td>Up to $1,115</td></tr></table>Apple changes these values")
        got = cc.parse_apple_ca_guide(page)
        self.assertEqual((got["date"], len(got["values"]), got["values"]["iPhone SE (3rd generation)"]),
                         ("2026-10-20", 21, 1115))
        self.assertIsNone(cc.parse_apple_ca_guide("<p>when we checked it on October 20, 2026</p>"))
        data = cc.track_apple_guide({"appleListHistory": [got]}, {}, lambda url: (200, page))
        self.assertEqual(len(data["appleListHistory"]), 1)  # same date: nothing new
        data = cc.track_apple_guide({"appleListHistory": [got]}, {}, lambda url: (500, ""))
        self.assertEqual(data["appleListHistory"], [got])

    def test_bell_cards_flex_buyout_separate(self):
        cards = cc.parse_bell_cards(BELL)
        self.assertEqual(len(cards), 2)
        ultra = cards[0]
        self.assertEqual(ultra["currency"], "CAD")
        self.assertEqual(ultra["returnProgram"]["monthly"], 25.0)
        self.assertEqual(ultra["returnProgram"]["termMonths"], 24)
        self.assertEqual(ultra["returnProgram"]["buyout"], 960.0)
        self.assertEqual(cards[1]["returnProgram"]["monthly"], 37.46)
        # Retail (full price) and stated saving come from the same card.
        self.assertEqual(ultra["retail"], 2480.0)
        self.assertEqual(ultra["saveOverTerm"], 1880.20)
        self.assertTrue(ultra["sourceUrl"].startswith("https://www.bell.ca/"))
        self.assertIn("full price", ultra["evidenceText"])

    def test_apple_ca_trade_in_table(self):
        rows = cc.parse_apple_ca_trade_in(APPLE_CA)
        self.assertEqual(rows[0]["maxCredit"], 1500)
        self.assertEqual(rows[0]["currency"], "CAD")

    def test_probe_records_status_and_markers(self):
        probe, _ = cc.probe_route(
            "Telus", "https://example.invalid",
            fetcher=lambda url: (200, '<script id="__NEXT_DATA__">{}</script>$34.00'))
        self.assertEqual(probe["status"], 200)
        self.assertTrue(probe["hasNextData"])

    def test_update_preserves_previous_bell_on_failure(self):
        previous = {"bell": {"stale": False, "cards": [{"model": "X"}]},
                    "probes": [], "manufacturers": {}}
        fresh = {"bell": {"stale": True, "cards": []}, "probes": [{"site": "Telus"}],
                 "manufacturers": {}}
        dataset = cc.update_dataset(previous, fresh, "2026-12-30")
        self.assertTrue(dataset["bell"]["stale"])
        self.assertEqual(len(dataset["bell"]["cards"]), 1)


class KeepMonthlyTest(unittest.TestCase):
    def test_keep_monthly_adds_residual_over_term(self):
        card = {"retail": 3264.24, "returnProgram": {
            "monthly": 65.0, "termMonths": 24, "buyout": 1140.0}}
        cc.add_keep_program([card])
        self.assertEqual(card["keepProgram"]["monthly"], 112.5)
        self.assertTrue(card["keepProgram"]["derived"])

    def test_no_residual_or_impossible_total_gives_no_figure(self):
        cards = [{"retail": 2480, "returnProgram": {"monthly": 24, "buyout": None}},
                 {"retail": 500, "returnProgram": {"monthly": 24, "buyout": 900}}]
        for card in cc.add_keep_program(cards):
            self.assertNotIn("keepProgram", card)

    def test_rogers_preowned_is_not_sold_as_new(self):
        body = json.dumps({"devices": [
            {"deviceName": "Samsung Galaxy S26", "deviceCondition": c,
             "pricing": {"regularAmount": 1435.68, "monthlyInstallmentAmount": 53.33}}
            for c in ("New", "Preowned")]})
        cards, _ = cc.parse_rogers_api(body)
        self.assertEqual([c["condition"] for c in cards], ["New", "Preowned"])

    def test_price_period_holds_until_the_price_changes(self):
        def day(date, rv):
            return {"rogers": {"stale": False, "observedDate": date, "cards": [
                {"model": "Galaxy S26", "memory": "256GB", "condition": "New",
                 "keepMonthly": None, "returnProgram": {"monthly": rv}}]}}
        one = cc.track_prices(None, day("2026-01-01", 5))
        two = cc.track_prices(one, day("2026-01-02", 5))["rogers"]["cards"][0]
        self.assertEqual((two["priceSince"], two["lastSeen"]), ("2026-01-01", "2026-01-02"))
        three = cc.track_prices({"rogers": {"observedDate": "2026-01-02", "cards": [two]}},
                                day("2026-01-03", 9))["rogers"]["cards"][0]
        self.assertEqual(three["priceSince"], "2026-01-03")
        self.assertEqual(three["pastPrices"][0]["to"], "2026-01-02")


if __name__ == "__main__":
    unittest.main()


TELUS_NEXT = """<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"devices":[
 {"name":"Samsung Galaxy S26 Ultra 256GB","retailPrice":2480,
  "bringItBackMonthly":24,"easyPaymentMonthly":64.33,
  "bibAmount":494,"termMonths":24,"planName":"5G+ Complete"},
 {"name":"iPhone 18 Pro Max 256GB","retailPrice":195360,
  "bringItBackMonthly":3700,"keepMonthly":8140,"termMonths":24}
]}}}</script>"""

ROGERS_SHELL = "<html><body><app-root>Loading</app-root></body></html>"
ROGERS_TEXT = ("<p>iPhone 18 Pro Max Save & Return credit $1,055 "
               "$37.46/mo retail $1,953.60 on Ultimate plan</p>")


class CanadaExpansionTest(unittest.TestCase):
    def test_telus_next_data_cards_separate_return_and_keep(self):
        cards, diag = cc.parse_telus_next_data(TELUS_NEXT)
        self.assertTrue(diag["hasNextData"])
        ultra = [c for c in cards if "Ultra" in c["model"]][0]
        self.assertEqual(ultra["retail"], 2480)
        self.assertEqual(ultra["returnProgram"]["name"], "Bring-It-Back")
        self.assertEqual(ultra["returnProgram"]["monthly"], 24)
        self.assertEqual(ultra["returnProgram"]["buyout"], 494)
        self.assertEqual(ultra["keepMonthly"], 64.33)
        self.assertEqual(ultra["planCondition"], "5G+ Complete")
        # Cents-denominated node normalized.
        iphone = [c for c in cards if "iPhone" in c["model"]][0]
        self.assertEqual(iphone["retail"], 1953.6)
        self.assertEqual(iphone["returnProgram"]["monthly"], 37.0)

    def test_telus_no_next_data_no_cards(self):
        cards, diag = cc.parse_telus_next_data("<html></html>")
        self.assertEqual(cards, [])
        self.assertFalse(diag["hasNextData"])

    def test_rogers_shell_probe_only_no_fabrication(self):
        cards, diag = cc.parse_rogers(ROGERS_SHELL)
        self.assertEqual(cards, [])
        self.assertFalse(diag["hasSaveAndReturn"])

    def test_rogers_save_and_return_text(self):
        cards, diag = cc.parse_rogers(ROGERS_TEXT)
        self.assertEqual(len(cards), 1)
        self.assertEqual(cards[0]["returnProgram"]["credit"], 1055)
        self.assertEqual(cards[0]["returnProgram"]["monthly"], 37.46)
        self.assertEqual(cards[0]["planCondition"], "Ultimate")

    def test_samsung_ca_uses_us_parser_shape(self):
        buy = ('<script type="application/ld+json">{"@type":"ProductGroup",'
               '"hasVariant":[{"@type":"Product",'
               '"name":"Galaxy S26 Ultra 256 GB",'
               '"offers":{"price":2049.99}}]}</script>'
               '<script>var x={"t":"Save up to $1,153.00 on Galaxy '
               'S26 Ultra with eligible device trade-in"};</script>'
               '<p>Samsung Financing 0% APR for 36 months</p>')
        record = cc.collect_samsung_ca(
            "2026-12-30",
            fetcher=lambda url: (200, buy),
            sleep=lambda s: None)
        self.assertFalse(record["stale"])
        self.assertEqual(record["currency"], "CAD")
        ultra = record["models"][0]
        self.assertEqual(ultra["products"][0]["listPriceFrom"], 2049.99)
        self.assertEqual(ultra["tradeInCreditUpTo"], 1153)

    def test_update_preserves_sections_independently(self):
        previous = {
            "bell": {"stale": False, "cards": [{"model": "B"}],
                     "observedDate": "2026-12-29"},
            "telus": {"stale": False, "cards": [{"model": "T"}],
                      "observedDate": "2026-12-29", "diagnostics": {}},
            "rogers": {"stale": True, "cards": [], "diagnostics": {}},
            "manufacturers": {
                "AppleCA": {"stale": False,
                            "tradeIn": {"perModelTable": [{"device": "x"}]}},
                "SamsungCA": {"stale": False, "models": [{}],
                              "observedDate": "2026-12-29",
                              "tradeIn": {"perModelTable": []}}},
        }
        fresh = {
            "bell": {"stale": False, "cards": [{"model": "B2"}]},
            "telus": {"stale": True, "cards": [], "diagnostics": {"k": 1}},
            "rogers": {"stale": True, "cards": [], "diagnostics": {"b": 2}},
            "manufacturers": {
                "AppleCA": {"stale": True, "tradeIn": {"perModelTable": []}},
                "SamsungCA": None},
            "probes": [],
        }
        dataset = cc.update_dataset(previous, fresh, "2026-12-30")
        self.assertEqual(dataset["bell"]["cards"][0]["model"], "B2")
        self.assertTrue(dataset["telus"]["stale"])
        self.assertEqual(dataset["telus"]["observedDate"], "2026-12-29")
        self.assertEqual(dataset["telus"]["diagnostics"], {"k": 1})
        self.assertTrue(dataset["manufacturers"]["SamsungCA"]["stale"])
        self.assertEqual(
            dataset["manufacturers"]["SamsungCA"]["observedDate"],
            "2026-12-29")


ROGERS_API = """{"devices":[
 {"deviceName":"Samsung Galaxy S26 Ultra","manufacturer":"Samsung",
  "memory":"256GB","pricing":{"regularAmount":2297.04,"rvAmount":960,
  "monthlyInstallmentAmount":25.0,"monthlyStrikePrice":55.71,
  "recurringCreditAmount":30.71,"totalRecurringCreditAmount":737.04,
  "financingAmount":1337.04,"tierCode":"RFIN3HIGH",
  "priceTier":"TIEREDHARDWAREUPFRONTEDGE","recurringChargePeriod":24}},
 {"deviceName":"No Price Phone","pricing":{}}
]}"""


class RogersApiTest(unittest.TestCase):
    def test_rogers_api_headline_cards(self):
        cards, diag = cc.parse_rogers_api(ROGERS_API)
        self.assertEqual(len(cards), 1)
        ultra = cards[0]
        self.assertEqual(ultra["retail"], 2297.04)
        self.assertEqual(ultra["returnProgram"]["name"], "Save & Return")
        self.assertEqual(ultra["returnProgram"]["monthly"], 25.0)
        self.assertEqual(ultra["returnProgram"]["credit"], 960)
        self.assertEqual(ultra["tierCode"], "RFIN3HIGH")
        self.assertTrue(diag["headlineOnly"])

    def test_rogers_api_bad_json(self):
        cards, diag = cc.parse_rogers_api("<html></html>")
        self.assertEqual(cards, [])
        self.assertTrue(diag["apiParseError"])


TELUS_PRODUCTS = """<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"initialState":{"products":{"all":[
 {"name":"Samsung Galaxy S26 Ultra","variants":[
   {"price":{"retailPrice":2480,"bringItBackMonthly":24,
             "bibAmount":1904,"easyPaymentMonthly":64.33,
             "promotionalDiscount":576,"termMonths":24}}]},
 {"name":"Apple iPhone 18 Pro Max","variants":[
   {"price":{"fullPrice":1953,"monthlyWithBib":37.45,
             "deferredAmount":1054.2,"promotionalDiscount":0}}]},
 {"name":"Mystery Phone","variants":[
   {"price":{"a":1800,"b":25,"c":1200}}]}
]}}}}}</script>"""


class TelusProductsSchemaTest(unittest.TestCase):
    def test_products_all_schema_cards(self):
        cards, diag = cc.parse_telus_next_data(TELUS_PRODUCTS)
        self.assertEqual(diag["schema"], "initialState.products.all")
        self.assertEqual(diag["productCount"], 3)
        ultra = [c for c in cards if "Ultra" in c["model"]][0]
        self.assertEqual(ultra["retail"], 2480)
        self.assertEqual(ultra["returnProgram"]["monthly"], 24)
        self.assertEqual(ultra["returnProgram"]["buyout"], 1904)
        self.assertEqual(ultra["returnProgram"]["termMonths"], 24)
        self.assertEqual(ultra["keepMonthly"], 64.33)
        self.assertEqual(ultra["flags"], [])
        iphone = [c for c in cards if "iPhone" in c["model"]][0]
        self.assertEqual(iphone["retail"], 1953)
        self.assertEqual(iphone["returnProgram"]["monthly"], 37.45)
        self.assertEqual(iphone["returnProgram"]["buyout"], 1054.2)
        # Unknown model names are not fabricated into cards.
        self.assertEqual(len(cards), 2)
        self.assertIn("priceLeavesSample", diag)

    def test_invariant_classifies_unlabeled_leaves(self):
        fields, _ = cc._telus_price_fields({"x": 2480, "y": 24, "z": 1904})
        self.assertEqual(fields["retail"], 2480)
        self.assertEqual(fields["returnMonthly"], 24)
        self.assertEqual(fields["buyout"], 1904)


# Exact runner-pinned leaves (2026-12-30 diagnostics): headline
# monthly is financing.installment.amountAfterDiscounts and
# promotionalDiscount.amount is upfront savings, not buyout and
# not the monthly. Synthetic values.
TELUS_EXACT = """<script id="__NEXT_DATA__" type="application/json">
{"props":{"pageProps":{"initialState":{"products":{"all":[
 {"name":"Samsung Galaxy S26 Ultra","variants":[
   {"price":{"msrp":2480,
             "financing":{"installment":{"amount":0,
               "amountAfterDiscounts":24,"duration":24},
               "upfrontAfterDiscounts":0},
             "promotionalDiscount":{"amount":1904}},
    "promotions":[{"bringItBackAmount":494}]}]},
 {"name":"Apple iPhone 17e","variants":[
   {"price":{"msrp":1027,
             "financing":{"installment":{"amount":42.79,
               "amountAfterDiscounts":42.79,"duration":24},
               "upfrontAfterDiscounts":0},
             "promotionalDiscount":{"amount":0}}}]},
 {"name":"Google Pixel 11","variants":[
   {"price":{"msrp":1465,
             "financing":{"installment":{"amount":0,
               "amountAfterDiscounts":0,"duration":24},
               "upfrontAfterDiscounts":0},
             "promotionalDiscount":{"amount":1465}}}]}
]}}}}}</script>"""


class TelusExactSchemaTest(unittest.TestCase):
    def test_amount_after_discounts_is_return_monthly(self):
        cards, diag = cc.parse_telus_next_data(TELUS_EXACT)
        ultra = [c for c in cards if "Ultra" in c["model"]][0]
        self.assertEqual(ultra["retail"], 2480)
        self.assertEqual(ultra["returnProgram"]["monthly"], 24)
        # Buyout from explicit promotions leaf, not from savings.
        self.assertEqual(ultra["returnProgram"]["buyout"], 494)
        self.assertEqual(ultra["upfrontSavings"], 1904)
        self.assertIsNone(ultra["promoDiscount"])
        self.assertIsNone(ultra["keepMonthly"])
        self.assertEqual(ultra["flags"], [])

    def test_zero_savings_is_keep_monthly(self):
        cards, _ = cc.parse_telus_next_data(TELUS_EXACT)
        iphone = [c for c in cards if "iPhone" in c["model"]][0]
        self.assertIsNone(iphone["returnProgram"]["monthly"])
        self.assertIsNone(iphone["returnProgram"]["buyout"])
        self.assertEqual(iphone["keepMonthly"], 42.79)
        self.assertEqual(iphone["keepProgram"]["monthly"], 42.79)
        self.assertEqual(iphone["upfrontSavings"], 0)

    def test_missing_savings_leaf_derived_from_retail(self):
        # Variants without promotionalDiscount: savings is exactly
        # retail - monthly x term; ~0 means keep monthly.
        fields, _ = cc._telus_price_fields({
            "msrp": 1027,
            "financing": {"installment": {
                "amountAfterDiscounts": 42.79, "duration": 24}}})
        self.assertEqual(fields["keepMonthly"], 42.79)
        self.assertAlmostEqual(fields["upfrontSavings"], 0.04)
        fields, _ = cc._telus_price_fields({
            "msrp": 2480,
            "financing": {"installment": {
                "amountAfterDiscounts": 24, "duration": 24}}})
        self.assertEqual(fields["returnMonthly"], 24)
        self.assertEqual(fields["upfrontSavings"], 1904)

    def test_zero_monthly_full_savings_buyout_unknown(self):
        cards, _ = cc.parse_telus_next_data(TELUS_EXACT)
        pixel = [c for c in cards if "Pixel" in c["model"]][0]
        self.assertEqual(pixel["returnProgram"]["monthly"], 0)
        # Savings must not be relabeled as buyout.
        self.assertIsNone(pixel["returnProgram"]["buyout"])
        self.assertEqual(pixel["upfrontSavings"], 1465)


class OwnershipClassificationTest(unittest.TestCase):
    def test_bell_no_buyout_sentence_is_ownership(self):
        html = BELL + """
<h3 class="small-title">Samsung Galaxy A17 5G</h3>
<p>$ 0 down</p><p>$ 11 .99 24 monthly payments</p>
<p>Requires an eligible 2-year rate plan starting at $90.00/mo.
*$18.55 monthly price before discount</p>
<p>full price: $ 445 NOW SAVE $ 157 .24 Over 24 months on SmartPay</p>
"""
        cards = cc.parse_bell_cards(html)
        a17 = [c for c in cards if "A17" in c["model"]][0]
        self.assertIsNone(a17["returnProgram"])
        self.assertEqual(a17["keepMonthly"], 11.99)

    def test_rogers_no_rv_amount_is_ownership(self):
        body = """{"devices":[
         {"deviceName":"Samsung Galaxy S26","manufacturer":"Samsung",
          "memory":"256GB","pricing":{"regularAmount":1435.68,
          "monthlyInstallmentAmount":53.33,"monthlyStrikePrice":59.82,
          "recurringCreditAmount":6.49,"totalRecurringCreditAmount":155.76,
          "financingAmount":1435.68,"tierCode":"RFIN3HIGH",
          "priceTier":"TIEREDHARDWARE","recurringChargePeriod":24}}]}"""
        cards, _ = cc.parse_rogers_api(body)
        self.assertIsNone(cards[0]["returnProgram"])
        self.assertEqual(cards[0]["keepMonthly"], 53.33)
