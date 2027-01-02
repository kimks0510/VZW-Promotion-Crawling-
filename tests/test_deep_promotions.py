"""Synthetic fixtures only -- no internal figures."""
import json
import unittest
from collections import defaultdict
from pathlib import Path

from vzw_promo_tracker.deep_promotions import (
    fill_tmobile_picks, fill_upg_plans, read_upg_offers, verizon_due,
    attach_observed_period, empty_history, envelope, group_entities,
    legacy_records, render_report, update_observed_history,
    validate_envelope, verizon_records,
)

ROOT = Path(__file__).resolve().parents[1]


def product(pid, name, brand, retail, promos):
    return {"productId": pid, "displayName": name, "brandName": brand,
            "skuStorage": "256GB", "defaultObjSkuId": f"sku-{pid}",
            "price": {"FRP": {"originalPrice": retail},
                      "DPP": {"contractTerm": 36,
                              "promotion": {"price": {"allPromotions": promos}}}}}


def promo(pid, ptype, credit, monthly, flows, plan_ids=None, req=None, badge=""):
    return {"promotionId": pid, "promoType": ptype, "discAmount": credit,
            "discountedPrice": monthly, "eligibleFlows": flows,
            "planIds": plan_ids or [], "planReqmt": req,
            "campaignIds": ["c1"], "sedOfferId": 1, "isPortInRestricted": False,
            "promoBadgeMessages": [{"badgeText": badge,
                                    "badgeToolTipUrl": f"/us/promotion/details?promoId={pid}"}]}


PAYLOAD = {"productListById": {
    "p1": product("p1", "Samsung Galaxy Example Ultra", "Samsung", 1000.0, [
        promo("promo1", "TRADEIN_PROMO", 800, 5.55, ["NSE", "AAL"],
              plan_ids=["69185", "63217"], req="Unlimited Plus or Ultimate plan required.",
              badge="Save $800 with trade-in. New line req'd."),
        promo("promo2", "BICBMSM", 300, 19.44, ["NSE", "AAL", "EUP"],
              req="Any plan", badge="Save $300 on an Example Watch"),
        promo("promo3", "SIMPLE", 200, 22.22, ["NSE"], req="Simplicity plan required."),
    ]),
    "p2": product("p2", "Apple iPhone Example", "Apple", 900.0, [
        promo("promo2", "BICBMSM", 300, 16.66, ["NSE", "AAL", "EUP"],
              req="Any plan", badge="Save $300 on an Example Watch"),
        promo("promo4", "BIC", 450, 12.5, ["EUP"], plan_ids=["69185"],
              req="Unlimited Ultimate plan required."),
    ]),
    "p3": {"productId": "p3", "displayName": "Unlocked Example",
           "brandName": "Example", "price": {"FRP": {"originalPrice": 100}}},
}}


class VerizonDeepTests(unittest.TestCase):
    def setUp(self):
        self.records, self.skipped = verizon_records(PAYLOAD, "2026-01-01")

    def test_all_promotions_kept_not_best_one(self):
        self.assertEqual(len(self.records), 5)
        self.assertEqual(len(self.skipped), 1)
        cats = [r["category"] for r in self.records]
        self.assertEqual(cats.count("T/I"), 1)
        self.assertEqual(cats.count("ETC"), 2)
        self.assertEqual(cats.count("EIP"), 2)

    def test_tier_evidence_only(self):
        ti = next(r for r in self.records if r["legacy"]["promotionId"] == "promo1")
        tiers = {t["label"]: t for t in ti["planTiers"]}
        self.assertEqual(tiers["High"]["credit"], 800)
        self.assertEqual(tiers["High"]["planNames"], ["Unlimited Ultimate"])
        self.assertEqual(tiers["Mid"]["credit"], 800)
        self.assertIsNone(tiers["Low"]["credit"])  # not evidenced -> 미확인
        self.assertIn("planTiers.low", ti["unknownFields"])
        self.assertEqual(ti["lineActions"], ["NEW_PORT", "NEW_NON_PORT", "AAL_PORT", "AAL_NON_PORT"])
        self.assertIn("tradeIn.generationTiers", ti["unknownFields"])
        self.assertIn("crm", ti["unknownFields"])
        self.assertIn("followUp", ti["unknownFields"])

    def test_bundle_benefit_model_and_any_plan_tiers(self):
        bundle = next(r for r in self.records
                      if r["legacy"]["promotionId"] == "promo2"
                      and r["headlineModel"].startswith("Galaxy"))
        self.assertEqual(bundle["benefitModel"], "Example Watch")
        self.assertTrue(all(t["credit"] == 300 for t in bundle["planTiers"]))
        self.assertTrue(any("bundle:" in n for n in bundle["eligibilityNotes"]))

    def test_simplicity_outside_ladder(self):
        simple = next(r for r in self.records if r["legacy"]["promotionId"] == "promo3")
        self.assertEqual(simple["planTiers"], [])
        self.assertTrue(any("simplicity" in u for u in simple["unknownFields"]))

    def test_entity_grouping_counts_bundle_once(self):
        entities = group_entities(self.records)
        self.assertEqual(len(entities), 4)  # promo2 grouped across 2 models
        bundle = next(e for e in entities if e["legacy"]["promotionId"] == "promo2")
        self.assertEqual(len(bundle["queryModels"]), 2)
        self.assertEqual(bundle["headlineCredit"], 300)  # same on both models
        # monthly/retail vary by model -> null at entity level, variants kept
        self.assertIsNone(bundle["headlineMonthly"])
        self.assertIsNone(bundle["retail"])
        self.assertEqual(len(bundle["legacy"]["modelVariants"]), 2)

    def test_envelope_validation_and_schema(self):
        env = envelope("Verizon", "2026-01-01", "synthetic", self.records)
        self.assertEqual(validate_envelope(env), [])
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        schema = json.loads((ROOT / "schema" / "promotion-schema.json")
                            .read_text(encoding="utf-8"))
        jsonschema.validate(env, schema)
        jsonschema.validate(
            envelope("Verizon", "2026-01-01", "synthetic",
                     group_entities(self.records)), schema)


