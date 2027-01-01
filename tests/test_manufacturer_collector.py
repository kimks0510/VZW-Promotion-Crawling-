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
SAMSUNG_BUY = """
<script type="application/ld+json">
{"@type":"Product","name":"Galaxy S26 Ultra","offers":
{"@type":"Offer","price":1299.99}}
</script>
<p>Get up to $720 instant trade-in credit when you trade in an eligible
device.</p>
<p>Or get $350 off with no trade-in required.</p>
<p>Samsung Financing: 0% APR for 36 months on approved credit.</p>
<p>Activate on Verizon and get up to $1000 in bill credits from the
carrier.</p>
"""
SAMSUNG_TRADE = """
<p>Galaxy S25 Ultra — get up to $560 on a prepaid card.</p>
<p>iPhone 16 Pro Max: up to $500.</p>
<p>Pixel 9 Pro up to $265.</p>
"""


class OtherStoresTest(unittest.TestCase):
    def test_google_storage_prices_keep_each_phone_apart(self):
        button = ('<section data-variant-selection="_pixel_11_%s_gray_%s_unlocked">'
                  '<button data-test="storage_selection_panel">x<div>%s</div></button>')
        page = (button % ("pro", "256gb", "<s>$1,099</s> $899")
                + button % ("pro_xl", "512gb", "From $1,419"))
        self.assertEqual(cm.google_sku_prices(page), [
            {"model": "Pixel 11 Pro", "storage": "256GB", "msrp": 1099.0, "price": 899.0},
            {"model": "Pixel 11 Pro XL", "storage": "512GB", "msrp": 1419.0,
             "price": 1419.0}])
        self.assertEqual(cm.google_trade_example(
            "$540 estimated trade in value for Google Pixel 11 Pro based on "
            "trade in value of Pixel 10 Pro device.")[0]["oldDevice"], "Pixel 10 Pro")

    def test_motorola_reads_sale_price_and_skips_sold_out(self):
        page = ('<meta name="productstatus" content="%s">'
                '<meta name="productprice" content="1899.99">'
                '<meta name="productpromotionprice" content="1699.99">'
                '<meta name="hard_drive" content="512 GB ">'
                '<script type="application/ld+json">{"@type":"Product","name":'
                '"motorola razr - 2026","offers":{"price":1699.99}}</script>')
        self.assertEqual(cm.motorola_price(page % "Available"), {
            "model": "razr 2026", "msrp": 1899.99, "storage": "512GB",
            "price": 1699.99})
        self.assertIsNone(cm.motorola_price(page % "Temporarily Unavailable"))

    def test_motorola_edition_and_size_come_from_the_page(self):
        page = ('<meta name="title" content="%s"><meta name="hard_drive" content="">'
                '<meta name="productstatus" content="Available">'
                '<meta name="productprice" content="899.99">'
                '<script type="application/ld+json">{"@type":"Product","name":'
                '"motorola razr 2026","offers":{"price":0}}</script>'
                '{"classificationCode":"MOTO_INTERNAL_STORAGE","name":"1TB"},'
                '{\\"classificationCode\\": \\"MOTO_INTERNAL_STORAGE\\",   \\"name\\": \\"256GB\\"}')
        row = cm.motorola_price(page % "Brilliant Collection Swarovski Razr")
        self.assertEqual((row["model"], row["storage"]), ("razr 2026 Swarovski", "256GB"))
        self.assertEqual(cm.motorola_price(page % "Flip Phone")["model"], "razr 2026")


class SamsungPartnerTest(unittest.TestCase):
    def test_values_per_old_phone(self):
        body = ('{"popularDevices":[{"deviceModelName":"Galaxy S25 Ultra",'
                '"initialTradeInOffer":111},{"deviceModelName":"Galaxy S1",'
                '"initialTradeInOffer":0}]}')
        self.assertEqual(cm.parse_partner_values(body), [
            {"device": "Galaxy S25 Ultra", "condition": "good", "value": 111.0}])

    def test_error_page_gives_nothing(self):
        self.assertEqual(cm.parse_partner_values("<html>blocked</html>"), [])


