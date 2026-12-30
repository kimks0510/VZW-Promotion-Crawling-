"""Daily manufacturer direct-channel check: Apple collection + Samsung probe.

Apple (apple.com) public pages are collected: buy page JSON-LD product
prices, Trade In per-model value table (kept as a dated history so TIV
becomes a time series), financing note, and carrier-offers footnote
excerpts for cross-checking carrier collection. Three GETs per day.

Samsung (samsung.com/us) returned 403 from the Muse VM egress in the
2026-12-30 prototype. This collector only probes the runner egress:
one GET per route, status code recorded, body never parsed, no bypass.
If the probe starts returning 200, a real Samsung collector can follow.

Failure isolation mirrors collect_forward_programs.py: mirror-first
read, previous Apple section preserved with stale=true on block/layout
change (its own observedDate kept, never re-stamped), both copies
self-staged so the workflow commit step picks them up (the GitHub App
cannot write .github/workflows/*). Wired via update_history.py hook.
"""
import html as html_lib
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"
MIRROR = ROOT / "public" / "downloads" / "deep-promotions"
DATASET = DATA / "manufacturer-direct.json"
UA = "VZW-Promotion-Crawling manufacturer direct check (public pages only)"

APPLE_ROUTES = {
    "buy": "https://www.apple.com/shop/buy-iphone/iphone-18-pro",
    "tradeIn": "https://www.apple.com/shop/trade-in",
    "carrierOffers": "https://www.apple.com/shop/buy-iphone/carrier-offers",
}
SAMSUNG_PROBE_ROUTES = {
    "buy": "https://www.samsung.com/us/smartphones/galaxy-s26-ultra/buy/",
    "tradeIn": "https://www.samsung.com/us/trade-in/",
}
SPACING_SECONDS = 2.0


