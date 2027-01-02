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

# The 1-line price on AT&T's plan card, which follows the plan name in page data.
ATT_CARD = (r' 2\.0[^{}]{0,80}"size":"md"\},"planCardPriceDetails":\['
            r'\{"additionalPrice":"when you get 1 line"[^{}]*?"linePrice":"(\d+)"')

# carrier -> (page, {plan id: [price regexes near plan name]})
SOURCES = {
    "Verizon": ("https://www.verizon.com/plans/unlimited/myplan", {
        "vzw-ultimate": r"Unlimited Ultimate:\s*1 line \$(\d+)",
        "vzw-plus": r"Unlimited Plus:\s*1 line \$(\d+)",
        "vzw-welcome": r"Unlimited Welcome:\s*1 line \$(\d+)",
    }),
    "AT&T": ("https://www.att.com/plans/unlimited-data-plans/", {
        **{f"att-{name.lower()}": name + ATT_CARD
           for name in ("Elite", "Premium", "Extra", "Value")},
    }),
}


# T-Mobile's plan page refuses automated requests. Its official offer terms,
# which the daily T-Mobile collection reads anyway, state the plan price each
# offer needs; "subject to Pick rules" marks the terms of today's T-Mix plans.
TMOBILE_TERMS = "https://www.t-mobile.com/offers/promotional-offer-details"
TMOBILE_PLANS = ("tmo-loaded", "tmo-more", "tmo-standard", "tmo-saver")
TMIX_PRICE = re.compile(
    r"Pick rules\..{0,140}?service \(\$(\d+)\+?/mo\. plan w/AutoPay")


def confirm_tmobile(text, plans):
    """Catalog prices of the four T-Mix plans, only when the terms name exactly
    those prices. Any other set means a price moved: nothing is confirmed."""
    known = {p["id"]: p["monthlyPrice"] for p in plans if p["id"] in TMOBILE_PLANS}
    found = {int(n) for n in TMIX_PRICE.findall(re.sub(r"\s+", " ", text))}
    print(f"T-Mobile: prices in offer terms {sorted(found)}, catalog {sorted(known.values())}")
    return known if len(known) == 4 and found == set(known.values()) else {}


def fetch_tmobile_terms():
    from playwright.sync_api import sync_playwright
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        try:
            page = browser.new_context(locale="en-US").new_page()
            page.goto(TMOBILE_TERMS, wait_until="domcontentloaded", timeout=60000)
            page.wait_for_timeout(4000)
            return page.evaluate("document.body.textContent")
        finally:
            browser.close()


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
        entry.pop("parseAnomaly", None)
        for plan in entry.get("plans", []):
            new = prices.get(plan["id"])
            # Sanity guard: a >$15 jump is a parse anomaly (fee/multi-line
            # price grabbed), not a plan repricing -- preserve + flag.
            if (new is not None and plan.get("monthlyPrice") is not None
                    and abs(new - plan["monthlyPrice"]) > 15):
                entry.setdefault("parseAnomaly", {})[plan["id"]] = new
                entry["stale"] = True
                continue
            if new is not None and plan.get("monthlyPrice") not in (None, new):
                changes.append({"date": date, "carrier": carrier,
                                "plan": plan["name"],
                                "field": "monthlyPrice",
                                "from": plan["monthlyPrice"], "to": new})
                plan["monthlyPrice"] = new
        if not entry.get("stale"):
            entry["checkedDate"] = date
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
    # A later run of the day asks only the carriers not confirmed yet.
    done = {name for name, entry in catalog.get("carriers", {}).items()
            if entry.get("checkedDate") == date and not entry.get("stale")}
    for carrier, (url, patterns) in SOURCES.items():
        if carrier in done:
            continue
        try:
            status, html = fetch(url)
            prices = extract_prices(html, patterns) if status == 200 else {}
            digest = hashlib.sha256(html.encode()).hexdigest()[:12]
            print(f"{carrier}: HTTP {status} sha {digest} prices {prices}")
            # Confirmed only when every plan was read.
            fetched[carrier] = prices if len(prices) == len(patterns) else None
        except Exception as exc:  # preserve previous, never wipe
            print(f"{carrier}: plan page FAILED ({exc}); preserving catalog")
            fetched[carrier] = None
    if "T-Mobile" not in done:
        try:
            fetched["T-Mobile"] = confirm_tmobile(
                fetch_tmobile_terms(), catalog["carriers"]["T-Mobile"]["plans"]) or None
        except Exception as exc:
            print(f"T-Mobile: offer terms FAILED ({exc}); preserving catalog")
            fetched["T-Mobile"] = None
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
            ["git", "add", CATALOG.relative_to(ROOT).as_posix(),
             (MIRROR / "plan-catalog.json").relative_to(ROOT).as_posix()],
            cwd=ROOT, check=True, capture_output=True, text=True)
        print("plan catalog staged for workflow commit")
    except Exception as exc:
        print(f"plan catalog staging FAILED ({exc}); continuing.")


if __name__ == "__main__":
    sys.exit(main())
