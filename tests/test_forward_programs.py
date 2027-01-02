import json, os, sys
from pathlib import Path
from unittest import mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import collect_forward_programs as cfp
from collect_forward_programs import extract_fees, update_dataset

ROOT = Path(__file__).resolve().parents[1]

def test_seed_complete():
    data = json.loads((ROOT / "public/data/forward-programs.json").read_text())
    mirror = json.loads((ROOT / "public/downloads/deep-promotions/forward-programs.json").read_text())
    assert data == mirror
    for carrier in ("Verizon", "T-Mobile", "AT&T", "Apple"):
        assert data["carriers"][carrier]["programs"]
    vzw = {p["id"]: p for p in data["carriers"]["Verizon"]["programs"]}
    assert vzw["vzw-early-upgrade"]["galaxyIncluded"] is False
    assert vzw["vzw-flex-upgrade"]["monthlyFee"] == 10
    assert vzw["vzw-flex-upgrade"]["paidPercent"] == 33

def test_extract_and_stale_and_anomaly():
    fees = extract_fees("<p>Next Up Anytime for $10/mo</p>",
                        {"att-next-up-anytime": r"Next Up Anytime[^$]{0,200}\$(\d+)"})
    assert fees["att-next-up-anytime"] == 10
    data = {"carriers": {"AT&T": {"programs": [{"id": "att-next-up-anytime", "name": "Next Up Anytime", "monthlyFee": 10}]}}}
    data, changes = update_dataset(data, {"AT&T": {"att-next-up-anytime": 99}}, "2026-12-21")
    assert changes == [] and data["carriers"]["AT&T"]["programs"][0]["monthlyFee"] == 10
    data, _ = update_dataset(data, {"AT&T": None}, "2026-12-22")
    assert data["carriers"]["AT&T"]["stale"] is True

def test_stage_for_workflow_commit():
    with mock.patch.dict(os.environ, {}, clear=True), mock.patch.object(cfp.subprocess, "run") as run:
        cfp.stage_for_workflow_commit(); run.assert_not_called()
    with mock.patch.dict(os.environ, {"GITHUB_ACTIONS": "true"}), mock.patch.object(cfp.subprocess, "run") as run:
        cfp.stage_for_workflow_commit()
        args = run.call_args[0][0]
        assert args[:2] == ["git", "add"]
        assert "public/data/forward-programs.json" in args
        assert "public/downloads/deep-promotions/forward-programs.json" in args


def load_tests(loader, tests, pattern):
    """`unittest discover` (the workflow's runner) does not see plain functions."""
    import unittest
    return unittest.TestSuite(unittest.FunctionTestCase(f) for n, f in sorted(globals().items()) if n.startswith("test_"))
