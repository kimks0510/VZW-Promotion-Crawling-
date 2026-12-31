import unittest

from vzw_promo_tracker import apple_carrier_terms as terms

PAGE = """
AT&T iPhone 18 Pro Special Deal: Monthly price. Customers upgrading and buying an (i) iPhone 18 Pro 256 GB
will get $1019.36 in bill credits, (ii) an iPhone 18 Pro 512 GB and get $1003.36 in bill credits. Customers
activating a new line and buying an (i) iPhone 18 Pro 256 GB will get $1199 in bill credits.
Verizon iPhone 18 Pro and iPhone Air Special Deal: Existing customers: Customers on an Unlimited Ultimate plan
(min. $95/mo) receive: $1020 or $840 credit (based upon the model) with purchase of an iPhone 18 Pro. Customers
on an Unlimited Plus plan receive $840 or $660 credit (based upon the model) with purchase of an iPhone 18 Pro.
Customers on an Unlimited Welcome plan receive $300 credit (based upon the model) with purchase of an iPhone 18
Pro or iPhone Air. New or Add-a-Line customers: none.
Verizon iPhone 18 Pro and iPhone 18 Pro Max No Trade-in Required Deal: Customers on an Unlimited Ultimate plan,
Customers on an Unlimited Plus plan or Unlimited Welcome plan receive $1200 (respective) credit with purchase
of an iPhone 18 Pro; $1200, $840 or $660 (respectively) credit with purchase of an iPhone 18 Pro Max. Must be
adding a new line and porting in a phone number.
"""


def record(credits, category="T/I", lines=("UPG",), model="Apple iPhone 18 Pro"):
    return {"id": "x", "carrier": "Verizon", "headlineModel": model, "category": category,
            "lineActions": list(lines), "retail": 1199.99, "termMonths": 36,
            "headlineCredit": credits[0], "eligibilityNotes": [], "unknownFields": [],
            "planTiers": [{"label": label, "credit": c, "monthly": None}
                          for label, c in zip(("High", "Mid", "Low"), credits)],
            "tradeIn": {"required": True, "generationTiers": [
                {"label": "Tier1", "amountsByPlanTier": list(credits)}]},
            "legacy": {"tierStatus": {}}}


class AppleCarrierTermsTest(unittest.TestCase):
    def setUp(self):
        self.offers = terms.parse(PAGE)
        self.by = {(o["carrier"], o["model"], o["category"], o["lines"][0]): o["rows"]
                   for o in self.offers}

    def test_reads_every_plan_and_line_type(self):
        self.assertEqual(self.by[("AT&T", "iPhone 18 Pro", "EIP", "UPG")], [[1019.36] * 3])
        self.assertEqual(self.by[("AT&T", "iPhone 18 Pro", "EIP", "NEW_NON_PORT")], [[1199.0] * 3])
        self.assertEqual(self.by[("Verizon", "iPhone 18 Pro", "T/I", "UPG")],
                         [[1020.0, 840.0, 300.0], [840.0, 660.0, None]])
        self.assertEqual(self.by[("Verizon", "iPhone Air", "T/I", "UPG")], [[None, None, 300.0]])
        self.assertEqual(self.by[("Verizon", "iPhone 18 Pro", "EIP", "AAL_PORT")], [[1200.0] * 3])
        self.assertEqual(self.by[("Verizon", "iPhone 18 Pro Max", "EIP", "AAL_PORT")],
                         [[1200.0, 840.0, 660.0]])

    def test_agreeing_record_gets_only_its_blanks(self):
        rec = record([1020, None, None])
        terms.apply([rec], "Verizon", [o for o in self.offers if o["lines"] == ["UPG"]], "2026-12-31")
        self.assertEqual([t["credit"] for t in rec["planTiers"]], [1020, 840.0, 300.0])
        self.assertEqual([g["amountsByPlanTier"] for g in rec["tradeIn"]["generationTiers"]],
                         [[1020, 840.0, 300.0], [840.0, 660.0, None]])

    def test_different_amount_never_overwrites_the_carrier(self):
        records = [record([1200, None, None])]
        terms.apply(records, "Verizon", [o for o in self.offers if o["lines"] == ["UPG"]], "2026-12-31")
        self.assertEqual([t["credit"] for t in records[0]["planTiers"]], [1200, None, None])
        self.assertEqual(records[1]["headlineCredit"], 1020.0)
        self.assertEqual(records[1]["source"]["url"], terms.URL)


if __name__ == "__main__":
    unittest.main()