class LegacyDeepTests(unittest.TestCase):
    SNAPSHOT = {"meta": {"carrier": "T-Mobile", "snapshotDate": "2026-01-01"},
                "promotions": [{
                    "id": "tmobile-x", "offerId": "x", "brand": "Samsung",
                    "model": "Galaxy Example Ultra", "mechanic": "Trade-in",
                    "credit": 800, "monthly": 5.56, "retail": 1000.0, "term": 36,
                    "tradeIn": True, "anyCondition": False,
                    "tierLadder": {"high": 5.56, "mid": 5.56, "low": None},
                    "plan": "$95+/mo. plan w/AutoPay",
                    "lineAction": "New line / port-in",
                    "headline": "Example On Us",
                    "rawText": "Qualifying credit, new line, & port-in required. "
                               "$800 via bill credits.",
                    "tiv": "$800: Galaxy Example", "observed": "2026-01-01",
                    "confidence": "High", "source": "https://example.invalid/",
                    "sourceLabel": "T-Mobile Samsung offers"}]}

    def test_tmobile_conversion(self):
        (rec,) = legacy_records(self.SNAPSHOT, "T-Mobile")
        self.assertEqual(rec["category"], "T/I")
        self.assertEqual(rec["lineActions"], ["NEW_PORT"])
        tiers = {t["label"]: t for t in rec["planTiers"]}
        self.assertEqual(tiers["High"]["planNames"], ["T-Mix Loaded"])
        self.assertEqual(tiers["Mid"]["monthly"], 5.56)
        self.assertIsNone(tiers["Low"]["monthly"])
        self.assertIn("planTiers.low", rec["unknownFields"])
        self.assertTrue(any("trade-in device amounts" in n
                            for n in rec["eligibilityNotes"]))
        self.assertIsNone(rec["endDate"])  # not stated -> 미확인

    def test_tmobile_tablet_outside_voice_ladder(self):
        # Tablet offers ride a mobile-internet line, not the voice
        # plan ladder: 해당 없음, not 미확인 (Galaxy Tab A11+ terms).
        snap = {"meta": {"snapshotDate": "2026-01-01"}, "promotions": [{
            "id": "tmo-tab", "brand": "Samsung",
            "model": "Galaxy Tab Example 5G", "mechanic": "EIP",
            "credit": 300, "monthly": 0.0, "retail": 300.0, "term": 36,
            "tradeIn": False,
            "tierLadder": {"high": None, "mid": None, "low": None},
            "lineAction": "Add a line", "headline": "Tab On Us",
            "rawText": "Qualifying credit and mobile internet line of "
                       "service ($60 w/AutoPay before account discount, "
                       "$20 after account discount) required. "
                       "Up to $300 via bill credits.",
            "observed": "2026-01-01", "confidence": "High"}]}
        (rec,) = legacy_records(snap, "T-Mobile")
        self.assertIn("planTiers(not_applicable-wearable-accessory)",
                      rec["unknownFields"])
        self.assertFalse(any(u.startswith("planTiers.")
                             for u in rec["unknownFields"]))

    def test_boilerplate_upgrade_fee_is_not_upg(self):
        # Detail-modal boilerplate ("activation/upgrade fee", "early
        # upgrade may stop credits") appears on nearly every offer and
        # must not label the line action UPG.
        snap = {"meta": {"snapshotDate": "2026-01-01"}, "promotions": [{
            "id": "att-x", "brand": "Apple", "model": "iPhone Example",
            "mechanic": "Trade-in", "credit": 100, "monthly": 0.0,
            "retail": 100.0, "term": 36, "tradeIn": True,
            "tierLadder": {"high": 0.0, "mid": None, "low": None},
            "lineAction": "Offer-dependent", "headline": "Example",
            "rawText": "with eligible trade-in",
            "detailText": "Customers must pay an activation/upgrade fee of "
                          "$35 per line. Early payoff or upgrade may stop credits.",
            "observed": "2026-01-01", "confidence": "High"}]}
        (rec,) = legacy_records(snap, "AT&T")
        self.assertEqual(rec["lineActions"], ["UNKNOWN"])
        # AT&T 2.0 tier plan names are evidenced now (Premium/Extra/Value).
        self.assertNotIn("planTiers.planNames", rec["unknownFields"])
        self.assertEqual(rec["planTiers"][0]["planNames"], ["AT&T Premium 2.0"])

    def test_att_sibling_expansion_and_ladder_repair(self):
        # Synthetic copy of the 2026-12-19/20 AT&T terms shapes.
        # Sibling models named in the terms (Galaxy S26+, Galaxy Z
        # Flip8, iPhone 17) have no Grid card; iPhone 17e is named
        # nowhere and must stay absent (미확인), never fabricated.
        def card(model, brand, retail, monthly, detail):
            return {"id": f"att-{model}", "brand": brand, "model": model,
                    "mechanic": "Trade-in", "credit": retail - monthly * 36,
                    "monthly": monthly, "retail": retail, "term": 36,
                    "tradeIn": True, "anyCondition": False,
                    "tierLadder": {"high": monthly, "mid": None, "low": None},
                    "plan": "Eligible unlimited plan",
                    "lineAction": "Offer-dependent", "headline": "off",
                    "rawText": "with eligible trade-in",
                    "detailText": ("Eligibility: New and existing customers "
                                   "activating a new line or upgrading an "
                                   "existing line. Discounts: " + detail),
                    "tiv": "$35", "observed": "2026-01-01",
                    "confidence": "High",
                    "source": "https://example.invalid/",
                    "sourceLabel": "AT&T phones"}
        snap = {"meta": {"snapshotDate": "2026-01-01"}, "promotions": [
            card("Galaxy S26 Ultra", "Samsung", 1400.04, 5.56,
                 "Up to $1,200 off Galaxy S26+ and S26 Ultra with activation on "
                 "AT&T Premium 2.0 plan or higher and trade-in of a Galaxy S22+ "
                 "or higher smartphone, in any condition. "
                 "Up to $1,000 off Galaxy S26+, and S26 Ultra with activation on "
                 "AT&T Extra 2.0 plan and trade-in of a Galaxy S22+ or higher "
                 "smartphone. Up to $500 off eligible devices with activation "
                 "on AT&T Value 2.0 plan and trade-in of an eligible smartphone."),
            card("Galaxy Z Fold8", "Samsung", 1900.08, 0.0,
                 "Up to $1,900 off Galaxy Z Fold8 and Z Fold8 Ultra only with "
                 "activation on AT&T Premium 2.0 plan or higher and trade-in "
                 "with min. trade-in value of $290 or more. "
                 "Up to $1,200 off Galaxy Z Flip8, Z Fold8 and Z Fold8 Ultra "
                 "with activation on AT&T Premium 2.0 plan or higher. "
                 "Up to $1,000 off Galaxy Z Flip8, Z Fold8, and Z Fold8 Ultra "
                 "with activation on AT&T Extra 2.0 plan. "
                 "Up to $500 off eligible devices with activation on AT&T "
                 "Value 2.0 plan."),
            card("iPhone 18 Pro Max", "Apple", 1300.32, 2.78,
                 "Up to $1,200 off iPhone 18 Pro Max and iPhone Duo with "
                 "activation on AT&T Premium 2.0 plan or higher. "
                 "Up to $930 off iPhone 18 Pro Max, iPhone Duo, and iPhone 17 "
                 "with activation on AT&T Extra 2.0 plan or higher and "
                 "trade-in of an iPhone 14 or higher, in any condition. "
                 "Max credit of up to $500 off all eligible devices with "
                 "activation on Value 2.0 plan and trade-in of an iPhone 14 "
                 "or higher. Max credit of up to $350 off all eligible "
                 "devices with activation on any eligible unlimited plan."),
        ]}
        records = legacy_records(snap, "AT&T")
        by_model = {r["headlineModel"]: r for r in records}
        self.assertNotIn("iPhone 17e", by_model)
        # Duo/Fold8 Ultra are named siblings too, with no retail
        # reference: stated credits kept, retail 미확인.
        self.assertIn("retail", by_model["iPhone Duo"]["unknownFields"])
        plan = {"High": 90, "Mid": 70, "Low": 50}
        expected = {  # model: [(credit, device monthly, MRC) H/M/L]
            "Galaxy S26+": [(1199.99, 0.0, 90.0), (1000.0, 5.56, 75.56),
                            (500.0, 19.44, 69.44)],
            "Galaxy Z Flip8": [(1199.99, 0.0, 90.0), (1000.0, 5.56, 75.56),
                               (500.0, 19.44, 69.44)],
            # Extra-or-higher $930 propagates to High, capped at retail.
            "iPhone 17": [(929.99, 0.0, 90.0), (929.99, 0.0, 70.0),
                          (500.0, 11.94, 61.94)],
        }
        for model, tiers in expected.items():
            rec = by_model[model]
            self.assertEqual(rec["category"], "T/I")
            self.assertEqual(rec["lineActions"], ["NEW_NON_PORT", "UPG"])
            self.assertIn("not AT&T-collected",
                          rec["legacy"]["retailSource"])
            got = [(t["credit"], t["monthly"],
                    round(plan[t["label"]] + t["monthly"], 2))
                   for t in rec["planTiers"]]
            self.assertEqual(got, tiers, model)
        # Source cards: Mid/Low repaired from the same terms,
        # including the Value sentence without an "AT&T" prefix.
        pro_max = {t["label"]: t["credit"]
                   for t in by_model["iPhone 18 Pro Max"]["planTiers"]}
        self.assertEqual(pro_max, {"High": 1200.0, "Mid": 930.0,
                                   "Low": 500.0})
        ultra = {t["label"]: t["credit"]
                 for t in by_model["Galaxy S26 Ultra"]["planTiers"]}
        self.assertEqual(ultra, {"High": 1200.0, "Mid": 1000.0,
                                 "Low": 500.0})

    def test_report_rendering_marks_unknown(self):
        records, _ = verizon_records(PAYLOAD, "2026-01-01")
        text = render_report(records, "Verizon", "Galaxy Example Ultra",
                             "2026-01-01", "synthetic source")
        self.assertIn("3건, T/I 1건, EIP 1건, CRM 0건, ETC 1건", text)
        self.assertIn("$800/800/미확인", text)
        self.assertIn("기간 미확인", text)  # no history attached yet
        self.assertIn("CRM", text)