def fetch(url, timeout=30):
    """One GET. Returns (status, body); status None on transport error."""
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                "Accept-Language": "en-US"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(3_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception:
        return None, ""


def _text(fragment):
    stripped = re.sub(r"<(script|style).*?</\1>", " ", fragment, flags=re.S | re.I)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    return re.sub(r"\s+", " ", html_lib.unescape(stripped)).strip()


def parse_products(buy_html):
    """JSON-LD Product entries: model + AggregateOffer low/high price."""
    products = []
    for match in re.finditer(
            r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>',
            buy_html, re.S | re.I):
        try:
            payload = json.loads(match.group(1))
        except Exception:
            continue
        if not isinstance(payload, dict) or payload.get("@type") != "Product":
            continue
        offers = payload.get("offers") or []
        if isinstance(offers, dict):
            offers = [offers]
        low = high = None
        for offer in offers:
            if isinstance(offer, dict):
                low = offer.get("lowPrice", low)
                high = offer.get("highPrice", high)
        if payload.get("name") and low is not None:
            products.append({"model": payload["name"], "listPriceFrom": low,
                             "listPriceTo": high})
    return products


def parse_trade_in_table(trade_html):
    """Per-model 'Up to $X' rows from every Trade In values table."""
    rows = []
    for table in re.finditer(r"<table.*?</table>", trade_html, re.S | re.I):
        caption_match = re.search(r"<caption[^>]*>(.*?)</caption>",
                                  table.group(0), re.S | re.I)
        category = _text(caption_match.group(1)) if caption_match else None
        for row in re.finditer(r"<tr[^>]*>(.*?)</tr>", table.group(0), re.S | re.I):
            cells = [_text(cell) for cell in
                     re.findall(r"<t[dh][^>]*>(.*?)</t[dh]>", row.group(1), re.S | re.I)]
            if len(cells) < 2:
                continue
            amount = re.search(r"Up to \$([0-9,]+)", cells[1])
            if not amount or not cells[0] or cells[0].lower() == "your device":
                continue
            rows.append({"device": cells[0],
                         "maxCredit": int(amount.group(1).replace(",", "")),
                         "category": category})
    return rows


def parse_financing(buy_html):
    text = _text(buy_html)
    note = None
    # The range sentence lives in JSON-LD/meta, so search raw HTML too.
    match = re.search(r"Get \$([0-9,]+)[–-]\$([0-9,]+) off", buy_html)
    trade_range = None
    if match:
        trade_range = {"min": int(match.group(1).replace(",", "")),
                       "max": int(match.group(2).replace(",", ""))}
    if "0% APR" in text:
        note = "Apple Card Monthly Installments (ACMI) 0% APR"
    return {"aprNote": note, "tradeInRange": trade_range}


def parse_carrier_offers(carrier_html, limit=12):
    """Footnote deal excerpts mentioning bill credits, for cross-checks."""
    text = _text(carrier_html)
    excerpts = []
    seen = set()
    for match in re.finditer(r"[^.]*up to \$[0-9,]+ in (?:bill )?credits[^.]*\.",
                             text, re.I):
        excerpt = match.group(0).strip()
        if excerpt in seen:
            continue
        seen.add(excerpt)
        excerpts.append(excerpt[:600])
        if len(excerpts) >= limit:
            break
    credits = [int(c.replace(",", "")) for c in
               re.findall(r"up to \$([0-9,]+) in (?:bill )?credits", text, re.I)]
    return {"maxCredit": max(credits) if credits else None, "excerpts": excerpts}


def collect_apple(date, fetcher=fetch, sleep=time.sleep):
    """Returns the Apple manufacturer record, or None if unusable."""
    pages = {}
    for name, url in APPLE_ROUTES.items():
        status, body = fetcher(url)
        print(f"Apple {name}: HTTP {status} bytes {len(body)}")
        pages[name] = body if status == 200 else ""
        sleep(SPACING_SECONDS)
    products = parse_products(pages["buy"])
    table = parse_trade_in_table(pages["tradeIn"])
    if not products and not table:
        return None
    return {
        "channel": "manufacturer",
        "brand": "Apple",
        "observedDate": date,
        "stale": False,
        "products": products,
        "tradeIn": {"perModelTable": table,
                    "maxCredit": max((r["maxCredit"] for r in table), default=None)},
        "financing": parse_financing(pages["buy"]),
        "carrierLinkedOffers": parse_carrier_offers(pages["carrierOffers"]),
        "source": {"type": "public_page", "urls": APPLE_ROUTES},
    }


def probe_samsung(date, fetcher=fetch, sleep=time.sleep):
    """Status-only probe of runner egress. Body is never parsed."""
    routes = []
    for name, url in SAMSUNG_PROBE_ROUTES.items():
        status, _body = fetcher(url)
        print(f"Samsung probe {name}: HTTP {status}")
        routes.append({"route": name, "url": url, "status": status})
        sleep(SPACING_SECONDS)
    return {"channel": "manufacturer", "brand": "Samsung",
            "probeDate": date, "probeOnly": True, "routes": routes,
            "note": "Status-only egress probe; no body collected. "
                    "200 here means a real Samsung collector can be built."}


def update_dataset(previous, apple_record, samsung_probe, date):
    dataset = previous or {"meta": {}, "manufacturers": {}, "tradeInHistory": []}
    manufacturers = dataset.setdefault("manufacturers", {})
    if apple_record is not None:
        manufacturers["Apple"] = apple_record
        history = [h for h in dataset.get("tradeInHistory", [])
                   if h.get("date") != date]
        history.append({"date": date, "brand": "Apple",
                        "perModelTable": apple_record["tradeIn"]["perModelTable"]})
        history.sort(key=lambda h: h["date"])
        dataset["tradeInHistory"] = history
    elif "Apple" in manufacturers:
        # Preserve the previous section with its own observedDate.
        manufacturers["Apple"]["stale"] = True
    else:
        manufacturers["Apple"] = {"channel": "manufacturer", "brand": "Apple",
                                  "observedDate": None, "stale": True,
                                  "products": [], "tradeIn": {"perModelTable": []}}
    manufacturers["Samsung"] = samsung_probe
    dataset.setdefault("meta", {})["lastCheckedDate"] = date
    return dataset


def stage_for_workflow_commit():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        subprocess.run(
            ["git", "add", str(DATASET.relative_to(ROOT)),
             str((MIRROR / "manufacturer-direct.json").relative_to(ROOT))],
            cwd=ROOT, check=True, capture_output=True, text=True)
        print("manufacturer direct staged for workflow commit")
    except Exception as exc:
        print(f"manufacturer direct staging FAILED ({exc}); continuing.")


def main():
    date = datetime.now(timezone.utc).date().isoformat()
    source = MIRROR / "manufacturer-direct.json"
    if not source.exists():
        source = DATASET
    previous = None
    if source.exists():
        try:
            previous = json.loads(source.read_text(encoding="utf-8"))
        except Exception:
            previous = None
    try:
        apple_record = collect_apple(date)
    except Exception as exc:
        print(f"Apple collection FAILED ({exc}); preserving previous")
        apple_record = None
    try:
        samsung_probe = probe_samsung(date)
    except Exception as exc:
        print(f"Samsung probe FAILED ({exc})")
        samsung_probe = {"channel": "manufacturer", "brand": "Samsung",
                         "probeDate": date, "probeOnly": True, "routes": [],
                         "error": repr(exc)}
    dataset = update_dataset(previous, apple_record, samsung_probe, date)
    DATA.mkdir(parents=True, exist_ok=True)
    DATASET.write_text(json.dumps(dataset, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    MIRROR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DATASET, MIRROR / "manufacturer-direct.json")
    stage_for_workflow_commit()
    apple = dataset["manufacturers"]["Apple"]
    print(f"manufacturer direct checked {date}; Apple stale={apple.get('stale')} "
          f"products={len(apple.get('products', []))} "
          f"tradeInRows={len(apple['tradeIn']['perModelTable'])}; "
          f"Samsung probe={[r['status'] for r in samsung_probe['routes']]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
