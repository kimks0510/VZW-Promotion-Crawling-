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
                         [[1020, 840.0, 300.0], [840.0, 660.0, 150.0]])

    def test_earlier_date_goes_only_when_apple_states_every_amount_today(self):
        offers = [o for o in self.offers if o["lines"] == ["UPG"]]
        same, other = record([1020, 840, 300]), record([1020, 840, 420])
        unlisted = record([1020, 840, 300], model="Galaxy S26")
        new_line = record([1020, 840, 300], lines=("UPG", "NEW_PORT"))
        for rec in (same, other, unlisted, new_line):
            rec["carriedFrom"] = "2026-12-30"
            terms.apply([rec], "Verizon", offers, "2026-12-31")
        self.assertNotIn("carriedFrom", same)
        for rec in (other, unlisted, new_line):
            self.assertEqual(rec["carriedFrom"], "2026-12-30")

    def test_different_amount_never_overwrites_the_carrier(self):
        records = [record([1200, None, None])]
        terms.apply(records, "Verizon", [o for o in self.offers if o["lines"] == ["UPG"]], "2026-12-31")
        self.assertEqual([t["credit"] for t in records[0]["planTiers"]], [1200, None, None])
        self.assertEqual(records[1]["headlineCredit"], 1020.0)
        self.assertEqual(records[1]["source"]["url"], terms.URL)

    def upgrade(self, model, credits, promo, campaign, devices=("Apple iPhone 16",)):
        rec = record(credits, model=model)
        rec["tradeIn"]["generationTiers"][0]["eligibleDevices"] = list(devices)
        rec["legacy"].update(promotionId=promo, campaignIds=[campaign])
        return rec

    def test_lower_plans_come_from_terms_then_promotion_then_campaign(self):
        pro = self.upgrade("Apple iPhone 18 Pro", [1200, None, None], "p1", "c1")
        old_pro = self.upgrade("Apple iPhone 17 Pro Max", [1200, None, None], "p1", "c1")
        pixel = self.upgrade("Google Pixel 11", [900, 720, 420], "p2", "c2")
        pixel_pro = self.upgrade("Google Pixel 11 Pro", [1020, None, None], "p3", "c2")
        records = [pro, old_pro, pixel, pixel_pro]
        for _ in range(2):  # a second day reads the same, never its own output
            terms.apply(records, "Verizon", terms.parse(PAGE), "2026-12-31")
            for rec, amounts in ((pro, [1200, 840, 300]), (old_pro, [1200, 840, 300]),
                                 (pixel, [900, 720, 420]), (pixel_pro, [1020, 720, 420])):
                self.assertEqual([t["credit"] for t in rec["planTiers"]], amounts)
        self.assertEqual(pixel_pro["legacy"]["estimatedFrom"], "Pixel 11")
        self.assertNotIn("estimatedFrom", old_pro["legacy"])

    def test_older_phone_offer_gets_the_second_amount(self):
        rec = self.upgrade("Apple iPhone 18 Pro", [1020, None, None], "p1", "c1",
                           ["Apple iPhone 12"])
        terms.apply([rec], "Verizon", terms.parse(PAGE), "2026-12-31")
        self.assertEqual([t["credit"] for t in rec["planTiers"]], [1020, 660.0, 150.0])
        self.assertEqual(len(rec["tradeIn"]["generationTiers"]), 1)


    def test_flip8_follows_the_live_fold8_offer(self):
        def fold8(rows):
            return {"id": "f", "brand": "Samsung", "headlineModel": "Galaxy Z Fold8", "category": "T/I",
                    "lineActions": ["UPG"], "termMonths": 36, "retail": 1899.99, "legacy": {},
                    "planTiers": [{"label": x, "credit": v} for x, v in zip(("High", "Mid", "Low"), rows[0])],
                    "tradeIn": {"generationTiers": [{"amountsByPlanTier": r} for r in rows]}}
        records = [fold8(terms.FLIP8_ROWS["upg"])]
        self.assertEqual(terms.add_flip8(records, "2027-01-02"), 1)
        flip = records[1]
        self.assertEqual(flip["headlineModel"], "Galaxy Z Flip8")
        self.assertEqual([t["credit"] for t in flip["planTiers"]], [1020, 720, 420])
        self.assertAlmostEqual(flip["headlineMonthly"], 5.0)
        self.assertEqual(terms.add_flip8(records, "2027-01-02"), 0)
        changed = [fold8([[900.0, 720.0, 420.0], [510.0, 360.0, 210.0]])]
        self.assertEqual(terms.add_flip8(changed, "2027-01-02"), 0)

    def test_unread_apple_page_keeps_the_last_apple_offers(self):
        import json, sys, tempfile
        from pathlib import Path
        sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
        import collect_deep_promotions as deep
        with tempfile.TemporaryDirectory() as folder:
            last = Path(folder) / "att.json"
            last.write_text(json.dumps({"promotions": [
                {"id": "apple-store-x", "observedDate": "2027-01-01"},
                {"id": "att-y", "observedDate": "2027-01-01"}]}), encoding="utf-8")
            saved, deep._apple_offers = deep._apple_offers, []
            try:
                for date, kept in (("2027-01-02", ["apple-store-x"]), ("2027-01-06", [])):
                    records = []
                    deep.apply_apple_terms(records, "AT&T", date, last)
                    self.assertEqual([r["id"] for r in records], kept)
            finally:
                deep._apple_offers = saved


if __name__ == "__main__":
    unittest.main()