class VerizonLookupOrderTests(unittest.TestCase):
    def test_changed_first_then_oldest_and_never_twice_a_day(self):
        def phone(brand, credit=900):
            return [{"brand": brand, "headlineCredit": credit,
                     "legacy": {"promoType": "BIC", "promotionId": "p"}}]
        phones = {"Old": phone("Samsung"), "New": phone("Apple"), "Today": phone("Apple"),
                  "Recent": phone("Apple"), "Changed": phone("Samsung", 800),
                  "No offer": [{"brand": "Apple", "legacy": {"promoType": "SIMPLE"}}]}
        was = [["p", 900]]
        lookups = {"models": {"Old": {"date": "2026-12-01", "offers": was},
                              "Today": {"date": "2027-01-02", "offers": was},
                              "Recent": {"date": "2026-12-30", "offers": was},
                              "Changed": {"date": "2027-01-02", "offers": was}}}
        self.assertEqual(verizon_due(phones, lookups, "2027-01-02"), ["Changed", "New", "Old"])

    def test_a_refused_run_is_continued_by_the_next(self):
        from vzw_promo_tracker.deep_promotions import enrich_verizon

        class Session:
            seeded = True

            def __init__(self, answers):
                self.answers, self.refused = answers, set()

            def post(self, path, payload, referer=""):
                if self.answers == 0:
                    self.refused.add(path)
                    return None
                self.answers -= 1
                return {}
        records = [{"brand": "Google", "headlineModel": m, "category": "EIP",
                    "lineActions": ["NEW_PORT"], "headlineCredit": 900, "planTiers": [],
                    "observedDate": "2027-01-02", "unknownFields": [], "eligibilityNotes": [],
                    "legacy": {"promoType": "BIC", "promotionId": "p"}} for m in "ABC"]
        lookups: dict = {}
        stats = enrich_verizon(records, Session(1), lookups)
        self.assertEqual((list(lookups["models"]), stats["left"]), (["A"], 2))
        stats = enrich_verizon(records, Session(9), lookups)
        self.assertEqual((list(lookups["models"]), stats["left"]), (["A", "B", "C"], 0))