class TrackingTest(unittest.TestCase):
    def test_samsung_list_and_sale_price_per_storage(self):
        sku = ('"productTitle":"Galaxy X %s (%s)","a":1,"msrpPrice":%s,'
               '"currentPrice":%s,')
        page = (sku % ("256GB", "Unlocked", 999.99, 799.99) * 2
                + sku % ("256GB", "Unlocked", 999.99, 599.99)
                + sku % ("256GB", "Verizon", 999.99, 699.99)
                + sku % ("512GB", "Unlocked", 1199.99, 1199.99))
        self.assertEqual(
            [(r["storage"], r["msrp"], r["price"], r["lowest"])
             for r in cm.samsung_sku_prices(page, "Galaxy X")],
            [("256GB", 999.99, 799.99, 599.99),
             ("512GB", 1199.99, 1199.99, 1199.99)])

    def test_history_starts_a_new_line_when_a_value_moves(self):
        history = []
        for day, value in (("01", 500), ("02", 500), ("03", 450)):
            cm.track(history, [{"device": "P", "value": value}], ("device",), day)
        self.assertEqual(history, [
            {"device": "P", "value": 500, "first": "01", "last": "02"},
            {"device": "P", "value": 450, "first": "03", "last": "03"}])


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
        pages = {cm.APPLE_LIST_URL: "", cm.APPLE_ROUTES["buy"]: BUY, cm.APPLE_ROUTES["tradeIn"]: TRADE,
                 cm.APPLE_ROUTES["carrierOffers"]: CARRIER}
        calls = []

        def fake_fetch(url):
            calls.append(url)
            return 200, pages[url]

        record = cm.collect_apple("2026-12-30", fetcher=fake_fetch,
                                  sleep=lambda _: None)
        self.assertEqual(len(calls), 5)
        self.assertEqual(record["channel"], "manufacturer")
        self.assertFalse(record["stale"])
        self.assertEqual(record["tradeIn"]["maxCredit"], 1050)

    def test_collect_apple_blocked_returns_none(self):
        record = cm.collect_apple("2026-12-30",
                                  fetcher=lambda url: (403, ""),
                                  sleep=lambda _: None)
        self.assertIsNone(record)

    def test_parse_samsung_buy(self):
        parsed = cm.parse_samsung_buy(SAMSUNG_BUY, "Galaxy S26 Ultra")
        self.assertEqual(parsed["products"][0]["listPriceFrom"], 1299.99)
        self.assertEqual(parsed["tradeInCreditUpTo"], 720)
        self.assertEqual(parsed["noTradeInDiscountUpTo"], 350)
        self.assertEqual(parsed["financing"]["termMonths"], 36)
        self.assertEqual(len(parsed["carrierLinkedExcerpts"]), 1)

    def test_parse_samsung_trade_in_proximity(self):
        rows = cm.parse_samsung_trade_in(SAMSUNG_TRADE)
        self.assertEqual([(r["device"], r["maxCredit"]) for r in rows],
                         [("Galaxy S25 Ultra", 560),
                          ("iPhone 16 Pro Max", 500),
                          ("Pixel 9 Pro", 265)])

    def test_collect_samsung_uses_injected_fetcher(self):
        calls = []

        def fake_fetch(url):
            calls.append(url)
            return 200, SAMSUNG_TRADE if url == cm.SAMSUNG_TRADE_IN_URL \
                else SAMSUNG_BUY

        record = cm.collect_samsung("2026-12-30", fetcher=fake_fetch,
                                    sleep=lambda _: None)
        self.assertEqual(len(calls), len(cm.SAMSUNG_BUY_ROUTES) + 3)  # + list, trade-in, partner
        self.assertEqual(record["brand"], "Samsung")
        self.assertFalse(record["stale"])
        self.assertEqual(record["tradeIn"]["maxCredit"], 720)
        self.assertEqual(
            len([r for r in record["tradeIn"]["perModelTable"]
                 if r["category"] == "instant trade-in credit"]),
            len(cm.SAMSUNG_BUY_ROUTES))

    def test_store_lists_add_every_phone(self):
        routes = cm.samsung_routes('<a href="/us/smartphones/galaxy-a17-5g/buy/">'
                                   '<a href="/us/smartphones/galaxy-z-fold8-ultra/buy/">'
                                   '<a href="/us/smartphones/galaxy-s26-plus/buy/">')
        self.assertIn("Galaxy A17 5G", routes)
        self.assertIn("Galaxy Z Fold8 Ultra", routes)
        self.assertEqual(len(routes), len(cm.SAMSUNG_BUY_ROUTES) + 2)
        self.assertEqual(cm.apple_routes('"/shop/buy-iphone/iphone-duo" "/shop/buy-iphone/iphone-18-pro"'),
                         ["https://www.apple.com/shop/buy-iphone/iphone-duo"])

    def test_collect_samsung_blocked_returns_none(self):
        record = cm.collect_samsung("2026-12-30",
                                    fetcher=lambda url: (403, ""),
                                    sleep=lambda _: None)
        self.assertIsNone(record)

    def test_collect_samsung_unparseable_returns_none(self):
        # 200 but layout changed beyond recognition: preserve, don't
        # overwrite with empties.
        record = cm.collect_samsung(
            "2026-12-30",
            fetcher=lambda url: (200, "<html><body>hello</body></html>"),
            sleep=lambda _: None)
        self.assertIsNone(record)


