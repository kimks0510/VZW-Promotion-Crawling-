"""Daily forward trade-in (early upgrade) program check.

Verified program terms live in forward-programs.json (dated in meta);
this crawler re-checks official pages for program presence + headline
monthly fee, records changes, preserves previous data on block/layout
change (stale=true). Mirror-first read + self-stage both copies, same
lessons as collect_plan_catalog.py (PR #15 rebase failure).
"""
import hashlib, json, os, re, shutil, subprocess, sys, urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"
MIRROR = ROOT / "public" / "downloads" / "deep-promotions"
DATASET = DATA / "forward-programs.json"
UA = "VZW-Promotion-Crawling forward program check (public pages only)"

SOURCES = {
    "Verizon": ("https://www.verizon.com/support/pro-plus-early-upgrade-faqs/", {
        "vzw-flex-upgrade": r"Flex Upgrade[^$]{0,200}\$(\d+)",
    }),
    "T-Mobile": ("https://www.t-mobile.com/support/plans-features/early-upgrade-plus-and-premium", {
        "tmo-early-upgrade-plus-premium": r"Early Upgrade Plus[^$]{0,200}\$(\d+)",
    }),
    "AT&T": ("https://www.att.com/plans/next-up-anytime/", {
        "att-next-up-anytime": r"Next Up Anytime[^$]{0,200}\$(\d+)",
    }),
    "Apple": ("https://www.apple.com/shop/apple-upgrade", {}),
}

def fetch(url):
    req = urllib.request.Request(url, headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.status, resp.read().decode("utf-8", "replace")

def extract_fees(html, patterns):
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html))
    out = {}
    for pid, pattern in patterns.items():
        m = re.search(pattern, text, re.I)
        if m:
            out[pid] = int(m.group(1))
    # Presence signal even when fee pattern misses.
    if text.strip():
        out["_present"] = True
    return out

def update_dataset(dataset, fetched, date):
    changes = []
    for carrier, fees in fetched.items():
        entry = dataset.setdefault("carriers", {}).setdefault(carrier, {})
        if not fees:
            entry["stale"] = True
            continue
        entry.pop("stale", None)
        entry["checkedDate"] = date
        for prog in entry.get("programs", []):
            new = fees.get(prog["id"])
            if new is None:
                continue
            old = prog.get("monthlyFee")
            if old is not None and abs(new - old) > 10:
                entry["parseAnomaly"] = {prog["id"]: new}
                continue
            if old not in (None, new):
                changes.append({"date": date, "carrier": carrier,
                                "program": prog["name"], "field": "monthlyFee",
                                "from": old, "to": new})
                prog["monthlyFee"] = new
    if changes:
        dataset.setdefault("changes", []).extend(changes)
    dataset.setdefault("meta", {})["lastCheckedDate"] = date
    return dataset, changes

def stage_for_workflow_commit():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        subprocess.run(["git", "add", DATASET.relative_to(ROOT).as_posix(),
                        (MIRROR / "forward-programs.json").relative_to(ROOT).as_posix()],
                       cwd=ROOT, check=True, capture_output=True, text=True)
        print("forward programs staged for workflow commit")
    except Exception as exc:
        print(f"forward programs staging FAILED ({exc}); continuing.")

def main():
    date = datetime.now(timezone.utc).date().isoformat()
    source = MIRROR / "forward-programs.json"
    if not source.exists():
        source = DATASET
    if not source.exists():
        print("forward programs seed missing; skipping")
        return 0
    dataset = json.loads(source.read_text(encoding="utf-8"))
    fetched = {}
    for carrier, (url, patterns) in SOURCES.items():
        try:
            status, html = fetch(url)
            fees = extract_fees(html, patterns) if status == 200 else {}
            print(f"{carrier}: HTTP {status} sha {hashlib.sha256(html.encode()).hexdigest()[:12]} fees {fees}")
            fetched[carrier] = fees or None
        except Exception as exc:
            print(f"{carrier}: forward page FAILED ({exc}); preserving dataset")
            fetched[carrier] = None
    dataset, changes = update_dataset(dataset, fetched, date)
    DATASET.write_text(json.dumps(dataset, ensure_ascii=False, indent=1), encoding="utf-8")
    MIRROR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DATASET, MIRROR / "forward-programs.json")
    stage_for_workflow_commit()
    print(f"forward programs checked {date}; changes: {changes or 'none'}")
    return 0

if __name__ == "__main__":
    sys.exit(main())
