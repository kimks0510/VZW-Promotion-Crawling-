"""Gap-fill tests: prospect ladders/generation tiers, T-Mix thresholds,
line actions, internal-calendar CRM merge. Synthetic fixtures only."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vzw_promo_tracker import internal_calendar, verizon_prospect as vp
from vzw_promo_tracker.deep_promotions import coverage, legacy_records
from vzw_promo_tracker.tmobile_collector import qualifying_tiers


class FakeSession:
    seeded = True

    def __init__(self, responses):
        self.responses = responses

    def post(self, path, payload, referer=""):
        for key, value in self.responses.items():
            if key in path:
                return value
        return None

    def get_text(self, url):
        return self.responses.get("byod_html")


class VerizonProspectTest(unittest.TestCase):
    def test_plan_ladder(self):
        session = FakeSession({"getEligiblePlanPricePromotions": {
            "eligiblePlanPromotions": {
                "74500": {"discountAmount": 1200.0, "promotionId": "p1"},
                "63217": {"discountAmount": 1020.0, "promotionId": "p2"},
                "63215": {"discountAmount": 840.0, "promotionId": "p3"}}}})
        ladder = vp.plan_ladder(session, model_name="Galaxy Example",
                                brand="Samsung", sor_id="SOR1",
                                promo_type="BIC", promotion_id="p1",
                                sed_offer_id="1")
        self.assertEqual([ladder[t]["credit"] for t in (1, 2, 3)],
                         [1200.0, 1020.0, 840.0])

    def test_generation_tiers(self):
        device_map = {"Phone New": 1200.0, "Phone Old": 600.0}
        ladder = {1: {"credit": 1200.0}, 2: {"credit": 1200.0},
                  3: {"credit": 840.0}}
        tiers = vp.generation_tiers(device_map, ladder, {1: 600.0, 2: 600.0, 3: 420.0})
        self.assertEqual(tiers[0]["amountsByPlanTier"], [1200.0, 1200.0, 840.0])
        self.assertEqual(tiers[1]["amountsByPlanTier"], [600.0, 600.0, 420.0])
        self.assertEqual(tiers[1]["eligibleDevices"], ["Phone Old"])

    def test_older_high_amount_comes_from_the_device_map(self):
        tiers = vp.generation_tiers({"New": 1200.0, "Old": 600.0}, None,
                                    {1: 510.0, 2: 510.0, 3: 420.0})
        self.assertEqual(tiers[1]["amountsByPlanTier"], [600.0, 510.0, 420.0])

    def test_device_map_is_not_shared_between_differently_capped_phones(self):
        from vzw_promo_tracker.deep_promotions import _device_map_key
        self.assertNotEqual(_device_map_key({"headlineCredit": 700}, "1", "EUP"),
                            _device_map_key({"headlineCredit": 1020}, "1", "EUP"))

        self.assertNotEqual(
            _device_map_key({"headlineCredit": 1100, "brand": "Samsung"}, "1", "NSE"),
            _device_map_key({"headlineCredit": 1100, "brand": "Motorola"}, "1", "NSE"))

    def test_older_phone_amount_on_mid_and_low(self):
        plans = {1: ["74500"], 2: ["63217", "74500"], 3: ["63215", "63217", "74500"]}

        def older(high, newer, *offers):
            seo = [{"promoType": "TRADEIN_PROMO", "discAmount": amount,
                    "planIds": plans[plan]} for plan, amount in offers]
            return vp.older_tier_amounts(seo, high, newer)

        # Newer and older offers listed as a pair per plan.
        self.assertEqual(older({"n": 1100, "o": 600}, {2: 1020, 3: 840},
                               (1, 1100), (1, 600), (2, 1020), (2, 510), (3, 840), (3, 420)),
                         {2: 510, 3: 420})
        # Newer phones get one amount on every plan: the lone Plus offer is the older one.
        self.assertEqual(older({"n": 700, "o": 600}, {2: 700, 3: 700},
                               (2, 600), (3, 700), (3, 420)), {2: 600, 3: 420})
        # Two older offers on Welcome: the better one applies.
        self.assertEqual(older({"n": 900, "o": 550}, {2: 900, 3: 900},
                               (2, 550), (3, 900), (3, 740), (3, 550), (3, 370)),
                         {2: 550, 3: 550})
        # Only the newer offer is listed: nothing is made up.
        self.assertEqual(older({"n": 1100, "o": 600}, {2: 1020, 3: 420},
                               (2, 1020), (3, 420)), {})

    def test_failed_lookup_keeps_the_last_confirmed_amounts(self):
        from vzw_promo_tracker.deep_promotions import carry_verizon

        def rec(day, credits, tiers, notes, headline=1200):
            return {"headlineModel": "Phone", "category": "T/I", "observedDate": day,
                    "lineActions": ["NEW_PORT"], "headlineCredit": headline,
                    "legacy": {"promotionId": "p1"}, "eligibilityNotes": notes,
                    "unknownFields": ["tradeIn.generationTiers"],
                    "planTiers": [{"label": n, "credit": c, "monthly": 0}
                                  for n, c in zip(("High", "Mid", "Low"), credits)],
                    "tradeIn": {"required": True, "generationTiers": tiers}}

        gens = [{"label": "Tier1", "amountsByPlanTier": [1200, 1020, 840]}]
        old = {"promotions": [rec("2026-12-01", [1200, 1020, 840], gens,
                                  ["plan-tier ladder via prospect x"])]}
        today = rec("2026-12-02", [1200, 1200, 1200], [], [])
        self.assertEqual(carry_verizon([today], old), 1)
        self.assertEqual([t["credit"] for t in today["planTiers"]], [1200, 1020, 840])
        self.assertEqual(today["tradeIn"]["generationTiers"], gens)
        self.assertEqual(today["carriedFrom"], "2026-12-01")
        # A price change moves the monthly of a carried credit too.
        dearer = rec("2026-12-02", [1200, 1200, 1200], [], [])
        dearer.update(retail=1380, termMonths=36)
        carry_verizon([dearer], old)
        self.assertEqual([t["monthly"] for t in dearer["planTiers"]], [0, 10, 15])
        # The day the amounts were read survives a second failed run.
        again = rec("2026-12-03", [1200, 1200, 1200], [], [])
        carry_verizon([again], {"promotions": [today]})
        self.assertEqual(again["carriedFrom"], "2026-12-01")
        for other in (rec("2026-12-02", [900] * 3, [], [], headline=900),
                      rec("2027-02-15", [1200] * 3, [], [])):
            self.assertEqual(carry_verizon([other], old), 0)

    def test_product_page_gives_todays_lower_plan_credits(self):
        import json
        from vzw_promo_tracker.deep_promotions import read_page_ladders

        def page(mid, low):
            plan = lambda pid, promo, text: {"planId": pid, "promos": {promo: {
                "promotionId": promo, "promoType": "BIC" if text else "", "badgeText": text}}}
            data = {"plansData": {"plans": [
                plan(74500, "upg", ""), plan(63217, "m", f"Save ${mid} on your new device."),
                plan(63215, "l", f"Save ${low} on your new device.")]}}
            return f"self.__next_f.push([1,{json.dumps(json.dumps(data, separators=(",", ":")))}])"

        def rec(actions, credits):
            return {"headlineModel": "Phone", "category": "EIP", "lineActions": actions,
                    "headlineCredit": credits[0], "retail": 1200, "termMonths": 36,
                    "carriedFrom": "2026-12-31", "unknownFields": [],
                    "eligibilityNotes": ["plan-tier ladder via prospect x"],
                    "legacy": {"promotionId": "new", "promoType": "BIC",
                               "canonicalUrl": "smartphones/phone/"},
                    "planTiers": [{"label": n, "credit": c, "monthly": 0}
                                  for n, c in zip(("High", "Mid", "Low"), credits)]}

        new, upg = rec(["NEW_PORT"], [1200, 1020, 840]), rec(["UPG"], [1020, 720, 420])
        stats = read_page_ladders([new, upg], lambda url: (200, page(960, "780")), 0)
        self.assertEqual(stats, {"read": 1, "filled": 1, "refused": None})
        self.assertEqual([t["credit"] for t in new["planTiers"]], [1200, 960, 780])
        self.assertNotIn("carriedFrom", new)
        self.assertEqual(upg["carriedFrom"], "2026-12-31")
        # A page showing the upgrade amounts is not taken for the new line.
        new = rec(["NEW_PORT"], [1200, 1020, 840])
        read_page_ladders([new, upg], lambda url: (200, page(720, 420)), 0)
        self.assertEqual([t["credit"] for t in new["planTiers"]], [1200, 1020, 840])
        # A refusal ends the reading.
        calls = []
        stats = read_page_ladders([new, rec(["NEW_PORT"], [1200, 1020, 840])],
                                  lambda url: calls.append(url) or (403, ""), 0)
        self.assertEqual((len(calls), stats["refused"]), (1, 403))

    def test_refused_lookup_is_not_repeated(self):
        from urllib.error import HTTPError
        calls = []

        def refuse(req, timeout=0):
            calls.append(req.full_url)
            raise HTTPError(req.full_url, 418, "", {}, None)

        session = vp.ProspectSession.__new__(vp.ProspectSession)
        session.seeded, session.refused = True, set()
        session.opener = type("Opener", (), {"open": staticmethod(refuse)})
        self.assertIsNone(session.post("/x", {}))
        self.assertIsNone(session.post("/x", {}))
        self.assertEqual(len(calls), 1)

    def test_byod_offer_parsed_from_fine_print(self):
        session = FakeSession({"byod_html":
                               "Bring your own phone $30/month per line after "
                               "AutoPay and $15/mo switch discount. $15/mo "
                               "Switch discount requires port-in."})
        offer = vp.byod_plan_offer(session, "2026-01-01")
        self.assertEqual(offer["lineCharge"], 15.0)
        self.assertIn("BYOD_PLUS", offer["lineActions"])


def tmobile_snapshot(detail, mechanic="EIP", trade=False):
    return {"meta": {"snapshotDate": "2026-01-01"}, "promotions": [{
        "id": "tmobile-x", "offerId": "x", "brand": "Samsung",
        "model": "Galaxy Example", "mechanic": mechanic, "credit": 1000,
        "monthly": 5.56, "retail": 1200, "term": 36, "tradeIn": trade,
        "anyCondition": False, "plan": "$75+/mo. plan w/AutoPay",
        "lineAction": "Offer-dependent", "headline": "Example offer",
        "rawText": detail, "detailText": detail, "tiv": None,
        "tierLadder": {"high": 5.56, "mid": None, "low": None},
        "source": "https://example.invalid", "sourceLabel": "synthetic",
        "confidence": "High"}]}


class TMobileGapfillTest(unittest.TestCase):
    def test_threshold_tiers(self):
        self.assertEqual(qualifying_tiers("service ($95+/mo. plan)"), {"high"})
        self.assertEqual(qualifying_tiers("service ($75+/mo. plan)"),
                         {"high", "mid"})
        self.assertEqual(qualifying_tiers("service ($55+/mo. plan)"),
                         {"high", "mid", "low"})

    def test_legacy_tiers_line_action_anchors(self):
        detail = ("Requires 2 Picks, service ($75+/mo. plan w/AutoPay), "
                  "new voice line. Trade-in (e.g., Save $1,000: Galaxy S20 / "
                  "Save: $500: Galaxy A14).")
        records = legacy_records(
            tmobile_snapshot(detail, mechanic="Trade-in", trade=True),
            "T-Mobile")
        rec = records[0]
        self.assertEqual([t["monthly"] for t in rec["planTiers"]],
                         [5.56, 5.56, None])
        self.assertIn("planTiers.low(ineligible-below-threshold)",
                      rec["unknownFields"])
        self.assertEqual(rec["lineActions"], ["NEW_NON_PORT"])
        self.assertEqual(rec["legacy"]["picksRequired"], 2)
        tiers = rec["tradeIn"]["generationTiers"]
        self.assertEqual([t["amountsByPlanTier"][0] for t in tiers],
                         [1000.0, 500.0])
        self.assertNotIn("tradeIn.generationTiers", rec["unknownFields"])

    def test_port_and_trade_only_upg(self):
        port = legacy_records(tmobile_snapshot(
            "new voice line, port-in (Verizon or another eligible carrier), "
            "service ($95+/mo. plan)"), "T-Mobile")[0]
        self.assertEqual(port["lineActions"], ["NEW_PORT"])
        upg = legacy_records(tmobile_snapshot(
            "service ($95+/mo. plan). Trade-in (e.g., Save $900: Phone X).",
            mechanic="Trade-in", trade=True), "T-Mobile")[0]
        self.assertEqual(upg["lineActions"], ["UPG"])


class InternalCalendarTest(unittest.TestCase):
    def test_merge_creates_crm_and_enriches(self):
        records = legacy_records(tmobile_snapshot(
            "new voice line, service ($95+/mo. plan)"), "T-Mobile")
        rows = [
            {"carrier": "T-Mobile", "model": "Galaxy Example",
             "category": "CRM", "lineAction": "UPG",
             "segmentLabel": "예시 세그먼트", "targetSizeMillions": "0.0",
             "targetSizeRaw": "대상 0.0M", "lineCharge": "0",
             "creditHigh": "0", "creditMid": "0", "creditLow": "0",
             "termMonths": "36"},
            {"carrier": "T-Mobile", "model": "Galaxy Example",
             "category": "EIP", "lineCharge": "0",
             "followUpStartDate": "2027-01-01", "followUpHigh": "0",
             "followUpMid": "0", "followUpLow": "0"},
        ]
        stats = internal_calendar.merge_calendar(records, rows, "2026-01-01")
        self.assertEqual(stats["created"], 1)
        crm = next(r for r in records if r["category"] == "CRM")
        self.assertEqual(crm["crm"]["segmentLabel"], "예시 세그먼트")
        self.assertNotIn("crm", crm["unknownFields"])
        eip = next(r for r in records if r["category"] == "EIP")
        self.assertIsNotNone(eip["followUp"])
        self.assertEqual(coverage(records)["crmFilled"], 1)


class ByodMultiLineTest(unittest.TestCase):
    def test_price_and_credit_must_name_the_same_lines(self):
        text = ("get {} lines for $100/mo\n $25/line/mo after AutoPay. $30/line/mo w/4 lines, "
                "less $20 monthly promo credits applied to account over 36 months.")
        self.assertEqual(vp._byod_multi_line(text.format(4)),
                         {"lines": 4, "total": 100, "monthlyCredit": 20, "months": 36})
        self.assertIsNone(vp._byod_multi_line(text.format(3)))
        self.assertIsNone(vp._byod_multi_line("$30/month per line"))


if __name__ == "__main__":
    unittest.main()
