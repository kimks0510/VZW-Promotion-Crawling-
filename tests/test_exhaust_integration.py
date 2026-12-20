"""Exhaust-integration tests (2026-12-19 investigations). Synthetic only."""
import json
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vzw_promo_tracker import att_collector, public_offers, verizon_prospect as vp
from vzw_promo_tracker.deep_promotions import (
    attach_matched_plans, coverage, envelope, legacy_records,
    matched_plans_of, tier_status_of, validate_envelope,
    verizon_records)
from vzw_promo_tracker.tmobile_collector import detect_trade, parse_offer_detail


class FakeSession:
    seeded = True

    def __init__(self, seo):
        self.seo = seo

    def post(self, path, payload, referer=""):
        return {"promotions": self.seo}


class VerizonRotationTest(unittest.TestCase):
    def test_plus_ultimate_rotates_to_low_sibling(self):
        session = FakeSession([{
            "promotionId": "synthetic-low", "promoType": "BIC",
            "discAmount": 300, "planIds": [63215, 63217, 69185, 74500],
            "lineRequired": "Upgrade req'd."}])
        self.assertEqual(
            vp.upg_bic_rotation(session, "phones/example/", "1"), {3: 300.0})

    def test_ultimate_only_rotates_to_mid_only(self):
        session = FakeSession([{
            "promotionId": "synthetic-mid", "promoType": "BIC",
            "discAmount": 720, "planIds": [63217, 69185, 74500],
            "eligibleFlows": ["EUP"]}])
        self.assertEqual(
            vp.upg_bic_rotation(session, "phones/example/", "1"), {2: 720.0})
        self.assertEqual(vp.upg_bic_mid(session, "phones/example/", "1"), 720.0)


def grid_payload(promos):
    return {"productListById": {"1": {
        "displayName": "Example Phone", "brandName": "Example",
        "productId": "p1", "canonicalUrl": "phones/example/",
        "price": {"FRP": {"originalPrice": 1000},
                  "DPP": {"contractTerm": 36, "promotion": {"price": {
                      "allPromotions": promos}}}}}}}


class VerizonClassificationTest(unittest.TestCase):
    def test_simple_not_applicable_and_denominator(self):
        records, _ = verizon_records(grid_payload([{
            "promotionId": "s1", "promoType": "SIMPLE", "discAmount": 500,
            "discountedPrice": 10, "planReqmt": "Simplicity Plan required.",
            "eligibleFlows": ["NSE"], "isPortInRestricted": False}]),
            "2026-01-01")
        self.assertEqual(tier_status_of(records[0])["mid"], "not_applicable")
        cov = coverage(records)
        self.assertEqual(cov["planTierDenominator"]["mid"], 0)
        self.assertEqual(cov["planTierStatus"]["mid"]["not_applicable"], 1)

    def test_upg_ultimate_only_ineligible_sibling_unknown(self):
        records, _ = verizon_records(grid_payload([{
            "promotionId": "u1", "promoType": "BIC", "discAmount": 1000,
            "discountedPrice": 0, "planReqmt": "Unlimited Ultimate required.",
            "planIds": [69185, 74500], "eligibleFlows": ["EUP"],
            "isPortInRestricted": False}]), "2026-01-01")
        self.assertIn("planTiers.low(entity-ineligible-sibling-unknown)",
                      records[0]["unknownFields"])
        self.assertEqual(tier_status_of(records[0])["low"], "ineligible")


class VerizonPublicOffersTest(unittest.TestCase):
    PAGES = {
        "important-plan-information":
            "Activation/Upgrade Fee: $40 per line, waived for Loyalty.",
        "switcher-discount-faqs": "Save $15/month for every line you bring.",
        "auto-pay-faqs": "Up to $10 monthly per-line discount with AutoPay.",
    }

    def get(self, url):
        for key, text in self.PAGES.items():
            if key in url:
                return text
        return None

    def test_fee_and_switch_records_parse_failure_omits(self):
        records = public_offers.verizon_public_records(self.get, "2026-01-01")
        kinds = {r["legacy"]["etcKind"] for r in records}
        self.assertEqual(kinds, {"activation_fee", "switch_save", "autopay"})
        fee = next(r for r in records
                   if r["legacy"]["etcKind"] == "activation_fee")
        self.assertEqual(fee["legacy"]["activationFee"], 40.0)
        self.assertIsNone(fee["lineCharge"])  # one-time, not monthly


