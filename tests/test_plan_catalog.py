import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from vzw_promo_tracker.plan_economics import load_catalog, tier_economics
from collect_plan_catalog import extract_prices, update_catalog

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
    cat, changes = update_catalog(cat, {"AT&T": None}, "2026-12-21")
    assert cat["carriers"]["AT&T"]["stale"] is True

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