class UpgradePlanFillTests(unittest.TestCase):
    @staticmethod
    def rec(promo_type, promotion_id, campaign):
        trade = promo_type == "TRADEIN_PROMO"
        return {
            "headlineModel": "Galaxy Example", "brand": "Samsung",
            "category": "T/I" if trade else "EIP", "lineActions": ["UPG"],
            "headlineCredit": 1000, "retail": 1000.0, "termMonths": 36,
            "planTiers": [{"tier": n, "label": label, "credit": credit}
                          for n, label, credit in ((1, "High", 1000),
                                                   (2, "Mid", None),
                                                   (3, "Low", None))],
            "tradeIn": {"generationTiers": [
                {"amountsByPlanTier": [1000, None, None]}] if trade else []},
            "unknownFields": ["planTiers.low(x)"], "eligibilityNotes": [],
            "legacy": {"promoType": promo_type, "promotionId": promotion_id,
                       "campaignIds": [campaign]}}

    def test_trade_in_takes_only_its_own_campaign(self):
        def offer(pid, tier, credit, campaign=None):
            return {"promotionId": pid, "tier": tier, "credit": credit,
                    "marketingId": campaign}

        class Fake:
            @staticmethod
            def upg_entities(_session, legacy, **_kw):
                if legacy["promoType"] == "BIC":
                    return [offer("b2", 2, 700.0), offer("b3", 3, 400.0)]
                return [offer("a2", 2, 700.0, "A"), offer("a3", 3, 400.0, "A"),
                        offer("c2", 2, 800.0, "C"), offer("c3", 3, 600.0, "C"),
                        offer("h1", 1, 500.0), offer("h2", 2, 350.0),
                        offer("h3", 3, 200.0)]

        eip = self.rec("BIC", "b1", "Z")
        own = self.rec("TRADEIN_PROMO", "a1", "A")
        twin = self.rec("TRADEIN_PROMO", "c1", "C")
        untagged = self.rec("TRADEIN_PROMO", "e1", "E")
        found = defaultdict(list)
        read_upg_offers([twin, own, eip, untagged], Fake, None, found)
        fill_upg_plans([twin, own, eip, untagged], found)
        credits = lambda r: [t["credit"] for t in r["planTiers"]]
        self.assertEqual(credits(eip), [1000, 700.0, 400.0])
        self.assertEqual(credits(own), [1000, 700.0, 400.0])
        self.assertEqual([g["amountsByPlanTier"] for g in
                          own["tradeIn"]["generationTiers"]],
                         [[1000, 700.0, 400.0], [500.0, 350.0, 200.0]])
        self.assertEqual(credits(twin), [1000, 800.0, 600.0])
        # Only other campaigns' amounts are listed: blank, never borrowed.
        self.assertEqual(credits(untagged), [1000, None, None])


