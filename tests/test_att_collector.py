import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from vzw_promo_tracker import att_collector
from vzw_promo_tracker.att_collector import (
    apply_detail_terms, clean_model_name, collect_att, fetch_html, parse_brand_page,
    parse_card_text, parse_json_ld_products, parse_pdp_offer,
)


class AttCollectorTests(unittest.TestCase):
    def test_trade_in_card(self):
        offer = parse_card_text(
            "Apple iPhone 17 Pro Price was $30.56 per month, now As low as $0.00 per month "
            "with eligible trade-in. Req's elig. unlimited & trade-in. Price after 36 mo. credits. See offer details",
            "Apple", "https://www.att.com/buy/phones/browse/apple/",
        )
        self.assertEqual(offer["monthly"], 0)
        self.assertEqual(offer["mechanic"], "Trade-in")
        self.assertEqual(offer["credit"], 1100.16)

    def test_no_trade_card(self):
        offer = parse_card_text(
            "New lines only. No trade-in Samsung Galaxy S26 Price was $25.00 per month, now $4.99 per month "
            "Req's new line and eligible unlimited service. See offer details",
            "Samsung", "https://www.att.com/buy/phones/browse/samsung/",
        )
        self.assertEqual(offer["mechanic"], "EIP")
        self.assertEqual(offer["lineAction"], "New line")

    def test_detail_terms_map_current_att_plan_tiers(self):
        offer = parse_card_text(
            "Google Pixel 10 Pro Price was $29.17 per month, now $0.00 per month "
            "with eligible trade-in. See offer details",
            "Google", "https://www.att.com/buy/phones/browse/google/",
        )
        apply_detail_terms(
            offer,
            "New customers must activate and maintain AT&T Extra 2.0 or higher. "
            "Customers on AT&T Value 2.0 plan are eligible for max credit of up to $500. "
            "Any Pixel smartphone, any year, in any condition, with minimum Trade-In value of $35.",
        )
        self.assertEqual(offer["tierLadder"]["high"], 0)
        self.assertEqual(offer["tierLadder"]["mid"], 0)
        self.assertEqual(offer["tierLadder"]["low"], 15.28)
        self.assertEqual(offer["internalShorthand"], "free / free / $15.28")
        self.assertEqual(offer["tiv"], "$35")
        self.assertTrue(offer["anyCondition"])

    def test_three_distinct_credits_map_to_three_tiers(self):
        offer = parse_card_text(
            "Samsung Galaxy Z Fold8 Ultra Price was $58.33 per month, now $5.55 per month "
            "with eligible trade-in. See offer details",
            "Samsung", "https://www.att.com/buy/phones/browse/samsung/",
        )
        apply_detail_terms(
            offer,
            "Up to $1,900 off Galaxy Z Fold8 Ultra with activation on AT&T Premium 2.0 plan or higher "
            "and trade-in an eligible smartphone. Up to $1,000 off Galaxy Z Fold8 Ultra with activation "
            "on AT&T Extra 2.0 plan or higher and trade-in an eligible smartphone. Up to $500 off Galaxy "
            "Z Fold8 Ultra with activation on AT&T Value 2.0 plan or higher and trade-in an eligible "
            "smartphone.",
        )
        # Each tier keeps its own stated credit rather than all collapsing to
        # the card's advertised (Premium-tier) price.
        self.assertEqual(offer["tierLadder"]["high"], round((offer["retail"] - 1900) / 36, 2))
        self.assertEqual(offer["tierLadder"]["mid"], round((offer["retail"] - 1000) / 36, 2))
        self.assertEqual(offer["tierLadder"]["low"], round((offer["retail"] - 500) / 36, 2))

    def test_explicit_any_condition_exclusion_is_not_ac(self):
        offer = parse_card_text(
            "Google Pixel 10 Pro XL Price was $34.72 per month, now $0.00 per month "
            "with eligible trade-in. See offer details",
            "Google", "https://www.att.com/buy/phones/browse/google/",
        )
        offer["credit"] = 1250
        apply_detail_terms(
            offer,
            "Any year, in any condition does not apply to this $1,250 credit. "
            "A minimum trade-in value of $200 is required.",
        )
        self.assertFalse(offer["anyCondition"])
        self.assertEqual(offer["tiv"], "$200")

    def test_fetch_html_returns_none_on_403(self):
        error = HTTPError("https://www.att.com/", 403, "Forbidden", hdrs=None, fp=None)
        with patch.object(att_collector, "urlopen", side_effect=error) as mock_open, \
                patch.object(att_collector.time, "sleep", lambda seconds: None):
            self.assertIsNone(fetch_html("https://www.att.com/buy/phones/browse/apple/"))
        # The mock must actually be reached: AttFetcher previously captured
        # the original urlopen as a default argument, so this test made
        # real network calls and only passed when live AT&T returned 403.
        self.assertTrue(mock_open.called)

    def test_collect_att_preserves_previous_snapshot_on_403(self):
        previous = {"meta": {"carrier": "AT&T", "snapshotDate": "2026-11-01"},
                    "promotions": [{"id": "att-existing", "brand": "Apple",
                                    "observed": "2026-11-01"}],
                    "plans": [], "targets": []}
        error = HTTPError("https://www.att.com/", 403, "Forbidden", hdrs=None, fp=None)

        def opener(request, timeout=None):
            raise error

        fetcher = att_collector.AttFetcher(
            opener=opener, sleep=lambda seconds: None, spacing=0)
        with tempfile.TemporaryDirectory() as tmp:
            output_path = Path(tmp) / "att-snapshot.json"
            output_path.write_text(json.dumps(previous), encoding="utf-8")
            result = collect_att(output_path, Path(tmp) / "evidence",
                                 fetcher=fetcher)
            # Preserved offers keep their own snapshot date; stamping
            # today would present stale data as current downstream.
            self.assertEqual(result["meta"]["snapshotDate"], "2026-11-01")
            self.assertEqual(result["promotions"], previous["promotions"])
            self.assertEqual(result["preservedBrands"], ["Apple"])
            written = json.loads(output_path.read_text(encoding="utf-8"))
            self.assertEqual(written["meta"]["snapshotDate"], "2026-11-01")

    def test_tier_sentences_without_or_higher(self):
        # Real 2026-12-19 terms wording: Extra/Value sentences omit
        # "or higher"; dropping them left Mid/Low unmatched.
        offer = parse_card_text(
            "Samsung Galaxy S26 Ultra Price was $38.89 per month, now $5.56 per month "
            "with eligible trade-in. See offer details",
            "Samsung", "https://www.att.com/buy/phones/browse/samsung/",
        )
        apply_detail_terms(
            offer,
            "Up to $1,200 off Galaxy S26 Ultra with activation on AT&T Premium 2.0 plan or higher. "
            "Up to $1,000 off Galaxy S26 Ultra with activation on AT&T Extra 2.0 plan (starting at $80/mo.). "
            "Up to $500 off eligible devices with activation on AT&T Value 2.0 plan (starting at $60/mo.).",
        )
        self.assertEqual(offer["tierLadder"]["mid"], round((offer["retail"] - 1000) / 36, 2))
        self.assertEqual(offer["tierLadder"]["low"], round((offer["retail"] - 500) / 36, 2))

    def test_sibling_sentences_do_not_leak_and_value_without_att_prefix(self):
        # Synthetic copy of the 2026-12-19/20 AT&T terms shapes: a
        # Fold-only Premium tier, a Flip-inclusive lower Premium
        # tier, and a Value sentence with no "AT&T" prefix.
        offer = parse_card_text(
            "Samsung Galaxy Z Fold8 Price was $52.78 per month, now $0.00 per month "
            "with eligible trade-in. See offer details",
            "Samsung", "https://www.att.com/buy/phones/browse/samsung/",
        )
        apply_detail_terms(
            offer,
            "Up to $1,900 off Galaxy Z Fold8 and Z Fold8 Ultra only with activation "
            "on AT&T Premium 2.0 plan or higher and trade-in of an eligible smartphone "
            "with min. trade-in value of $290 or more. "
            "Up to $1,200 off Galaxy Z Flip8, Z Fold8 and Z Fold8 Ultra with activation "
            "on AT&T Premium 2.0 plan or higher and trade-in of a Galaxy S22+ or higher "
            "smartphone, in any condition. "
            "Up to $1,000 off Galaxy Z Flip8, Z Fold8, and Z Fold8 Ultra with activation "
            "on AT&T Extra 2.0 plan and trade-in of a Galaxy S22+ or higher smartphone. "
            "Max credit of up to $500 off all eligible devices with activation on "
            "Value 2.0 plan and trade-in of an eligible smartphone.",
        )
        # Fold keeps its own $1,900 Premium credit (exact, capped),
        # Extra/Value fill from the shared sentences.
        self.assertEqual(offer["tierCredits"]["high"], 1900.0)
        self.assertEqual(offer["tierCredits"]["mid"], 1000.0)
        self.assertEqual(offer["tierCredits"]["low"], 500.0)
        self.assertEqual(offer["tierLadder"]["low"],
                         round((offer["retail"] - 500) / 36, 2))

    def test_eligible_unlimited_floor_kept_as_plan_matching(self):
        offer = parse_card_text(
            "Apple iPhone 18 Pro Price was $33.34 per month, now $0.00 per month "
            "with eligible trade-in. See offer details",
            "Apple", "https://www.att.com/buy/phones/browse/apple/",
        )
        apply_detail_terms(
            offer,
            "Plan Limitations: This offer requires a new line with an eligible "
            "postpaid unlimited voice & data plan starting at $60/mo. before "
            "discounts for single line of AT&T Value 2.0 plan.",
        )
        self.assertIn("Value 2.0", offer["plan"])
        # Single advertised price + Value 2.0 floor and no per-tier
        # split anywhere in the terms: the same monthly applies at
        # Low and every tier above it, not 미확인.
        self.assertEqual(offer["tierLadder"]["low"], offer["monthly"])
        self.assertEqual(offer["tierLadder"]["mid"], offer["monthly"])
        self.assertEqual(offer["tierLadder"]["high"], offer["monthly"])

    def test_razr_floor_and_bare_value_sentences(self):
        # razr ultra terms shape: $80/mo floor (Extra price point)
        # for the headline credit, bare Value sentence for Low.
        offer = parse_card_text(
            "Motorola razr ultra - 2025 Price was $36.67 per month, now As low as "
            "$0.00 per month with eligible trade-in. See offer details",
            "Motorola", "https://www.att.com/buy/phones/browse/motorola/",
        )
        apply_detail_terms(
            offer,
            "Get this phone up to $1320 off with eligible trade-in and new line "
            "of service or add a line on existing Unlimited Plan (min. $80/mo. "
            "before discount) (OR up to $500 off with eligible trade-in and new "
            "line of service on Value 2.0 Plan).",
        )
        self.assertEqual(offer["tierCredits"]["mid"], 1320.0)
        self.assertEqual(offer["tierCredits"]["high"], 1320.0)
        self.assertEqual(offer["tierCredits"]["low"], 500.0)

    def test_plain_price_card_a_series(self):
        # A-series cards state no "Price was ... now" pair; requiring it
        # dropped every A model from the Samsung brand page.
        offer = parse_card_text(
            "Samsung Galaxy A36 5G $5.99 per month Retail price starting "
            "at: $399.99 See offer details No trade-in required. New line.",
            "Samsung", "https://www.att.com/buy/phones/browse/samsung/",
        )
        self.assertEqual(offer["model"], "Galaxy A36 5G")
        self.assertEqual(offer["monthly"], 5.99)
        self.assertEqual(offer["retail"], 399.99)
        self.assertEqual(offer["mechanic"], "EIP")

    def test_price_is_not_swallowed_into_model_name(self):
        # 2026-12-30 snapshot carried "Pixel 10 Price is" and
        # "moto g stylus - 2025 Price is" as model names.
        for text, brand, model in [
            ("Google Pixel 10 Price is $0.00 per month Retail price "
             "starting at: $799.99 See offer details", "Google", "Pixel 10"),
            ("Motorola moto g stylus - 2025 Price is $5.99 per month "
             "Retail price starting at: $399.99 See offer details",
             "Motorola", "moto g stylus - 2025"),
        ]:
            offer = parse_card_text(
                text, brand, "https://www.att.com/buy/phones/browse/x/")
            self.assertEqual(offer["model"], model)

    def test_sentence_tails_not_swallowed_into_model_name(self):
        # 2026-12-30 deep records carried "Galaxy A57 5G for",
        # "iPhone 17e 256GB for", "Galaxy Z Flip8 is built for easy
        # content capture" and "iPhone with AT" as model names.
        for text, brand, model in [
            ("Samsung Galaxy A57 5G for $0.00 per month Retail price "
             "starting at: $549.99 See offer details", "Samsung",
             "Galaxy A57 5G"),
            ("Apple iPhone 17e 256GB for $0.00 per month Retail price "
             "starting at: $699.99 See offer details", "Apple",
             "iPhone 17e"),
            ("Samsung Galaxy Z Flip8 is built for easy content capture "
             "$0.00 per month Retail price starting at: $1,199.99 "
             "See offer details", "Samsung", "Galaxy Z Flip8"),
        ]:
            offer = parse_card_text(
                text, brand, "https://www.att.com/buy/phones/browse/x/")
            self.assertEqual(offer["model"], model)
        self.assertEqual(clean_model_name("iPhone with AT&T"), "iPhone")

    def test_json_ld_catalogue_discovers_grid_missing_models(self):
        html = """<html><head><script type="application/ld+json">
        {"@type":"ItemList","itemListElement":[
          {"item":{"name":"Samsung Galaxy S26 Ultra",
                   "url":"https://www.att.com/buy/phones/samsung-galaxy-s26-ultra.html",
                   "offers":{"price":38.89}}},
          {"item":{"name":"Samsung Galaxy A37 5G",
                   "url":"https://www.att.com/buy/phones/samsung-galaxy-a37-5g.html",
                   "offers":{"price":13.62}}},
          {"item":{"name":"Samsung Galaxy A17 5G",
                   "url":"https://www.att.com/buy/phones/samsung-galaxy-a17-5g.html",
                   "offers":{"price":7.5}}}]}
        </script></head><body></body></html>"""
        products = parse_json_ld_products(html)
        self.assertEqual([p["name"] for p in products],
                         ["Samsung Galaxy S26 Ultra",
                          "Samsung Galaxy A37 5G",
                          "Samsung Galaxy A17 5G"])
        self.assertEqual(products[1]["price"], 13.62)

    def test_pdp_was_now_offer(self):
        html = """<html><head><title>Samsung Galaxy A37 5G | AT&T</title>
        <script type="application/ld+json">
        {"@type":"Product","name":"Samsung Galaxy A37 5G"}</script></head>
        <body>Was $13.62 per month.. Now $2.99. per month.
        Retail price: $489.99 Requires new line &amp; eligible plan.
        Price after credits over 36 mos.</body></html>"""
        offer = parse_pdp_offer(
            html, "Samsung",
            "https://www.att.com/buy/phones/samsung-galaxy-a37-5g.html",
            "Galaxy A37 5G")
        self.assertEqual(offer["model"], "Galaxy A37 5G")
        self.assertEqual(offer["monthly"], 2.99)
        self.assertEqual(offer["retail"], 489.99)
        self.assertEqual(offer["mechanic"], "EIP")
        self.assertEqual(offer["lineAction"], "New line")

    def test_pdp_model_survives_truncated_price_window(self):
        # Filler places the next "iPhone Air" mention across the 400-char cut.
        head = "Was $30.56 per month.. Now $0.00. per month. Retail price: $1099.99 "
        for pad in range(300, 400):
            html = (f"<html><body>Apple iPhone Air {head}{'x' * pad} "
                    "iPhone Air more</body></html>")
            offer = parse_pdp_offer(html, "Apple", "https://www.att.com/x", "iPhone Air")
            self.assertEqual(offer["model"], "iPhone Air")

    def test_pdp_as_low_as_trade_in_price(self):
        html = ("<html><body>Samsung Galaxy S26+ Was $33.34 per month. As low as. "
                "Now $0.00. per month. with eligible trade-in. "
                "Retail price: $1199.99</body></html>")
        offer = parse_pdp_offer(html, "Samsung", "https://www.att.com/x", "Galaxy S26+")
        self.assertEqual((offer["monthly"], offer["credit"]), (0, 1199.99))

    def test_pdp_get_for_offer_and_discontinued(self):
        html = """<html><head><title>Samsung Galaxy A17 5G | AT&T</title>
        </head><body>Get Samsung Galaxy A17 5G for $0/mo.
        Req's new line &amp; elig. unlimited svc. Price after credits
        over 36 mos. Full retail price $269.99</body></html>"""
        offer = parse_pdp_offer(
            html, "Samsung",
            "https://www.att.com/buy/phones/samsung-galaxy-a17-5g.html",
            "Galaxy A17 5G")
        self.assertEqual(offer["monthly"], 0)
        self.assertEqual(offer["retail"], 269.99)
        self.assertEqual(offer["credit"], 269.99)
        gone = parse_pdp_offer(
            "<html><body>Galaxy A36 5G This device is no longer "
            "available.</body></html>", "Samsung",
            "https://www.att.com/buy/phones/samsung-galaxy-a36-5g.html",
            "Galaxy A36 5G")
        self.assertIsNone(gone)

    def test_collect_att_supplements_a_series_from_pdp(self):
        grid = """<html><head><script type="application/ld+json">
        {"@type":"ItemList","itemListElement":[
          {"item":{"name":"Samsung Galaxy A37 5G",
                   "url":"https://www.att.com/buy/phones/samsung-galaxy-a37-5g.html",
                   "offers":{"price":13.62}}}]}
        </script></head><body><div>Samsung Galaxy S26 Ultra
        Price was $38.89 per month, now As low as $5.56 per month
        with eligible trade-in. See offer details</div></body></html>"""
        pdp = """<html><head><title>Samsung Galaxy A37 5G</title></head>
        <body>Was $13.62 per month.. Now $2.99. per month.
        Retail price: $489.99 Requires new line &amp; eligible plan.
        </body></html>"""
        pages = {
            "https://www.att.com/buy/phones/browse/samsung/": grid,
            "https://www.att.com/buy/phones/samsung-galaxy-a37-5g.html": pdp,
        }

        class Response:
            status = 200

            def __init__(self, body):
                self.body = body

            def read(self):
                return self.body.encode()

            def __enter__(self):
                return self

            def __exit__(self, *args):
                return False

        def opener(request, timeout=None):
            body = pages.get(request.full_url)
            if body is None:
                raise HTTPError(request.full_url, 403, "Forbidden",
                                hdrs=None, fp=None)
            return Response(body)

        fetcher = att_collector.AttFetcher(
            opener=opener, sleep=lambda seconds: None, spacing=0)
        with tempfile.TemporaryDirectory() as tmp, \
                patch.object(att_collector, "capture_brand_evidence",
                             lambda offers, out: None):
            result = collect_att(Path(tmp) / "att-snapshot.json",
                                 Path(tmp) / "evidence", fetcher=fetcher)
        models = {p["model"] for p in result["promotions"]}
        self.assertIn("Galaxy A37 5G", models)
        supplement = {s["model"]: s["result"]
                      for s in result["pdpSupplement"]}
        self.assertEqual(supplement["Galaxy A37 5G"], "collected")
        # A36 seed was probed and its failure recorded, not silent.
        self.assertIn("Galaxy A36 5G", supplement)
        self.assertIn("Samsung Galaxy A37 5G",
                      result["catalogModels"]["Samsung"])



