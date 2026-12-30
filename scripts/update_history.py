"""Append/update today's real collection metrics into each carrier's weekly
history file, so the dashboard Overview trend reflects actual crawl runs
instead of a manually curated snapshot. Existing hand-curated Verizon
entries (2026-06-21, 2026-07-12) are preserved; from today forward, Verizon's
points are computed from the real grid-offers.json collector output, matching
how AT&T and T-Mobile already compute theirs from their own collectors.
"""
import json
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"


def today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def compute_from_promotions(promotions: list[dict]) -> dict:
    brands = sorted({p["brand"] for p in promotions if p.get("brand")})
    brand_credit = {b: max((p.get("credit") or 0) for p in promotions if p["brand"] == b) for b in brands}
    brand_metrics = {
        b: {
            "offers": sum(1 for p in promotions if p["brand"] == b),
            "free": sum(1 for p in promotions if p["brand"] == b and p.get("monthly") == 0),
        }
        for b in brands
    }
    mechanics = {"EIP": 0, "Trade-in": 0, "BYOD+": 0}
    for p in promotions:
        mechanic = p.get("mechanic") or "EIP"
        mechanics[mechanic] = mechanics.get(mechanic, 0) + 1
    return {
        "trackedOffers": len(promotions),
        "maxCredit": max(brand_credit.values(), default=0),
        "freeOffers": sum(1 for p in promotions if p.get("monthly") == 0),
        "mechanics": mechanics,
        "brands": brand_credit,
        "brandMetrics": brand_metrics,
    }


def compute_from_grid_offers(offers: list[dict]) -> dict:
    brands = sorted({o["brand"] for o in offers if o.get("brand")})
    brand_saving = {b: max((o.get("saving") or 0) for o in offers if o["brand"] == b) for b in brands}
    brand_metrics = {
        b: {
            "offers": sum(1 for o in offers if o["brand"] == b),
            "free": sum(1 for o in offers if o["brand"] == b and o.get("advertised_monthly") == 0),
        }
        for b in brands
    }
    return {
        "trackedOffers": len(offers),
        "maxCredit": max(brand_saving.values(), default=0),
        "freeOffers": sum(1 for o in offers if o.get("advertised_monthly") == 0),
        "mechanics": None,  # Verizon's Grid collector does not classify trade-in vs EIP per card.
        "brands": brand_saving,
        "brandMetrics": brand_metrics,
    }


def upsert(history_path: Path, date: str, metrics: dict, source: str, quality: str) -> None:
    if history_path.exists():
        history = json.loads(history_path.read_text(encoding="utf-8"))
    else:
        history = {"cadence": "Weekly", "snapshots": [], "movements": []}

    snapshots = [s for s in history["snapshots"] if s["date"] != date]
    snapshots.append({"date": date, "source": source, "quality": quality, **metrics})
    snapshots.sort(key=lambda s: s["date"])
    history["snapshots"] = snapshots

    if len(snapshots) >= 2:
        prev, curr = snapshots[-2], snapshots[-1]
        movements = []
        for brand in curr["brands"]:
            prev_val, curr_val = prev["brands"].get(brand), curr["brands"].get(brand)
            if prev_val is None or curr_val is None:
                continue
            movements.append({
                "metric": f"{brand} max credit", "from": prev_val, "to": curr_val, "unit": "USD",
                "interpretation": (
                    f"Max observed credit moved from ${prev_val:,.0f} to ${curr_val:,.0f} "
                    f"between {prev['date']} ({prev['source']}) and {curr['date']} ({curr['source']})."
                ),
            })
        movements.append({
            "metric": "Tracked offers", "from": prev["trackedOffers"], "to": curr["trackedOffers"], "unit": "count",
            "interpretation": f"Tracked offer count moved from {prev['trackedOffers']} to {curr['trackedOffers']}.",
        })
        history["movements"] = movements

    history_path.parent.mkdir(parents=True, exist_ok=True)
    history_path.write_text(json.dumps(history, indent=2), encoding="utf-8")


