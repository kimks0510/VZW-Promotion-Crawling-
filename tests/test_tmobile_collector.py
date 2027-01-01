import unittest

from vzw_promo_tracker.tmobile_collector import (
    parse_offer_detail, parse_official_offer, qualifying_tiers)


class TmobileCollectorTests(unittest.TestCase):
    def test_apple_credits_name_the_phones_of_each_tier(self):
        from vzw_promo_tracker.deep_promotions import fill_tmobile_devices
        apple = {"observed": "2027-01-01", "listed": 59, "devices": [
            {"device": "iPhone 16", "credits": {"T-Mobile": 1199.0}},
            {"device": "Galaxy S22 Ultra 5G", "credits": {"T-Mobile": 500.0}},
            {"device": "Google Pixel 9", "credits": {"T-Mobile": 900.0}},
            {"device": "iPhone 14", "credits": {"T-Mobile": 900.0}}]}

        def record(*examples, day="2027-01-02"):
            return {"brand": "Apple", "legacy": {}, "observedDate": day, "tradeIn": {"generationTiers": [
                {"eligibleDevices": [e]} for e in examples]}}
        good, moved = record("iPhone 16", "iPhone 14", "iPhone 1"), record("iPhone 14", "iPhone 16", "iPhone 1")
        old = record("iPhone 16", "iPhone 14", "iPhone 1", day="2027-04-01")
        self.assertEqual(fill_tmobile_devices([good, moved, old, record("iPhone 16")], apple), 1)
        self.assertEqual([[(g["maker"], g["devices"]) for g in t["deviceLists"]]
                          for t in good["tradeIn"]["generationTiers"]],
                         [[("iPhone", ["16"])], [("Pixel", ["9"]), ("iPhone", ["14"])],
                          [("Galaxy", ["S22 Ultra 5G"])]])

    def test_official_offer_code_dates_and_examples(self):
        offer = parse_official_offer(
            "T-Mix Apple iPhone with Trade (ID261190) Promo Code: S118Start Date: November 13, 2026 "
            "service ($95+/mo. plan w/AutoPay) trade-in (e.g., Save $1,200: iPhone 16; Save $930: iPhone 14; "
            "$500: iPhone 1) required.")
        self.assertEqual((offer["id"], offer["code"], offer["startDate"], offer["endDate"], offer["planFloor"]),
                         ("261190", "S118", "2026-11-13", None, 95))
        self.assertEqual([(e["credit"], e["device"]) for e in offer["tradeExamples"]],
                         [(1200.0, "iPhone 16"), (930.0, "iPhone 14"), (500.0, "iPhone 1")])
        from vzw_promo_tracker.deep_promotions import official_tmobile_offers
        promo = {"brand": "Apple", "plan": "$95+/mo. plan w/AutoPay"}
        anchors = [{"credit": c} for c in (1200.0, 930.0, 500.0)]
        self.assertEqual([o["code"] for o in official_tmobile_offers(promo, anchors, [offer])], ["S118"])
        self.assertEqual(official_tmobile_offers(promo, anchors[:2], [offer]), [])
        sister = {**offer, "code": "R1", "planFloor": 100, "title": "Apple iPhone Promo with Trade",
                  "tradeExamples": [*offer["tradeExamples"][:2], {"credit": 500.0, "device": "iPhone 6"}]}
        later = {**sister, "code": "R2", "startDate": "2026-12-01"}
        found = official_tmobile_offers(promo, anchors, [offer, sister, later])
        self.assertEqual([o.get("sisterExamples") for o in found],
                         [[{"code": "R1", "examples": [{"credit": 500.0, "device": "iPhone 6"}]}]])

    def test_qualifying_tiers_named_explicitly(self):
        text = (
            "Other qualifying plans: The following plans also qualify: "
            "Most voice plans, e.g., Essentials, Experience More, Experience Beyond: At least 1 new line. "
            "Better Value: - New members: 3+ new lines with 2 eligible port-ins. "
            "Go5G Next and Go5G Plus plans (Existing members only): At least 1 new line."
        )
        self.assertEqual(qualifying_tiers(text), {"low", "mid", "high"})

    def test_qualifying_tiers_defaults_to_none_named(self):
        # Legacy $85 threshold: only the $95 tier is at/above it.
        text = "Qualifying credit, service ($85+/mo. plan w/AutoPay; plus taxes/fees) required."
        self.assertEqual(qualifying_tiers(text), {"high"})
        self.assertEqual(qualifying_tiers("no plan stated"), set())

    def test_parse_offer_detail_builds_tier_ladder_from_named_plans(self):
        headline = "Pixel 10 On Us."
        detail_text = (
            "Pixel 10 On Us. No trade-in needed. Qualifying Plans: Essentials, Experience More or "
            "Experience Beyond (New & Existing members): 1 new line. Better Value: 3+ new lines with "
            "2 eligible port-ins. Go5G Plus and Go5G Next (Existing members only): 1 new line. "
            "Contact us before cancelling entire account to continue remaining bill credits, or credits "
            "stop & balance on required finance agreement is due (e.g., $799.99 - Google Pixel 10 128GB). "
            "Qualifying credit, add a new line, & service ($60+/mo. plan w/AutoPay; plus taxes/fees) "
            "required. Up to $800 via bill credits; allow 2 bill cycles."
        )
        offer = parse_offer_detail(headline, detail_text, "Google", "https://www.t-mobile.com/offers/google-phone-deals")
        self.assertIsNotNone(offer)
        self.assertEqual(offer["model"], "Pixel 10")
        # All three named tiers share the one advertised price in this offer.
        self.assertEqual(offer["tierLadder"]["high"], offer["tierLadder"]["mid"])
        self.assertEqual(offer["tierLadder"]["high"], offer["tierLadder"]["low"])
        self.assertIsNotNone(offer["tierLadder"]["low"])

    def test_parse_offer_detail_plain_bill_credits_and_36_month_term(self):
        # Regression: plain "$1,200 via bill credits" (no "Up to") used to
        # parse as zero credit, and the 36-month card term was ignored in
        # favor of a fixed 24 months (2026-12-18 snapshot, iPhone 18 Pro).
        headline = (
            "This holiday, choose iPhone 18 Pro On Us. With 36 monthly bill credits. "
            "For well-qualified customers; plus taxes & $35 device connection charge. Get full terms"
        )
        detail_text = (
            "Contact us before cancelling entire account to continue remaining bill credits, or "
            "credits stop & balance on required finance agreement is due "
            "(e.g., $1,199.99 - iPhone 18 Pro 256GB). Qualifying credit, new line, service "
            "($95+/mo. plan w/AutoPay; plus taxes/fees), & port-in required. "
            "$1,200 via bill credits; line with promo must be active and in good standing "
            "to receive credits; allow 2 bill cycles."
        )
        offer = parse_offer_detail(headline, detail_text, "Apple", "https://www.t-mobile.com/offers/apple-iphone-deals")
        self.assertIsNotNone(offer)
        self.assertEqual(offer["credit"], 1199.99)  # capped at retail
        self.assertEqual(offer["term"], 36)
        self.assertEqual(offer["monthly"], 0.0)

    def test_parse_offer_detail_up_to_credit_uses_card_term_for_monthly(self):
        headline = "With 36 monthly bill credits. For well-qualified customers; plus taxes. Get full terms"
        detail_text = (
            "Contact us before cancelling entire account to continue remaining bill credits, or "
            "credits stop & balance on required finance agreement is due "
            "(e.g., $1,399.99 - Samsung Galaxy S26 Ultra 256GB). Qualifying credit, service "
            "($95+/mo. plan w/AutoPay; plus taxes/fees) required. "
            "Up to $1,200 via bill credits; allow 2 bill cycles."
        )
        offer = parse_offer_detail(headline, detail_text, "Samsung", "https://www.t-mobile.com/offers/samsung-phone-deals")
        self.assertIsNotNone(offer)
        self.assertEqual(offer["credit"], 1200.0)
        self.assertEqual(offer["term"], 36)
        self.assertEqual(offer["monthly"], 5.56)  # (1399.99 - 1200) / 36, not / 24

    def test_parse_offer_detail_term_falls_back_when_unstated(self):
        headline = "Get yours on a qualifying plan. Get full terms"
        detail_text = (
            "Balance on required finance agreement is due "
            "(e.g., $899.99 - Google Pixel 11 128GB). Qualifying credit, service "
            "($55+/mo. plan w/AutoPay; plus taxes/fees) required. "
            "Up to $900 via bill credits; allow 2 bill cycles."
        )
        offer = parse_offer_detail(headline, detail_text, "Google", "https://www.t-mobile.com/offers/google-phone-deals")
        self.assertIsNotNone(offer)
        self.assertEqual(offer["term"], 24)
        self.assertEqual(offer["monthly"], 0.0)

    def test_parse_offer_detail_leaves_unnamed_tiers_unverified(self):
        headline = "iPhone 17 Pro On Us."
        detail_text = (
            "iPhone 17 Pro On Us. No trade-in needed. Contact us before cancelling entire account to "
            "continue remaining bill credits, or credits stop & balance on required finance agreement "
            "is due (e.g. $829.99 - iPhone 17 256GB). Qualifying credit, service ($85+/mo. plan "
            "w/AutoPay; plus taxes & fees) required. Up to $830 via bill credits; allow 2 bill cycles."
        )
        offer = parse_offer_detail(headline, detail_text, "Apple", "https://www.t-mobile.com/offers/apple-iphone-deals")
        self.assertIsNotNone(offer)
        self.assertIsNotNone(offer["tierLadder"]["high"])
        self.assertIsNone(offer["tierLadder"]["mid"])
        self.assertIsNone(offer["tierLadder"]["low"])


if __name__ == "__main__":
    unittest.main()