class DealEndDateTest(unittest.TestCase):
    def test_only_the_deal_that_states_a_date_gets_it(self):
        ends = att_collector.parse_deal_end_dates(
            "Get the new Samsung Galaxy Z Fold8 for $0 Learn how to get this offer "
            "with eligible trade-in. Req. trade-in. Shop now "
            "Get the new iPhone 18 Pro for $0 Learn how to get this offer with "
            "iPhone trade-in. Any condition. Ends 1/7/27. Shop now")
        self.assertEqual(ends, {("iphone 18 pro", True): "2027-01-07"})


class KeepMissingTest(unittest.TestCase):
    def test_offer_goes_only_after_a_second_day_without_it(self):
        keep = att_collector.keep_missing
        edge = {"brand": "Samsung", "model": "Galaxy S25 Edge", "observed": "2027-01-01"}
        key = ("Samsung", "galaxy s25 edge")
        first = keep([edge], set(), set(), "2027-01-02")
        self.assertEqual(first, [{**edge, "missingSince": "2027-01-02"}])
        self.assertEqual(keep(first, set(), set(), "2027-01-02"), first)
        self.assertEqual(keep(first, set(), set(), "2027-01-03"), [])
        # An unreadable page is no evidence; a phone with an offer today is replaced.
        self.assertEqual(keep([edge], set(), {key}, "2027-01-02"), [edge])
        self.assertEqual(keep(first, {key}, set(), "2027-01-02"), [])
        self.assertEqual(keep([{**edge, "statedEndDate": "2027-01-01"}],
                              set(), set(), "2027-01-02"), [])

    def test_missing_offer_is_neither_extended_nor_ended(self):
        from vzw_promo_tracker.deep_promotions import update_observed_history
        rec = {"carrier": "AT&T", "category": "EIP", "headlineModel": "Phone",
               "benefitModel": "Phone", "lineActions": ["NEW_NON_PORT"],
               "planTiers": [], "legacy": {"promotionId": "p"}, "id": "att-p"}
        history = update_observed_history({}, "AT&T", [rec], "2027-01-01")
        update_observed_history(history, "AT&T", [{**rec, "missingSince": "2027-01-02"}],
                                "2027-01-02")
        entry, = history["entities"].values()
        self.assertEqual((entry["status"], entry["lastSeenDate"]), ("ongoing", "2027-01-01"))
        update_observed_history(history, "AT&T", [], "2027-01-03")
        self.assertEqual((entry["status"], entry["lastSeenDate"]),
                         ("unconfirmed", "2027-01-01"))  # read on one day only


