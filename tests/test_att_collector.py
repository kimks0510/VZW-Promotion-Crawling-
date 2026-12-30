import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError

from vzw_promo_tracker import att_collector
from vzw_promo_tracker.att_collector import apply_detail_terms, collect_att, fetch_html, parse_card_text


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


if __name__ == "__main__":
    unittest.main()