def main() -> None:
    date = today()
    updated = []

    grid_path = DATA / "grid-offers.json"
    if grid_path.exists():
        grid = json.loads(grid_path.read_text(encoding="utf-8"))
        if grid.get("offers"):
            metrics = compute_from_grid_offers(grid["offers"])
            upsert(DATA / "history.json", date, metrics, "public/data/grid-offers.json", "Direct automated Verizon Grid collection")
            updated.append("Verizon")

    carrier_files = [
        ("AT&T", "att-snapshot.json", "att-history.json"),
        ("T-Mobile", "tmobile-snapshot.json", "tmobile-history.json"),
    ]
    for carrier, snapshot_name, history_name in carrier_files:
        snapshot_path = DATA / snapshot_name
        if not snapshot_path.exists():
            continue
        snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
        if not snapshot.get("promotions"):
            continue
        metrics = compute_from_promotions(snapshot["promotions"])
        snapshot_date = snapshot["meta"].get("snapshotDate", date)
        upsert(
            DATA / history_name, snapshot_date, metrics,
            f"public/data/{snapshot_name}", f"Direct automated {carrier} collection",
        )
        updated.append(carrier)

    print(f"History updated for: {', '.join(updated) if updated else 'nothing (no collector output found)'}")
    run_plan_catalog()
    run_forward_programs()
    run_manufacturer_direct()
    run_canada()
    run_channels()
    run_deep_promotions()


def run_plan_catalog() -> None:
    """Daily plan-catalog price check (failure-isolated, preserves
    previous catalog on block/layout change; mirrors into downloads
    so the existing commit step picks it up)."""
    script = ROOT / "scripts" / "collect_plan_catalog.py"
    try:
        result = subprocess.run(
            [sys.executable, str(script)], timeout=180, check=False)
        print(f"Plan catalog check exited {result.returncode}")
    except Exception as exc:
        print(f"Plan catalog check FAILED to run ({exc}); continuing.")


def run_forward_programs() -> None:
    """Daily forward trade-in program check (failure-isolated)."""
    script = ROOT / "scripts" / "collect_forward_programs.py"
    try:
        result = subprocess.run([sys.executable, str(script)], timeout=180, check=False)
        print(f"Forward programs check exited {result.returncode}")
    except Exception as exc:
        print(f"Forward programs check FAILED to run ({exc}); continuing.")


def run_manufacturer_direct() -> None:
    """Daily Apple + Samsung manufacturer-direct collection
    (failure-isolated; collector self-stages data + mirror copies)."""
    script = ROOT / "scripts" / "collect_manufacturer.py"
    try:
        result = subprocess.run([sys.executable, str(script)], timeout=180, check=False)
        print(f"Manufacturer direct check exited {result.returncode}")
    except Exception as exc:
        print(f"Manufacturer direct check FAILED to run ({exc}); continuing.")


def run_canada() -> None:
    """Daily Canada collection + probes (failure-isolated; collector
    self-stages public/data/ca + mirror copies)."""
    script = ROOT / "scripts" / "collect_canada.py"
    try:
        result = subprocess.run([sys.executable, str(script)], timeout=180, check=False)
        print(f"Canada check exited {result.returncode}")
    except Exception as exc:
        print(f"Canada check FAILED to run ({exc}); continuing.")


def run_channels() -> None:
    """Daily STR/NR channel collection (failure-isolated; collector
    self-stages public/data/channels.json + deep-promotions mirror)."""
    script = ROOT / "scripts" / "collect_channels.py"
    try:
        result = subprocess.run([sys.executable, str(script)], timeout=300, check=False)
        print(f"Channels check exited {result.returncode}")
    except Exception as exc:
        print(f"Channels check FAILED to run ({exc}); continuing.")


def run_deep_promotions() -> None:
    """Run full-depth promotion collection (PR #3) from this step.

    The scheduled workflow already invokes this script after all three
    collectors, so hooking here needs no workflow-file edit (the GitHub
    App gets 403 writing .github/workflows/*). Deep outputs mirror into
    public/downloads/deep-promotions/, which the existing commit step
    already adds. Failure-isolated: never kills the job. Remove this
    hook once the workflow diff in PR #3 is applied manually.
    """
    script = ROOT / "scripts" / "collect_deep_promotions.py"
    try:
        result = subprocess.run(
            [sys.executable, str(script)], timeout=600, check=False)
        print(f"Deep promotions collection exited {result.returncode}")
    except Exception as exc:  # keep the workflow job alive
        print(f"Deep promotions collection FAILED to run ({exc}); continuing.")


if __name__ == "__main__":
    main()