class TmobilePickFillTests(unittest.TestCase):
    def test_amounts_apply_only_while_the_offer_is_unchanged(self):
        page = {"offers": {"Phone": {"EIP": {"3": 900, "2": 700, "1": 100},
                                     "lowerTradeIn": [{"3": 600, "2": 500}]}}}

        def rec(credit):
            return {"headlineModel": "Phone", "category": "EIP",
                    "headlineCredit": credit, "retail": 1000.0,
                    "termMonths": 36, "unknownFields": ["planTiers.low(x)"],
                    "legacy": {"picksRequired": 3},
                    "tradeIn": {"generationTiers": [
                        {"amountsByPlanTier": [credit, None, None]},
                        {"amountsByPlanTier": [500.0, None, None]}]},
                    "planTiers": [{"tier": n, "label": label,
                                   "credit": credit if n == 1 else None}
                                  for n, label in ((1, "High"), (2, "Mid"),
                                                   (3, "Low"))]}

        same, changed = rec(900.0), rec(800.0)
        fill_tmobile_picks([same, changed], page)
        self.assertEqual([t["credit"] for t in same["planTiers"]],
                         [900.0, 700, 100])
        self.assertEqual(same["planTiers"][1]["monthly"], 8.33)
        lower = lambda r: r["tradeIn"]["generationTiers"][1]["amountsByPlanTier"]
        self.assertEqual(lower(same), [600, 500, None])
        self.assertEqual(lower(changed), [500.0, None, None])
        self.assertEqual([t["credit"] for t in changed["planTiers"]],
                         [800.0, None, None])