class UpdateDatasetTest(unittest.TestCase):
    def _apple(self, date="2026-12-29"):
        return {"channel": "manufacturer", "brand": "Apple",
                "observedDate": date, "stale": False, "products": [],
                "tradeIn": {"perModelTable": [{"device": "Phone X",
                                               "maxCredit": 700}],
                            "maxCredit": 700}}

    def _samsung(self, date="2026-12-29"):
        return {"channel": "manufacturer", "brand": "Samsung",
                "observedDate": date, "stale": False, "models": [],
                "tradeIn": {"perModelTable": [{"device": "toward Galaxy S26 Ultra",
                                               "maxCredit": 720}],
                            "maxCredit": 720}}

    def test_failure_preserves_previous_with_own_date(self):
        previous = {"meta": {},
                    "manufacturers": {"Apple": self._apple(),
                                      "Samsung": self._samsung()},
                    "tradeInHistory": [{"date": "2026-12-29", "brand": "Apple",
                                        "perModelTable": []}]}
        dataset = cm.update_dataset(previous, None, None, "2026-12-30")
        for brand in ("Apple", "Samsung"):
            section = dataset["manufacturers"][brand]
            self.assertTrue(section["stale"])
            self.assertEqual(section["observedDate"], "2026-12-29")
        self.assertEqual(len(dataset["tradeInHistory"]), 1)

    def test_probe_only_previous_becomes_stale_placeholder(self):
        previous = {"meta": {},
                    "manufacturers": {"Samsung": {"brand": "Samsung",
                                                  "probeOnly": True,
                                                  "routes": []}},
                    "tradeInHistory": []}
        dataset = cm.update_dataset(previous, None, None, "2026-12-30")
        samsung = dataset["manufacturers"]["Samsung"]
        self.assertTrue(samsung["stale"])
        self.assertIsNone(samsung["observedDate"])

    def test_success_appends_history_once_per_date_and_brand(self):
        dataset = cm.update_dataset(None, self._apple("2026-12-30"),
                                    self._samsung("2026-12-30"), "2026-12-30")
        dataset = cm.update_dataset(dataset, self._apple("2026-12-30"),
                                    self._samsung("2026-12-30"), "2026-12-30")
        # Apple and Samsung rows for the same date coexist, no dupes.
        self.assertEqual(
            [(h["date"], h["brand"]) for h in dataset["tradeInHistory"]],
            [("2026-12-30", "Apple"), ("2026-12-30", "Samsung")])
        self.assertFalse(dataset["manufacturers"]["Apple"]["stale"])
        self.assertFalse(dataset["manufacturers"]["Samsung"]["stale"])