class TMobileTradeTest(unittest.TestCase):
    def test_wording_variants_detected(self):
        self.assertTrue(detect_trade("Save: $800: Galaxy Example / $400: Galaxy Old"))
        self.assertTrue(detect_trade(
            "eligible trade-in in any condition (e.g., Save $900: iPhone Example)"))
        self.assertTrue(detect_trade("trade-in (e.g., Save: $700: Pixel Example)"))
        self.assertFalse(detect_trade("No trade-in needed. New line required."))

    def test_model_from_price_parenthetical_not_anchor(self):
        detail = ("Get it On Us with 36 monthly bill credits. "
                  "(e.g., $1,100.00 - Samsung Galaxy S26+ 256GB) "
                  "Up to $1,100 via bill credits on a $95+/mo. plan. "
                  "Save: $1,100: Galaxy S25+ / $550: Galaxy A14) "
                  "with eligible trade-in, new voice line required.")
        offer = parse_offer_detail("Galaxy S26+ On Us", detail, "Samsung",
                                   "https://example.invalid/")
        self.assertEqual(offer["model"], "Galaxy S26+")
        self.assertEqual(offer["mechanic"], "Trade-in")
        self.assertIn("Galaxy A14", offer["tiv"])


def tmobile_snapshot(promos):
    return {"meta": {"snapshotDate": "2026-01-01"}, "promotions": promos}


class TMobileLegacyTest(unittest.TestCase):
    def promo(self, **kw):
        base = {"id": "tmobile-x", "brand": "Example", "model": "Galaxy Example",
                "mechanic": "EIP", "credit": 800, "monthly": 0, "retail": 800,
                "term": 36, "tradeIn": False, "tierLadder": {"high": 0},
                "rawText": "", "detailText": "", "headline": "",
                "lineAction": "Offer-dependent", "confidence": "High"}
        return {**base, **kw}

    def test_anchors_unconditional_and_category_fixed(self):
        snap = tmobile_snapshot([self.promo(
            rawText="Save: $800: Galaxy New / $400: Galaxy A14) "
                    "$95+/mo. plan, new voice line")])
        (rec,) = legacy_records(snap, "T-Mobile")
        self.assertEqual(rec["category"], "T/I")
        self.assertEqual(len(rec["legacy"]["tradeInAnchors"]), 2)
        self.assertTrue(rec["tradeIn"]["generationTiers"])
        self.assertEqual(tier_status_of(rec)["mid"], "ineligible")
        self.assertEqual(rec["lineCharge"], 35.0)
        self.assertTrue(rec["legacy"]["lineChargeUpTo"])

    def test_wearable_aal_inferred_and_tier_not_applicable(self):
        snap = tmobile_snapshot([self.promo(
            model="Galaxy Watch Example",
            rawText="wearable service ($15+/mo plan) required; "
                    "cancelled wearable lines must be reactivated")])
        (rec,) = legacy_records(snap, "T-Mobile")
        self.assertEqual(rec["lineActions"], ["AAL"])
        self.assertIn("lineActions.wearable_inferred", rec["unknownFields"])
        self.assertEqual(tier_status_of(rec)["low"], "not_applicable")
        self.assertEqual(coverage([rec])["planTierDenominator"]["low"], 0)

    def test_accessory_line_action_not_applicable(self):
        snap = tmobile_snapshot([self.promo(model="Galaxy Ring Example",
                                            rawText="qualifying credit and service req'd")])
        (rec,) = legacy_records(snap, "T-Mobile")
        self.assertNotIn("lineActions", rec["unknownFields"])
        self.assertIn("lineActions(not_applicable-accessory)",
                      rec["unknownFields"])