class ObservedPeriodTests(unittest.TestCase):
    def records(self, *promo_ids):
        payload = {"productListById": {"p1": product(
            "p1", "Samsung Galaxy Example Ultra", "Samsung", 1000.0,
            [promo(pid, "BIC", 100, 10.0, ["NSE"]) for pid in promo_ids])}}
        return verizon_records(payload, "2026-01-01")[0]

    def test_appear_disappear_reappear(self):
        history = empty_history()
        update_observed_history(history, "Verizon", self.records("promo1", "promo2"),
                                "2026-01-01")
        e1 = history["entities"]["Verizon:promo1"]
        self.assertEqual((e1["firstSeenDate"], e1["lastSeenDate"], e1["status"]),
                         ("2026-01-01", "2026-01-01", "ongoing"))
        self.assertTrue(e1["seeded"])  # present at tracking start

        update_observed_history(history, "Verizon", self.records("promo1", "promo2"),
                                "2026-01-02")
        # One empty day proves nothing, however often that day is read.
        for _ in range(2):
            update_observed_history(history, "Verizon", self.records("promo1"),
                                    "2026-01-03")
            e2 = history["entities"]["Verizon:promo2"]
            self.assertEqual((e2["status"], e2["lastSeenDate"]), ("missing", "2026-01-02"))
        # The second empty day ends it.
        update_observed_history(history, "Verizon", self.records("promo1"),
                                "2026-01-04")
        self.assertEqual((e2["status"], e2["lastSeenDate"]),
                         ("ended_observed", "2026-01-02"))
        self.assertEqual(history["entities"]["Verizon:promo1"]["lastSeenDate"],
                         "2026-01-04")

        # Day 6: promo2 reappears -> new period, old period retained.
        update_observed_history(history, "Verizon", self.records("promo1", "promo2"),
                                "2026-01-06")
        e2 = history["entities"]["Verizon:promo2"]
        self.assertEqual(e2["status"], "ongoing")
        self.assertEqual(e2["firstSeenDate"], "2026-01-06")
        self.assertEqual(len(e2["periods"]), 2)
        self.assertEqual(e2["periods"][0],
                         {"firstSeenDate": "2026-01-01", "lastSeenDate": "2026-01-02"})

    def test_offer_back_after_one_empty_day_keeps_its_period(self):
        history = empty_history()
        for day, ids in (("01", "ab"), ("02", "a"), ("03", "ab")):
            update_observed_history(history, "Verizon", self.records(*ids), f"2026-01-{day}")
        entry = history["entities"]["Verizon:b"]
        self.assertEqual((entry["status"], len(entry["periods"]), entry["firstSeenDate"]),
                         ("ongoing", 1, "2026-01-01"))
        self.assertNotIn("missingSince", entry)

    def test_failed_or_stale_run_never_ends_anything(self):
        history = empty_history()
        update_observed_history(history, "Verizon", self.records("promo1"),
                                "2026-01-01")
        update_observed_history(history, "Verizon", [], "2026-01-02",
                                collection_ok=False)
        self.assertEqual(history["entities"]["Verizon:promo1"]["status"], "ongoing")
        update_observed_history(history, "AT&T", [], "2026-01-03",
                                collection_ok=False, stale_source=True)
        self.assertEqual(history["entities"]["Verizon:promo1"]["status"], "ongoing")

    def test_offer_added_to_a_collected_day_is_ongoing(self):
        history = empty_history()
        update_observed_history(history, "Verizon", self.records("a"), "2026-01-01")
        update_observed_history(history, "Verizon", self.records("a", "b"), "2026-01-01",
                                collection_ok=False, stale_source=True)
        self.assertEqual(history["entities"]["Verizon:b"]["status"], "ongoing")

    def test_stale_seed_absent_from_first_real_run_ends(self):
        # Seeded from a preserved snapshot, gone when collection resumes,
        # back later: two periods, not one unbroken bar.
        history = empty_history()
        update_observed_history(history, "Verizon", self.records("a", "b"),
                                "2026-01-01", stale_source=True)
        for day in ("2026-01-20", "2026-01-21"):
            update_observed_history(history, "Verizon", self.records("a"), day)
        self.assertEqual(history["entities"]["Verizon:b"]["status"],
                         "unconfirmed")
        update_observed_history(history, "Verizon", self.records("a", "b"),
                                "2026-01-25")
        self.assertEqual(history["entities"]["Verizon:b"]["firstSeenDate"],
                         "2026-01-25")

    def test_id_swap_inherits_observed_period(self):
        # Same offer reissued under a new promo id (model/category/
        # credit/line actions unchanged): period must not reset.
        history = empty_history()
        update_observed_history(history, "Verizon", self.records("promo1"),
                                "2026-01-01")
        update_observed_history(history, "Verizon", self.records("promo9"),
                                "2026-01-02")
        self.assertNotIn("Verizon:promo1", history["entities"])
        entry = history["entities"]["Verizon:promo9"]
        self.assertEqual(entry["firstSeenDate"], "2026-01-01")
        self.assertEqual(entry["lastSeenDate"], "2026-01-02")
        self.assertEqual(entry["status"], "ongoing")
        self.assertEqual(entry["previousIds"], ["promo1"])
        self.assertTrue(entry["seeded"])

    def test_changed_credit_is_not_an_id_swap(self):
        history = empty_history()
        update_observed_history(history, "Verizon", self.records("promo1"),
                                "2026-01-01")
        payload = {"productListById": {"p1": product(
            "p1", "Samsung Galaxy Example Ultra", "Samsung", 1000.0,
            [promo("promo9", "BIC", 200, 22.22, ["NSE"])])}}
        update_observed_history(history, "Verizon", self.records("promo1"),
                                "2026-01-02")
        for day in ("2026-01-03", "2026-01-04"):
            update_observed_history(
                history, "Verizon", verizon_records(payload, day)[0], day)
        old = history["entities"]["Verizon:promo1"]
        self.assertEqual((old["status"], old["replacedBy"]["credits"]), ("replaced", [200]))
        self.assertEqual(
            history["entities"]["Verizon:promo9"]["firstSeenDate"],
            "2026-01-03")

    def test_new_credit_on_the_same_id_is_recorded(self):
        history = empty_history()
        for day, credit in (("2026-01-01", 100), ("2026-01-02", 200), ("2026-01-03", 200)):
            payload = {"productListById": {"p1": product(
                "p1", "Samsung Galaxy Example Ultra", "Samsung", 1000.0,
                [promo("promo1", "BIC", credit, 22.22, ["NSE"])])}}
            update_observed_history(history, "Verizon", verizon_records(payload, day)[0], day)
        self.assertEqual(history["entities"]["Verizon:promo1"]["changes"],
                         [{"date": "2026-01-02", "from": [100], "to": [200]}])

    def test_ambiguous_id_swap_never_guesses(self):
        # Two identical offers end and two identical new ids appear:
        # no unique pairing, so no period is inherited.
        history = empty_history()
        update_observed_history(
            history, "Verizon", self.records("promo1", "promo2"),
            "2026-01-01")
        # records() gives both promos the same signature; swap both ids.
        update_observed_history(
            history, "Verizon", self.records("promo8", "promo9"),
            "2026-01-02")
        for pid in ("promo8", "promo9"):
            self.assertEqual(
                history["entities"][f"Verizon:{pid}"]["firstSeenDate"],
                "2026-01-02")

    def test_already_reset_period_is_repaired(self):
        # Pre-fix state: old id ended 2026-01-02, identical offer under
        # a new id first seen 2026-01-03 with a reset period. The next
        # successful run merges the old period back.
        history = {"meta": {}, "entities": {
            "Verizon:promo1": {
                "carrier": "Verizon", "promotionId": "promo1",
                "category": "EIP", "benefitModel": "Galaxy Example Ultra",
                "headlineModel": "Galaxy Example Ultra",
                "firstSeenDate": "2026-01-01", "lastSeenDate": "2026-01-02",
                "status": "ended_observed", "seeded": True,
                "periods": [{"firstSeenDate": "2026-01-01",
                             "lastSeenDate": "2026-01-02"}]},
            "Verizon:promo9": {
                "carrier": "Verizon", "promotionId": "promo9",
                "category": "EIP", "benefitModel": "Galaxy Example Ultra",
                "headlineModel": "Galaxy Example Ultra",
                "firstSeenDate": "2026-01-03", "lastSeenDate": "2026-01-03",
                "status": "ongoing", "seeded": False,
                "periods": [{"firstSeenDate": "2026-01-03",
                             "lastSeenDate": "2026-01-03"}]},
        }}
        update_observed_history(history, "Verizon", self.records("promo9"),
                                "2026-01-04")
        self.assertNotIn("Verizon:promo1", history["entities"])
        entry = history["entities"]["Verizon:promo9"]
        self.assertEqual(entry["firstSeenDate"], "2026-01-01")
        self.assertEqual(entry["periods"], [
            {"firstSeenDate": "2026-01-01", "lastSeenDate": "2026-01-04"}])
        self.assertTrue(entry["seeded"])
        self.assertEqual(entry["previousIds"], ["promo1"])

    def test_report_shows_observed_period(self):
        history = empty_history()
        records = self.records("promo1")
        update_observed_history(history, "Verizon", records, "2026-01-01")
        attach_observed_period(records, history)
        text = render_report(records, "Verizon", "Galaxy Example Ultra",
                             "2026-01-01", "synthetic")
        self.assertIn("1/1~진행중", text)
        self.assertIn("진행중 1건", text)
        # Observed period validates against the schema too.
        env = envelope("Verizon", "2026-01-01", "synthetic", records)
        self.assertEqual(validate_envelope(env), [])
        try:
            import jsonschema
        except ImportError:
            self.skipTest("jsonschema not installed")
        schema = json.loads((ROOT / "schema" / "promotion-schema.json")
                            .read_text(encoding="utf-8"))
        jsonschema.validate(env, schema)