class SamsungParserFixTest(unittest.TestCase):
    """2026-12-30 first runner collection regressions (synthetic)."""

    def _buy(self, product_name, price, extra=""):
        return ('<script type="application/ld+json">'
                '{"@type":"Product","name":"%s",'
                '"offers":{"lowPrice":%s}}</script>%s'
                % (product_name, price, extra))

    def test_mismatched_jsonld_product_dropped_not_stored(self):
        html = self._buy("Galaxy S26 256GB", 849.99)
        rec = cm.parse_samsung_buy(html, "Galaxy S26+")
        self.assertEqual(rec["products"], [])
        self.assertEqual(rec["diagnostics"]["jsonLdProductNames"],
                         ["Galaxy S26 256GB"])

    def test_matched_product_kept(self):
        html = self._buy("Galaxy S26 Ultra 256GB", 1399.99)
        rec = cm.parse_samsung_buy(html, "Galaxy S26 Ultra")
        self.assertEqual(len(rec["products"]), 1)

    def test_embedded_json_price_and_credit_variants(self):
        html = ('<script id="__NEXT_DATA__" type="application/json">'
                '{"model":"Galaxy S26 FE","price":699.99}</script>'
                '<p>Get $600.00 instant trade-in credit. '
                'Samsung Financing 0% APR for 36 months.</p>')
        rec = cm.parse_samsung_buy(html, "Galaxy S26 FE")
        self.assertEqual(rec["products"][0]["listPriceFrom"], 699.99)
        self.assertEqual(rec["tradeInCreditUpTo"], 600)
        self.assertEqual(rec["financing"]["termMonths"], 36)
        self.assertTrue(rec["diagnostics"]["tradeInExcerpts"])

    def test_productgroup_variants_and_script_embedded_trade_in(self):
        # AEM buy-page shape (verified samsung.com/ca 2026-12-30,
        # synthetic values): ProductGroup JSON-LD + trade-in amount
        # only inside a text/javascript embedded JSON block, which
        # visible-text regexes cannot see.
        html = (
            '<script type="application/ld+json">'
            '{"@type":"ProductGroup","name":"Galaxy S26 Ultra",'
            '"hasVariant":[{"@type":"Product",'
            '"name":"Galaxy S26 Ultra 256 GB Pink",'
            '"offers":{"price":"1111.99"}},'
            '{"@type":"Product","name":"Galaxy S26 Ultra 512 GB Pink",'
            '"offers":{"price":"1333.99"}}]}</script>'
            '<script type="text/javascript">var data={"services":'
            '[{"serviceType":"TRADE-IN","optionItems":[{"title":'
            '"\\u003cb\\u003eSave up to $888.00 on Galaxy S26 Ultra '
            'with eligible device trade-in\\u003c/b\\u003e"}]}]};'
            '</script>'
            '<p>Pay over time with 0% APR for up to 36 months</p>')
        rec = cm.parse_samsung_buy(html, "Galaxy S26 Ultra")
        self.assertEqual([p["listPriceFrom"] for p in rec["products"]],
                         [1111.99, 1333.99])
        self.assertEqual(rec["tradeInCreditUpTo"], 888)
        self.assertEqual(rec["diagnostics"]["scriptTradeInCredits"], [888])
        self.assertEqual(rec["financing"]["termMonths"], 36)


if __name__ == "__main__":
    unittest.main()