class TMobileEtcTest(unittest.TestCase):
    def test_offers_cards_and_bundle_amount_from_page(self):
        text = ("$250 off any Apple Watch when picking up another. "
                "Switch: up to $800/line to pay off old phones. "
                "$540 back over 36 months on Saver. "
                "Save $15/month bundled with a phone plan on home internet. "
                "Buy 3 or more accessories and save 25%.")
        records = public_offers.tmobile_etc_records(text, "2026-01-01")
        by_kind = {r["legacy"]["etcKind"]: r for r in records}
        self.assertEqual(by_kind["bogo_watch"]["headlineCredit"], 250.0)
        self.assertEqual(by_kind["switch_payoff"]["headlineCredit"], 800.0)
        self.assertEqual(by_kind["byod_saver"]["termMonths"], 36)
        self.assertEqual(by_kind["internet_bundle"]["headlineMonthly"], 15.0)

    def test_segment_plans_only_when_priced(self):
        self.assertEqual(public_offers.parse_segment_plans("T-Mix Loaded"), [])
        plans = public_offers.parse_segment_plans(
            "T-Mix Loaded w/ First Responder Savings original price $95 "
            "/month sale price $80 /mo. for 1 phone line")
        self.assertEqual(plans[0]["saleMonthly"], 80.0)


class AttTest(unittest.TestCase):
    def test_double_count_anomaly_guard(self):
        card = ("Apple iPhone Example Pro Price was $30.55 per month, now "
                "$9.99 per month for 36 months. Includes additional "
                "$5.56/mo. bill credit. New line required. See offer details")
        offer = att_collector.parse_card_text(card, "Apple",
                                              "https://example.invalid/")
        self.assertTrue(offer["creditUnresolved"])
        snap = {"meta": {"snapshotDate": "2026-01-01"}, "promotions": [{
            **offer, "tierLadder": {"high": 9.99, "mid": None, "low": None}}]}
        (rec,) = legacy_records(snap, "AT&T")
        self.assertIsNone(rec["headlineCredit"])
        self.assertIn("headlineCredit(double-count-unresolved)",
                      rec["unknownFields"])

    def test_fetcher_budget_robots_spacing(self):
        calls = []

        class Resp:
            status = 200

            def __init__(self, body):
                self.body = body

            def read(self):
                return self.body.encode()

            def __enter__(self):
                return self

            def __exit__(self, *a):
                return False

        def opener(req, timeout=0):
            calls.append(req.full_url)
            if req.full_url.endswith("robots.txt"):
                return Resp("User-agent: *\nDisallow: /search/\n")
            return Resp("<html>ok</html>")

        sleeps = []
        fetcher = att_collector.AttFetcher(
            opener=opener, sleep=sleeps.append, clock=lambda: 0.0,
            max_gets=3, spacing=2.0)
        self.assertEqual(fetcher.fetch("https://www.att.com/deals/")[0], 200)
        self.assertEqual(fetcher.fetch("https://www.att.com/search/x")[0], None)
        fetcher.fetch("https://www.att.com/bundles/")
        self.assertEqual(fetcher.fetch("https://www.att.com/wireless/")[0], None)
        self.assertNotIn("https://www.att.com/search/x", calls)
        self.assertTrue(sleeps)  # spacing enforced

    def test_etc_records(self):
        pages = {
            "switch-and-save": "Get up to $800 per line reward card.",
            "appreciation": "20% off Premium 2.0, 15% off Extra 2.0, "
                            "10% off Value 2.0 plans.",
            "bundles": "Save up to $420 per year with fiber.",
            "byod": "$5/mo. credit for 36 months on Value 2.0+.",
        }

        def get(url):
            return next((t for k, t in pages.items() if k in url), None)

        records = public_offers.att_etc_records(get, "2026-01-01")
        by_kind = {r["legacy"]["etcKind"]: r for r in records}
        self.assertEqual(by_kind["switch"]["headlineCredit"], 800.0)
        self.assertEqual(by_kind["appreciation"]["legacy"]["premiumPct"], 20.0)
        self.assertEqual(by_kind["bundle"]["legacy"]["annualCredit"], 420.0)
        self.assertEqual(by_kind["byod"]["termMonths"], 36)


class SchemaTest(unittest.TestCase):
    def test_third_party_aggregator_enum_and_validation(self):
        schema = json.loads((ROOT / "schema/promotion-schema.json")
                            .read_text(encoding="utf-8"))
        text = json.dumps(schema)
        self.assertIn("third_party_aggregator", text)
        rec = public_offers.tmobile_etc_records(
            "up to $800/line to pay off", "2026-01-01")[0]
        rec["source"] = {"type": "third_party_aggregator",
                         "url": "https://example.invalid/", "label": "Example"}
        env = envelope("T-Mobile", "2026-01-01", "synthetic", [rec])
        self.assertEqual(validate_envelope(env), [])
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        jsonschema.validate(env, schema)


