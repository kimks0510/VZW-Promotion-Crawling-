import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect_canada as cc  # noqa: E402

BELL = """
<h3 class="small-title">Samsung Galaxy S26 Ultra</h3>
<p>$ 0 down</p><p>$ 25 24 monthly payments</p>
<p>Requires an eligible 2-year rate plan starting at $90.00/mo.
At the end of the 2-year term, pay $960.00 (0% APR) or return your phone.</p>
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
    def test_bell_cards_flex_buyout_separate(self):
        cards = cc.parse_bell_cards(BELL)
        self.assertEqual(len(cards), 2)
        ultra = cards[0]
        self.assertEqual(ultra["currency"], "CAD")
        self.assertEqual(ultra["returnProgram"]["monthly"], 25.0)
        self.assertEqual(ultra["returnProgram"]["termMonths"], 24)
        self.assertEqual(ultra["returnProgram"]["buyout"], 960.0)
        self.assertEqual(cards[1]["returnProgram"]["monthly"], 37.46)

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


if __name__ == "__main__":
    unittest.main()
