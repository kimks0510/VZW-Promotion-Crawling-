"""Daily plan-catalog crawl: verify 1-line AutoPay prices on official
plan pages, record changes, preserve previous catalog on any failure.

Benefits/differentiators are maintained in the catalog JSON (verified
live, dated in meta); this crawler re-checks the volatile part -- plan
names present + headline 1-line prices -- and appends to `changes`
when a price moves. A page that blocks or changes layout never wipes
the catalog: that carrier keeps its previous values with stale=true.
Failure-isolated; hooked from update_history.py like deep collection.
"""
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"
MIRROR = ROOT / "public" / "downloads" / "deep-promotions"
CATALOG = DATA / "plan-catalog.json"
UA = "VZW-Promotion-Crawling plan catalog check (public pages only)"

# carrier -> (page, {plan id: [price regexes near plan name]})
SOURCES = {
    "Verizon": ("https://www.verizon.com/plans/unlimited/myplan", {
        "vzw-ultimate": r"Unlimited Ultimate:\s*1 line \$(\d+)",
        "vzw-plus": r"Unlimited Plus:\s*1 line \$(\d+)",
        "vzw-welcome": r"Unlimited Welcome:\s*1 line \$(\d+)",
    }),
    "T-Mobile": ("https://www.t-mobile.com/cell-phone-plans", {
        "tmo-loaded": r"T-Mix Loaded[^$]{0,160}\$(\d+)",
        "tmo-more": r"T-Mix More[^$]{0,160}\$(\d+)",
        "tmo-standard": r"T-Mix Standard[^$]{0,160}\$(\d+)",
        "tmo-saver": r"T-Mix Saver[^$]{0,160}\$(\d+)",
    }),
    "AT&T": ("https://www.att.com/plans/unlimited-data-plans/", {
        "att-elite": r"Elite 2\.0[^$]{0,160}\$(\d+)",
        "att-premium": r"Premium 2\.0[^$]{0,160}\$(\d+)",
        "att-extra": r"Extra 2\.0[^$]{0,160}\$(\d+)",
        "att-value": r"Value 2\.0[^$]{0,160}\$(\d+)",
    }),
}


def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")


def extract_prices(html, patterns):
    text = re.sub(r"<[^>]+>", " ", html)
    text = re.sub(r"\s+", " ", text)
    out = {}
    for plan_id, pattern in patterns.items():
        m = re.search(pattern, text, re.I)
        if m:
            out[plan_id] = int(m.group(1))
    return out


def update_catalog(catalog, fetched, date):
    """fetched: carrier -> {plan_id: price} or None on failure.
    Returns (catalog, changes). Pure; unit-tested offline."""
    changes = []
    for carrier, prices in fetched.items():
        entry = catalog.setdefault("carriers", {}).setdefault(carrier, {})
        if not prices:
            entry["stale"] = True
            continue
        entry.pop("stale", None)
        entry["checkedDate"] = date
        for plan in entry.get("plans", []):
            new = prices.get(plan["id"])
            # Sanity guard: a >$15 jump is a parse anomaly (fee/multi-line
            # price grabbed), not a plan repricing -- preserve + flag.
            if (new is not None and plan.get("monthlyPrice") is not None
                    and abs(new - plan["monthlyPrice"]) > 15):
                entry["parseAnomaly"] = {plan["id"]: new}
                continue
            if new is not None and plan.get("monthlyPrice") not in (None, new):
                changes.append({"date": date, "carrier": carrier,
                                "plan": plan["name"],
                                "field": "monthlyPrice",
                                "from": plan["monthlyPrice"], "to": new})
                plan["monthlyPrice"] = new
    if changes:
        catalog.setdefault("changes", []).extend(changes)
    catalog.setdefault("meta", {})["lastCheckedDate"] = date
    return catalog, changes


def main():
    date = datetime.now(timezone.utc).date().isoformat()
    # The workflow commit step adds public/downloads/ wholesale but its
    # explicit public/data list predates plan-catalog.json, so the mirror
    # is the copy that persists across runs; prefer it over the seed.
    source = MIRROR / "plan-catalog.json"
    if not source.exists():
        source = CATALOG
    if not source.exists():
        print("plan catalog seed missing; skipping")
        return 0
    catalog = json.loads(source.read_text(encoding="utf-8"))
    fetched = {}
    for carrier, (url, patterns) in SOURCES.items():
        try:
            status, html = fetch(url)
            prices = extract_prices(html, patterns) if status == 200 else {}
            digest = hashlib.sha256(html.encode()).hexdigest()[:12]
            print(f"{carrier}: HTTP {status} sha {digest} prices {prices}")
            fetched[carrier] = prices or None
        except Exception as exc:  # preserve previous, never wipe
            print(f"{carrier}: plan page FAILED ({exc}); preserving catalog")
            fetched[carrier] = None
    catalog, changes = update_catalog(catalog, fetched, date)
    CATALOG.write_text(json.dumps(catalog, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    MIRROR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(CATALOG, MIRROR / "plan-catalog.json")
    stage_for_workflow_commit()
    print(f"plan catalog checked {date}; changes: {changes or 'none'}")
    return 0


def stage_for_workflow_commit() -> None:
    """Stage both catalog copies when running in GitHub Actions.

    The workflow commit step's explicit `git add public/data/...` list
    predates plan-catalog.json and the GitHub App cannot edit
    .github/workflows/*, so the data copy was left as an unstaged
    tracked change and the step's `git pull --rebase` died with
    "cannot pull with rebase: You have unstaged changes" (exit 128),
    discarding the whole day's collection. Staging here puts the data
    copy into the bot commit and leaves the tree clean for the rebase.
    Failure-isolated: a staging failure only logs, never kills the job.
    """
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        subprocess.run(
            ["git", "add", str(CATALOG.relative_to(ROOT)),
             str((MIRROR / "plan-catalog.json").relative_to(ROOT))],
            cwd=ROOT, check=True, capture_output=True, text=True)
        print("plan catalog staged for workflow commit")
    except Exception as exc:
        print(f"plan catalog staging FAILED ({exc}); continuing.")


if __name__ == "__main__":
    sys.exit(main())