class CarryDetailTermsTest(unittest.TestCase):
    def test_error_dialog_keeps_last_good_terms(self):
        from vzw_promo_tracker.att_collector import carry_detail_terms
        base = {"offerId": "x", "model": "Galaxy S26", "credit": 1000.08, "monthly": 0.0,
                "retail": 1000.08, "term": 36, "plan": "", "observed": "2026-12-30"}
        good = {**base, "tierLadder": {"low": None, "mid": None, "high": 0.0}, "detailText": "Legal details. Trade-in any year, any condition."}
        bad = {**base, "tierLadder": {"low": None, "mid": None, "high": 0.0}, "observed": "2026-12-31",
               "detailText": "Something isn't working We can't show you this offer right now."}
        self.assertEqual(carry_detail_terms([bad], [good]), 1)
        self.assertEqual(bad["detailText"], good["detailText"])
        self.assertEqual(bad["detailTextObserved"], "2026-12-30")
        changed = {**base, "credit": 800.0, "tierLadder": {"low": None, "mid": None, "high": 0.0}, "detailText": ""}
        self.assertEqual(carry_detail_terms([changed], [good]), 0)

    def test_regional_upgrade_terms_yield_to_national_terms(self):
        from vzw_promo_tracker.att_collector import prefer_national_terms
        from vzw_promo_tracker.deep_promotions import _legacy_line_actions

        def pair(national_credit="1,200", names="iPhone 18 Pro and iPhone 18 Pro Max"):
            tail = (" with activation on AT&T Premium 2.0 plan or higher and"
                    " trade-in of an iPhone 14 or higher.")
            return [
                {"brand": "Apple", "model": "iPhone 18 Pro", "detailText":
                 "Eligibility: Existing customers upgrading an existing line."
                 " Available in select locations. Discounts: Up to $1,200 off"
                 " iPhone 18 Pro" + tail},
                {"brand": "Apple", "model": "iPhone 18 Pro Max", "detailText":
                 "Eligibility: New and existing customers activating a new line"
                 " or upgrading an existing line. Discounts: Up to"
                 f" ${national_credit} off {names}" + tail}]

        offers = pair()
        self.assertEqual(_legacy_line_actions(offers[0])[0], ["UPG"])
        self.assertEqual(prefer_national_terms(offers), 1)
        self.assertEqual(_legacy_line_actions(offers[0])[0], ["NEW_NON_PORT", "UPG"])
        self.assertIn("select locations", offers[0]["regionalTerms"])
        # Different credit, or national terms that omit this model: keep as is.
        self.assertEqual(prefer_national_terms(pair(national_credit="1,000")), 0)
        self.assertEqual(prefer_national_terms(pair(names="iPhone 18 Pro Max")), 0)


if __name__ == "__main__":
    unittest.main()
