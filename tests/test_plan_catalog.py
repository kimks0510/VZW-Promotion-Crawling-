import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from vzw_promo_tracker.plan_economics import load_catalog, tier_economics
from collect_plan_catalog import SOURCES, confirm_tmobile, extract_prices, update_catalog

def test_catalog_seed_complete():
    cat = load_catalog()
    for carrier in ("Verizon", "T-Mobile", "AT&T"):
        plans = cat["carriers"][carrier]["plans"]
        assert len(plans) >= 4
        assert all(p["differentiator"] for p in plans)
    vzw = {p["name"]: p["monthlyPrice"] for p in cat["carriers"]["Verizon"]["plans"]}
    assert vzw["Unlimited Ultimate"] == 95 and vzw["Simplicity Plan"] == 45

def test_economics_net_delta():
    cat = load_catalog()
    rec = {"carrier": "Verizon", "termMonths": 36, "retail": 1399.99,
           "planTiers": [
               {"label": "High", "planNames": ["Unlimited Ultimate"], "credit": 1200, "monthly": 5.55},
               {"label": "Low", "planNames": ["Unlimited Welcome"], "credit": 840, "monthly": 15.55}]}
    rows = tier_economics(rec, cat)
    assert rows[0]["totalMonthly"] == 100.55
    assert rows[0]["vsLow"]["planDeltaTerm"] == 1080
    assert rows[0]["vsLow"]["creditGain"] == 360
    assert rows[0]["vsLow"]["netDeltaTerm"] == 720

def test_economics_unknown_stays_null():
    rows = tier_economics({"carrier": "Verizon", "termMonths": None,
        "planTiers": [{"label": "High", "planNames": ["Nope"], "credit": None, "monthly": None}]},
        load_catalog())
    assert rows[0]["totalMonthly"] is None and rows[0]["vsLow"] is None

def test_price_extract_and_anomaly_guard():
    html = "<p>Unlimited Ultimate: 1 line $95/line Unlimited Plus: 1 line $80/line</p>"
    prices = extract_prices(html, {"vzw-ultimate": r"Unlimited Ultimate:\s*1 line \$(\d+)"})
    assert prices == {"vzw-ultimate": 95}
    cat = {"carriers": {"AT&T": {"plans": [{"id": "att-elite", "name": "Elite", "monthlyPrice": 110}]}}}
    cat, changes = update_catalog(cat, {"AT&T": {"att-elite": 5}}, "2026-12-20")
    assert changes == [] and cat["carriers"]["AT&T"]["plans"][0]["monthlyPrice"] == 110
    assert cat["carriers"]["AT&T"]["stale"] is True and "checkedDate" not in cat["carriers"]["AT&T"]  # a misread is not a check
    cat, changes = update_catalog(cat, {"AT&T": {"att-elite": 110}}, "2026-12-20")
    assert cat["carriers"]["AT&T"]["checkedDate"] == "2026-12-20" and "stale" not in cat["carriers"]["AT&T"]
    cat, changes = update_catalog(cat, {"AT&T": None}, "2026-12-21")
    assert cat["carriers"]["AT&T"]["stale"] is True

def test_att_card_price():
    card = ('"heading":"AT&T Elite 2.0\\u003csup class=\\"sm\\"\\u003eSM\\u003c/sup\\u003e","size":"md"},"planCardPriceDetails":['
            '{"additionalPrice":"when you get 1 line","disableQuantitySelector":false,"linePrice":"110","priceTerm":"/mo."},'
            '{"additionalPrice":"when you get 2 lines","linePrice":"100"}]')
    patterns = SOURCES["AT&T"][1]
    assert extract_prices("Elite 2.0. Plan price after $5 per month bill credit" + card, patterns) == {"att-elite": 110}

def test_tmobile_prices_from_offer_terms():
    plans = [{"id": f"tmo-{n}", "monthlyPrice": p} for n, p in
             (("loaded", 95), ("more", 75), ("standard", 55), ("saver", 45), ("legacy", None))]
    def terms(*prices):
        return "service ($100/mo. plan w/AutoPay) " + " ".join(
            f"subject to Pick rules. Qualifying credit,\n service (${p}+/mo. plan w/AutoPay; plus taxes)" for p in prices)
    assert confirm_tmobile(terms(95, 55, 75, 45, 55), plans) == {
        "tmo-loaded": 95, "tmo-more": 75, "tmo-standard": 55, "tmo-saver": 45}
    assert confirm_tmobile(terms(100, 95, 75, 55, 45), plans) == {}  # a new price appeared
    assert confirm_tmobile(terms(95, 75, 55), plans) == {}  # one is no longer named
    assert confirm_tmobile("", plans) == {}

def test_stage_for_workflow_commit():
    # Regression: unstaged plan-catalog.json broke the workflow commit
    # step's git pull --rebase (exit 128), discarding the day's collection.
    import os
    from unittest import mock
    import collect_plan_catalog as cpc
    with mock.patch.dict(os.environ, {}, clear=True), \
         mock.patch.object(cpc.subprocess, "run") as run:
        cpc.stage_for_workflow_commit()
        run.assert_not_called()  # local run: no staging
    with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), \
         mock.patch.object(cpc.subprocess, "run") as run:
        cpc.stage_for_workflow_commit()
        args = run.call_args[0][0]
        assert args[:2] == ["git", "add"]
        assert "public/data/plan-catalog.json" in args
        assert "public/downloads/deep-promotions/plan-catalog.json" in args

def test_economics_bundle_variant_retail():
    # Bundle entity: record retail null, variant carries retail/credit.
    # MRC must compute, not stay 미확인 (Verizon Z Fold8 Ultra case).
    cat = load_catalog()
    rec = {"carrier": "Verizon", "termMonths": 36, "retail": None,
           "planTiers": [
               {"label": "High", "planNames": ["Unlimited Ultimate"], "credit": 1200, "monthly": None},
               {"label": "Low", "planNames": ["Unlimited Welcome"], "credit": None, "monthly": None}]}
    variant = {"model": "Galaxy Z Fold8 Ultra", "credit": 1200, "monthly": 24.99, "retail": 2099.99}
    rows = tier_economics(rec, cat, variant=variant)
    assert rows[0]["deviceMonthly"] == 25.0
    assert rows[0]["totalMonthly"] == 120.0
    assert rows[1]["creditTotal"] == 1200  # variant credit fallback

def load_tests(loader, tests, pattern):
    """`unittest discover` (the workflow's runner) does not see plain functions."""
    import unittest
    return unittest.TestSuite(unittest.FunctionTestCase(f) for n, f in sorted(globals().items()) if n.startswith("test_"))