class TradeStepsTest(unittest.TestCase):
    TERMS = (
        "Eligibility: New and existing customers activating a new line or upgrading an existing line. "
        "Discounts: Up to $1,900 off Galaxy Z Fold8 only with activation on AT&T Premium 2.0 plan or higher "
        "and trade-in of an eligible smartphone with min. trade-in value of $290 or more. "
        "Up to $1,200 off Galaxy S26+ and Z Fold8 with activation on AT&T Premium 2.0 plan or higher "
        "(starting at $100/mo.) and trade-in of a Galaxy S22+ or higher smartphone, in any condition; or an "
        "eligible smartphone with min. trade-in value of $95 or more; (up to $1,000 off with trade-in of a "
        "Galaxy S10 or higher smartphone, in any condition; or an eligible smartphone with trade-in value of "
        "$35-$94.) Up to $1,000 off Galaxy S26+ and Z Fold8 with activation on AT&T Extra 2.0 plan and "
        "trade-in of a Galaxy S22+ or higher smartphone, in any condition; or an eligible smartphone with min. "
        "trade-in value of $95 or more; (up to $800 off with trade-in of a Galaxy S10 or higher smartphone, in "
        "any condition; or an eligible smartphone with trade-in value of $35-$94). Customers on legacy Starter "
        "plans qualify for a max of $700 off eligible devices with min. trade-in value of $35 or more. Up to "
        "$500 off eligible devices with activation on AT&T Value 2.0 plan and trade-in of a Galaxy S10 or "
        "higher smartphone, in any condition; or an eligible smartphone with min. trade-in value of $35 or "
        "more. Purchase Requirements: monthly payments of up to $55.56.")

    def rows(self, model, retail=2000.0):
        from vzw_promo_tracker.att_terms import parse_att_trade_steps, trade_step_rows
        return [(r["tivMin"], r["tivMax"], r["anyCondition"], r["amountsByPlanTier"])
                for r in trade_step_rows(parse_att_trade_steps(self.TERMS, model), retail)]

    def test_rows_keep_reduced_step_and_model_scope(self):
        self.assertEqual(self.rows("Galaxy S26+"), [
            (95, None, True, [1200.0, 1000.0, 500.0]), (35, 94, True, [1000.0, 800.0, 500.0])])
        self.assertEqual(self.rows("Galaxy Z Fold8")[0], (290, None, False, [1900.0, 1000.0, 500.0]))
        self.assertEqual(self.rows("Galaxy Z Fold8")[1], (95, 289, True, [1200.0, 1000.0, 500.0]))

    def test_named_devices_follow_their_trade_in_value(self):
        from vzw_promo_tracker.att_terms import (
            parse_att_device_lists, parse_att_trade_steps, trade_step_rows)
        lists = parse_att_device_lists(
            "Eligible Trade-in Devices: To qualify for max credit, minimum Trade-In value must be $290 or higher. "
            "Any condition does not apply to this credit: Eligible Trade-in devices with min. $290 TiV: "
            "Apple iPhone: 15 Pro Max, 16, iPhone Air Google: 10, 11 To qualify for max credit (up to $1,200), "
            "minimum Trade-In value must be $95 or above. Eligible \u201cAny condition\u201d Trade-in devices: "
            "Samsung Galaxy: S22+ 5G, S23 Eligible Trade-in devices with min. $95 TiV: Apple iPhone: 12 "
            "Other: OnePlus 12 5G, 13; OnePlus Open Next Up Anytime: Available")
        self.assertEqual(lists[290], [
            {"anyCondition": False, "maker": "iPhone", "devices": ["15 Pro Max", "16", "Air"]},
            {"anyCondition": False, "maker": "Pixel", "devices": ["10", "11"]}])
        self.assertEqual([(g["anyCondition"], g["maker"], g["devices"]) for g in lists[95]], [
            (True, "Galaxy", ["S22+ 5G", "S23"]), (False, "iPhone", ["12"]),
            (False, "기타", ["OnePlus 12 5G", "13", "OnePlus Open"])])
        rows = trade_step_rows(parse_att_trade_steps(self.TERMS, "Galaxy Z Fold8"), 2000.0, lists)
        self.assertEqual([bool(r["deviceLists"]) for r in rows], [True, True, False])

    def test_product_page_record_takes_sibling_terms(self):
        base = {"brand": "Samsung", "mechanic": "Trade-in", "tradeIn": True, "term": 36,
                "tierLadder": {"high": 0.0, "mid": None, "low": None}, "confidence": "High"}
        recs = legacy_records({"meta": {"snapshotDate": "2026-01-01"}, "promotions": [
            {**base, "id": "a", "offerId": "a", "model": "Galaxy S26+", "credit": 1200.0, "monthly": 0.0,
             "retail": 1200.0, "detailText": "New line required. Any condition."},
            {**base, "id": "b", "offerId": "b", "model": "Galaxy Z Fold8", "credit": 1900.0, "monthly": 0.0,
             "retail": 1900.0, "detailText": self.TERMS},
            {**base, "id": "c", "offerId": "c", "model": "Galaxy Z Flip8", "credit": 1.0, "monthly": 0.0,
             "retail": 1.0, "rawText": "Filter & sort Quick view A Quick view B"}]}, "AT&T")
        self.assertNotIn("c", [r["id"] for r in recs])
        plus = next(r for r in recs if r["id"] == "a")
        self.assertEqual(plus["lineActions"], ["NEW_NON_PORT", "UPG"])
        self.assertTrue(plus["tradeIn"]["anyCondition"])
        self.assertEqual(plus["tradeIn"]["generationTiers"][1]["amountsByPlanTier"], [1000.0, 800.0, 500.0])

    def test_campaign_amounts_capped_at_offer_credit(self):
        from vzw_promo_tracker.deep_promotions import normalize_trade_tiers
        rec = {"headlineCredit": 270, "planTiers": [{"credit": 270}, {"credit": 270}, {"credit": None}],
               "tradeIn": {"required": True, "anyCondition": None, "generationTiers": [
                   {"amountsByPlanTier": [1020.0, None, None]}, {"amountsByPlanTier": [150.0, None, None]}]}}
        normalize_trade_tiers([rec])
        self.assertEqual([g["amountsByPlanTier"] for g in rec["tradeIn"]["generationTiers"]],
                         [[270, 270, None], [150.0, None, None]])


