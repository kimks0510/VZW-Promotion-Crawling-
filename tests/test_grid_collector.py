import unittest

from vzw_promo_tracker.grid_collector import parse_api_offers, parse_card, parse_detail_url


class GridCollectorTests(unittest.TestCase):
    def test_parses_motorola_card(self):
        offer = parse_card(
            "Motorola razr 2026 Starts at $0/mo $22.22/mo Details for 36 months, 0% APR Retail price: $799.99 Save $800."
        )
        self.assertEqual(offer.brand, "Motorola")
        self.assertEqual(offer.advertised_monthly, 0)
        self.assertEqual(offer.regular_monthly, 22.22)
        self.assertEqual(offer.retail_price, 799.99)

    def test_parses_detail_identifiers(self):
        params = parse_detail_url(
            "https://www.verizon.com/us/promotion/details?promoId=p1&deviceId=d1&skuId=s1&flow=NSE&loanTerm=36"
        )
        self.assertEqual(params["promoId"], "p1")
        self.assertEqual(params["loanTerm"], "36")

    def test_parses_official_api_promotion(self):
        payload = {"productListById": {"dev1": {
            "displayName": "Samsung Galaxy S26 Ultra", "brandName": "Samsung", "isSmartPhone": True,
            "canonicalUrl": "smartphones/samsung-galaxy-s26-ultra/",
            "price": {"FRP": {"originalPrice": "1299.99"}, "DPP": {
                "originalPrice": "36.11", "contractTerm": 36,
                "promotion": {"price": {"allPromotions": [{
                    "promotionId": "promo1", "discountedPrice": 5, "originalPrice": 36.11,
                    "discAmount": 1119.99, "lineRequired": "New line req'd.",
                    "planReqmt": "Unlimited Ultimate plan required.",
                    "promoBadgeMessages": [{"badgeText": "Save $1,119.99.", "badgeToolTipUrl": "/us/promotion/details?promoId=promo1&deviceId=dev1&skuId=sku1&flow=NSE&loanTerm=36"}]
                }]}}
            }}
        }}}
        offer = parse_api_offers(payload)[0]
        self.assertEqual(offer.advertised_monthly, 5)
        self.assertEqual(offer.detail_params["skuId"], "sku1")
        self.assertIn("Unlimited Ultimate", offer.detail_text)

    def test_tablet_and_watch_savings_are_not_phone_offers(self):
        promos = [{"promotionId": str(n), "discountedPrice": 0, "discAmount": 650,
                   "promoBadgeMessages": [{"badgeText": text}]} for n, text in enumerate((
                       "Save up to $650 on a Tablet", "Save up to $330 on a Galaxy Tab A11+ 5G",
                       "Save up to $350 on a moto watch ultra", "Save up to $430 on a Smartwatch",
                       "Save $280.99. New line req'd."))]
        feed = {"productListById": {"d": {"displayName": "Galaxy A17 5G", "brandName": "Samsung",
                "price": {"DPP": {"promotion": {"price": {"allPromotions": promos}}}}}}}
        self.assertEqual([o.card_text for o in parse_api_offers(feed)], ["Save $280.99. New line req'd."])

    def test_empty_feed_keeps_the_last_offers(self):
        import tempfile
        from pathlib import Path
        from unittest import mock
        from vzw_promo_tracker import deep_promotions, grid_collector
        feed = {"productListById": {"d": {"displayName": "Google Pixel 11", "brandName": "Google",
                "price": {"DPP": {"promotion": {"price": {"allPromotions": [
                    {"promotionId": "p", "discountedPrice": 5, "discAmount": 100}]}}}}}}}
        with tempfile.TemporaryDirectory() as folder, \
                mock.patch.object(grid_collector, "capture_page", side_effect=RuntimeError("no page")):
            out = Path(folder) / "grid-offers.json"
            with mock.patch.object(deep_promotions, "fetch_json", return_value=(200, feed, None)):
                self.assertEqual(len(grid_collector.collect_grid(out, Path(folder))["offers"]), 1)
            saved = out.read_text(encoding="utf-8")
            with mock.patch.object(deep_promotions, "fetch_json", return_value=(403, None, "HTTP 403")):
                self.assertTrue(grid_collector.collect_grid(out, Path(folder))["runFailed"])
            self.assertEqual(out.read_text(encoding="utf-8"), saved)


if __name__ == "__main__":
    unittest.main()