class MatchedPlansTest(unittest.TestCase):
    def test_simplicity_and_wearable_matching_not_blank(self):
        simplicity = {"planTiers": [], "eligibilityNotes": ["Simplicity Plan required."],
                      "unknownFields": ["planTiers(simplicity-outside-high-mid-low)"],
                      "legacy": {"planIds": ["73293"]}}
        self.assertEqual(matched_plans_of(simplicity)[0]["name"], "Simplicity Plan (planId 73293, 변형 미확인)")
        self.assertEqual(matched_plans_of(simplicity)[0]["planIds"], ["73293"])
        wearable = {"planTiers": [{"tier": 1, "label": "High", "planNames": ["T-Mix Loaded"],
                                   "credit": None, "monthly": None}],
                    "eligibilityNotes": ["$15+/mo. plan w/AutoPay"],
                    "unknownFields": ["planTiers(not_applicable-wearable-accessory)"],
                    "legacy": {"plan": "$15+/mo. plan w/AutoPay"}}
        self.assertIn("$15+", matched_plans_of(wearable)[0]["name"])

    def test_att_tier_credit_derived_per_tier(self):
        snap = {"meta": {"snapshotDate": "2026-01-01"}, "promotions": [{
            "model": "Synthetic Phone", "mechanic": "Trade-in", "credit": 1200.0,
            "monthly": 5.56, "retail": 1400.04, "term": 36, "tradeIn": True,
            "plan": "Extra 2.0 or higher: up to $1,000 credit",
            "tierLadder": {"high": 5.56, "mid": 11.11, "low": 25.0},
            "headline": "$1,200 off", "rawText": "", "detailText": ""}]}
        rec = legacy_records(snap, "AT&T")[0]
        attach_matched_plans([rec])
        credits = {t["label"]: t["credit"] for t in rec["planTiers"]}
        self.assertEqual(credits["High"], 1200.0)
        self.assertAlmostEqual(credits["Mid"], 1000.08, places=2)
        self.assertAlmostEqual(credits["Low"], 500.04, places=2)
        self.assertEqual([m["tier"] for m in rec["matchedPlans"]],
                         ["High", "Mid", "Low"])


if __name__ == "__main__":
    unittest.main()


class PlanTaxonomyAuditTest(unittest.TestCase):
    def test_all_plan_ids_accounted_unmapped_kept(self):
        ids = ["17993", "63217", "69185", "74500", "99231"]
        rec = {"carrier": "Verizon", "category": "T/I",
               "legacy": {"planIds": ids},
               "eligibilityNotes": ["Unlimited Plus or Ultimate plan required."],
               "planTiers": [], "unknownFields": []}
        matched = matched_plans_of(rec)
        self.assertEqual(sorted(m["planIds"][0] for m in matched), sorted(ids))
        self.assertEqual(sum(m["status"] == "unmapped" for m in matched), 2)

    def test_simplicity_variants_not_lumped(self):
        rec = {"carrier": "Verizon", "legacy": {"planIds": ["73293", "75730"]},
               "eligibilityNotes": [], "planTiers": [], "unknownFields": []}
        matched = matched_plans_of(rec)
        self.assertEqual(len(matched), 2)
        self.assertTrue(all(m["status"] == "off-ladder" for m in matched))

    def test_tmobile_legacy_and_segment_distinct(self):
        rec = {"carrier": "T-Mobile", "legacy": {"plan": "$95+/mo. plan"},
               "eligibilityNotes": [
                   "Experience Beyond or T-Mix Loaded w/ Military Savings "
                   "plan required."],
               "planTiers": [], "unknownFields": []}
        by_name = {m["name"]: m["status"] for m in matched_plans_of(rec)}
        self.assertEqual(by_name["Experience Beyond"], "legacy")
        self.assertEqual(
            by_name["T-Mix Loaded w/ Military Savings"], "segment")

    def test_wearable_15_resolves_watch_plan_plus(self):
        rec = {"carrier": "T-Mobile", "legacy": {},
               "eligibilityNotes": ["$15+/mo. wearable plan required."],
               "planTiers": [], "unknownFields": []}
        self.assertIn("Watch Plan Plus 3.0",
                      [m["name"] for m in matched_plans_of(rec)])