class TMobileFlip8Test(unittest.TestCase):
    def test_flip8_eip_follows_the_fold8_offer(self):
        from vzw_promo_tracker.deep_promotions import add_tmobile_flip8
        def rec(model, category, credits, retail):
            return {"headlineModel": model, "category": category, "retail": retail,
                    "termMonths": 36, "eligibilityNotes": [], "legacy": {"picksRequired": 3},
                    "planTiers": [{"credit": c, "monthly": 0} for c in credits]}
        page = {"observed": "2026-12-31", "offers": {
            "Galaxy Z Flip8": {"EIP": {"3": 1200, "2": 1000, "1": 600}}}}
        flip = rec("Galaxy Z Flip8", "T/I", [1199.99, 1000, 300], 1199.99)
        records = [rec("Galaxy Z Fold8", "EIP", [1200.0, 1000, 600], 1899.99), flip]
        self.assertEqual(add_tmobile_flip8(records, page), 1)
        self.assertEqual([(t["credit"], t["monthly"]) for t in records[-1]["planTiers"]],
                         [(1199.99, 0.0), (1000, 5.56), (600, 16.67)])
        self.assertEqual(add_tmobile_flip8(records, page), 0)
        moved = [rec("Galaxy Z Fold8", "EIP", [1000.0, 800, 600], 1899.99), flip]
        self.assertEqual(add_tmobile_flip8(moved, page), 0)


if __name__ == "__main__":
    unittest.main()
