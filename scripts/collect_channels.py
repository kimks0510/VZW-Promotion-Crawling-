"""STR / NR channel collection (2026-12-30 expansion).

Channel taxonomy is the user's company classification:
- STR: Comcast (Xfinity Mobile), Charter (Spectrum Mobile),
  Tracfone, Dish (Boost Mobile), Cricket (AT&T-owned prepaid).
- NR: Amazon, BBY (Best Buy).

Samsung AND Apple models are collected in every channel that sells
them; A-series included. Cable MVNOs (Comcast/Charter) use the same
36-month bill-credit structure as the big three, so their offers map
to T/I / EIP with plan tiers and MRC, plus requiresBroadband.
Prepaid STR (Tracfone/Boost/Cricket) is upfront switcher pricing,
kept separate from MRC as upfrontPrice/retailPrice. NR is unlocked
retail price tracking (price time series in priceHistory).

Verified 2026-12-30 from the Muse VM: Boost in-store deals SSR,
Cricket deals SSR, Tracfone deals SSR (bundle headlines; numeric
prices JS-templated), BBY search SSR (card text + embedded prices).
Comcast deals returned 403 and Spectrum deals timed out from the VM,
so both are probed every run and collected when the runner egress
reaches them (AT&T/Samsung/Telus egress precedent). Amazon PDP is
bot-sensitive; probed, collected only when a price block parses.

Data: public/data/channels.json (mirror
public/downloads/deep-promotions/channels.json, the path the existing
commit step already adds). Failure isolation per channel: previous
section preserved stale with its own observedDate; both copies
self-staged. Wired via update_history hook (workflow files cannot be
written by the GitHub App).
"""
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
DATASET = DATA / "channels.json"
UA = "VZW-Promotion-Crawling channel check (public pages only)"
SPACING_SECONDS = 2.0

CHARTER_URL = "https://www.spectrum.com/mobile/mobile-deals"
BOOST_URL = "https://www.boostmobile.com/locations/i/in-store-deals"
CRICKET_URL = "https://www.cricketwireless.com/l/black-friday"
TRACFONE_URL = "https://www.tracfone.com/deals.html"
COMCAST_URL = "https://www.xfinity.com/mobile/deals"
# BBY search cards carry title + price + comp value in SSR text.
# One query per model family; Samsung and Apple both, A-series too.
BBY_QUERIES = [
    ("Samsung", "galaxy s26 ultra unlocked"),
    ("Samsung", "galaxy s26 unlocked"),
    ("Samsung", "galaxy z fold8 unlocked"),
    ("Samsung", "galaxy z flip8 unlocked"),
    ("Samsung", "galaxy a37 unlocked"),
    ("Apple", "iphone 18 pro max unlocked"),
    ("Apple", "iphone 18 pro unlocked"),
    ("Apple", "iphone 17 unlocked"),
    ("Apple", "iphone 17e unlocked"),
]
AMAZON_PROBE_URL = "https://www.amazon.com/s?k=galaxy+s26+ultra+unlocked"

CHANNEL_META = {
    "Charter": {"channelGroup": "STR", "brandLabel": "Spectrum Mobile",
                "parentCarrier": None, "requiresBroadband": True},
    "Dish": {"channelGroup": "STR", "brandLabel": "Boost Mobile",
             "parentCarrier": None, "requiresBroadband": False},
    "Cricket": {"channelGroup": "STR", "brandLabel": "Cricket Wireless",
                "parentCarrier": "AT&T", "requiresBroadband": False},
    "Comcast": {"channelGroup": "STR", "brandLabel": "Xfinity Mobile",
                "parentCarrier": None, "requiresBroadband": True},
    "Tracfone": {"channelGroup": "STR", "brandLabel": "Tracfone",
                 "parentCarrier": "Verizon", "requiresBroadband": False},
    "BBY": {"channelGroup": "NR", "brandLabel": "Best Buy",
            "parentCarrier": None, "requiresBroadband": False},
    "Amazon": {"channelGroup": "NR", "brandLabel": "Amazon",
               "parentCarrier": None, "requiresBroadband": False},
}

# Plan ladders as published 2026-12-30 (prototype-verified). Prices are
# re-read from the deals page when stated; these are the fallback names.
PLANS = {
    "Charter": [
        {"name": "Unlimited Plus Premium", "tier": "High", "monthly": 50},
        {"name": "Unlimited Plus", "tier": "Mid", "monthly": 40},
        {"name": "Unlimited", "tier": "Low", "monthly": 30},
    ],
    "Comcast": [
        {"name": "Mobile Plus", "tier": "High", "monthly": 45},
        {"name": "Mobile Select", "tier": "Low", "monthly": None},
    ],
    "Dish": [
        {"name": "Unlimited Premium", "tier": "High", "monthly": 60},
        {"name": "Unlimited+", "tier": "Mid", "monthly": 50},
        {"name": "Global Connection", "tier": "Low", "monthly": 40},
    ],
    "Cricket": [
        {"name": "Supreme Unlimited", "tier": "High", "monthly": 60},
    ],
    "Tracfone": [
        {"name": "Tracfone Freedom", "tier": "High", "monthly": 50},
    ],
    "BBY": [],
    "Amazon": [],
}


def fetch(url, timeout=30):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Language": "en-US"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(3_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception:
        return None, ""


def _text(fragment):
    import html as html_lib
    stripped = re.sub(r"<(script|style).*?</\1>", " ", fragment,
                      flags=re.S | re.I)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    return re.sub(r"\s+", " ", html_lib.unescape(stripped)).strip()


def _money(s):
    return float(s.replace(",", "")) if s else None


def brand_of(model):
    m = model.lower()
    if "iphone" in m:
        return "Apple"
    if "galaxy" in m or "samsung" in m:
        return "Samsung"
    if "pixel" in m:
        return "Google"
    if "moto" in m or "razr" in m:
        return "Motorola"
    return "기타"


def _offer(account, model, **kw):
    meta = CHANNEL_META[account]
    base = {
        "account": account,
        "channelGroup": meta["channelGroup"],
        "parentCarrier": meta["parentCarrier"],
        "requiresBroadband": meta["requiresBroadband"],
        "brand": brand_of(model),
        "model": model,
        "category": "ETC",
        "credit": None,
        "upfrontPrice": None,
        "retailPrice": None,
        "monthly": None,
        "termMonths": None,
        "planCondition": None,
        "headline": None,
        "sourceType": "public-page",
    }
    base.update(kw)
    return base


# ---- Boost Mobile (Dish): SSR cards "Model $promo $retail condition" ----
BOOST_CARD = re.compile(
    r"(?:Samsung |Apple |Google |Motorola )?"
    r"(Galaxy [A-Za-z0-9+ ]+?|iPhone [A-Za-z0-9 ]+?|Pixel [A-Za-z0-9 ]+?|"
    r"moto [A-Za-z0-9 -]+?)\s+"
    r"(Free|\$[0-9,]+\.[0-9]{2})(?:\s+\$([0-9,]+\.[0-9]{2}))?\s+"
    r"((?:With|When)[^.]{0,160}\.)")


def parse_boost(page_html):
    text = _text(page_html)
    offers, seen = [], set()
    for m in BOOST_CARD.finditer(text):
        model = re.sub(r"\s+", " ", m.group(1)).strip()
        model = re.sub(r"\s+(on us|Free)$", "", model)
        if model in seen or len(model) < 5:
            continue
        seen.add(model)
        upfront = 0.0 if m.group(2) == "Free" else _money(m.group(2)[1:])
        retail = _money(m.group(3))
        condition = m.group(4).strip()
        category = "T/I" if "trade-in" in condition.lower() else "ETC"
        offers.append(_offer(
            "Dish", model, category=category,
            credit=(round(retail - upfront, 2)
                    if retail is not None and upfront is not None else None),
            upfrontPrice=upfront, retailPrice=retail,
            planCondition=condition, headline=text[m.start():m.end()][:220],
            sourceUrl=BOOST_URL, evidenceText=text[m.start():m.end()][:400]))
    return offers


# ---- Cricket: deal table + headline offers with end dates ----
CRICKET_PATTERNS = [
    re.compile(r"(Samsung Galaxy [A-Za-z0-9 ]+?|Galaxy [A-Za-z0-9 ]+?)\s+"
               r"\$([0-9,]+(?:\.[0-9]{2})?)\s+See"),
    re.compile(r"(Galaxy [A-Za-z0-9 ]+?) for \$([0-9,]+(?:\.[0-9]{2})?)"),
    re.compile(r"(iPhone [0-9a-z]+) on us"),
    re.compile(r"(iPhone [0-9a-z]+) for \$([0-9,]+(?:\.[0-9]{2})?)"),
    re.compile(r"(Galaxy S[0-9]+ FE)\s+\$([0-9,]+(?:\.[0-9]{2})?)"),
]


def parse_cricket(page_html):
    text = _text(page_html)
    offers, seen = [], set()
    ends = re.search(r"Ends ([0-9]{1,2}/[0-9]{1,2}/[0-9]{2,4})", text)
    for pat in CRICKET_PATTERNS:
        for m in pat.finditer(text):
            model = re.sub(r"^(Samsung|Apple)\s+", "",
                           re.sub(r"\s+", " ", m.group(1)).strip())
            if model in seen:
                continue
            seen.add(model)
            upfront = 0.0 if pat is CRICKET_PATTERNS[2] else _money(m.group(2))
            window = text[m.start():m.start() + 320]
            plan = ("Supreme Unlimited" if "Supreme Unlimited" in window
                    else None)
            offers.append(_offer(
                "Cricket", model, upfrontPrice=upfront,
                planCondition=(f"switch/port-in on {plan}" if plan
                               else "switcher offer, plan 미확인"),
                statedEndDate=ends.group(1) if ends else None,
                headline=window[:220], sourceUrl=CRICKET_URL,
                evidenceText=window[:400]))
    return offers


# ---- Tracfone: bundle headlines in static HTML, prices JS-templated ----
def parse_tracfone(page_html):
    text = _text(page_html)
    offers, seen = [], set()
    patterns = [
        (re.compile(r"[Ff]ree (?:Samsung )?(Galaxy [A-Za-z0-9 ]+?) with a "
                    r"3-month \$([0-9]+)"), 0.0),
        (re.compile(r"(iPhone [0-9a-z]+) Just \$([0-9,]+)"), None),
        (re.compile(r"(Galaxy [A-Za-z0-9 ]+?) (?:deal|Just) \$([0-9,]+)"), None),
    ]
    for pat, fixed in patterns:
        for m in pat.finditer(text):
            model = re.sub(r"\s+", " ", m.group(1)).strip()
            if model in seen:
                continue
            seen.add(model)
            upfront = fixed if fixed is not None else _money(m.group(2))
            window = text[max(0, m.start() - 60):m.start() + 260]
            offers.append(_offer(
                "Tracfone", model, upfrontPrice=upfront,
                planCondition="3-month Tracfone Freedom ($50) plan or higher"
                if "Freedom" in window or fixed == 0.0 else None,
                headline=window[:220], sourceUrl=TRACFONE_URL,
                evidenceText=window[:400]))
    return offers


# ---- Cable MVNO headline offers (Charter / Comcast) ----
# Headline shapes: "Model ... $1,000 off ... Unlimited Plus Premium",
# "Model ... On us / at no cost with <plan>", "up to $1,100 off with
# eligible trade-in". Credit maps to 36-month bill credit; MRC uses
# the High plan price when the headline names the top plan.
def parse_cable(account, page_html, url):
    text = _text(page_html)
    plans = PLANS.get(account, [])
    offers, seen = [], set()
    model_re = re.compile(
        r"(Galaxy (?:S[0-9]+ Ultra|S[0-9]+ FE|S[0-9]+\+?|Z Fold[0-9]+|"
        r"Z Flip[0-9]+|A[0-9]+)|iPhone (?:[0-9]+ Pro Max|[0-9]+ Pro|"
        r"[0-9]+e?|Air|Duo))")
    for m in model_re.finditer(text):
        model = m.group(1)
        window = text[m.start():m.start() + 340]
        credit = None
        cm = re.search(r"(?:up to )?\$([0-9,]+) off", window, re.I)
        if cm:
            credit = _money(cm.group(1))
        elif re.search(r"\b(on us|at no cost|free)\b", window, re.I):
            credit = None  # full-credit headline, amount = retail (미확인)
        else:
            continue
        key = (model, credit)
        if key in seen:
            continue
        seen.add(key)
        plan = next((p for p in plans if p["name"].lower() in window.lower()),
                    None)
        category = "T/I" if "trade-in" in window.lower() else "EIP"
        # Device monthly after credit needs retail; without it MRC stays
        # 미확인 rather than estimated. Plan price recorded for detail.
        offers.append(_offer(
            account, model, category=category, credit=credit,
            termMonths=36,
            planCondition=(f"{plan['name']} (${plan['monthly']}/mo)"
                           if plan and plan["monthly"] else
                           plan["name"] if plan else None),
            planMonthly=plan["monthly"] if plan else None,
            headline=window[:220], sourceUrl=url,
            evidenceText=window[:400]))
    return offers


# ---- BBY: search card text "Brand - Model (Unlocked) - Color ...
# $price Save $x Comp. Value: $y" ----
BBY_CARD = re.compile(
    r"(Samsung|Apple) - ((?:Galaxy|iPhone)[^$]{0,70}?)\(Unlocked\)"
    r"[^$]{0,400}?\$([0-9,]+\.[0-9]{2})"
    r"(?:.{0,160}?Comp\. Value: \$([0-9,]+\.[0-9]{2}))?")


BBY_CARRIER_CARD = re.compile(
    r"(Samsung|Apple) - ((?:Galaxy|iPhone)[^$]{0,70}?)\((AT&T|Verizon|T-Mobile)\)"
    r"[^$]{0,400}?\$([0-9,]+\.[0-9]{2}) per month"
    r".{0,80}?for ([0-9]+) months")


def parse_bby(page_html, query):
    text = _text(page_html)
    best = {}
    # Carrier-activation variants (iPhone at BBY is carrier-only, no
    # unlocked SKU): monthly x term is the device price basis, kept
    # as monthly, never converted into an invented upfront discount.
    for m in BBY_CARRIER_CARD.finditer(text):
        # Reject cross-card matches: the price must belong to this card,
        # not a later one (carousel cards state no price in SSR text).
        if re.search(r"(Samsung|Apple) - (Galaxy|iPhone)",
                     text[m.start() + 10:m.end()]):
            continue
        model = re.sub(r"\s+-\s+[A-Za-z ]+$", "",
                       re.sub(r"\s+", " ", m.group(2)).strip(" -"))
        monthly = _money(m.group(4))
        if monthly is None or model in best:
            continue
        best[model] = _offer(
            "BBY", model, category="EIP", monthly=monthly,
            termMonths=int(m.group(5)),
            planCondition=f"BBY {m.group(3)} 개통",
            headline=f"Best Buy {m.group(3)} activation, search '{query}'",
            sourceUrl=("https://www.bestbuy.com/site/searchpage.jsp?st="
                       + query.replace(" ", "+")),
            evidenceText=text[m.start():m.end()][:400])
    for m in BBY_CARD.finditer(text):
        model = re.sub(r"\s+", " ", m.group(2)).strip(" -")
        # "More options from $X" is a marketplace/open-box floor, not
        # the Best Buy price; never let it win the min-price collapse.
        if "More options from" in text[m.start():m.end()]:
            continue
        if re.search(r"(Samsung|Apple) - (Galaxy|iPhone)",
                     text[m.start() + 10:m.end()]):
            continue
        price = _money(m.group(3))
        comp = _money(m.group(4))
        if price is None or price < 50:
            continue
        cur = best.get(model)
        if cur is None or price < cur["upfrontPrice"]:
            best[model] = _offer(
                "BBY", model, upfrontPrice=price, retailPrice=comp,
                credit=(round(comp - price, 2) if comp else None),
                headline=f"Best Buy unlocked, search '{query}'",
                sourceUrl=("https://www.bestbuy.com/site/searchpage.jsp?st="
                           + query.replace(" ", "+")),
                evidenceText=text[m.start():m.end()][:400])
    return list(best.values())


def parse_amazon(page_html):
    """Only collect when a real price block parses; never guess."""
    text = _text(page_html)
    offers = []
    for m in re.finditer(
            r"(Galaxy S[0-9]+ Ultra|iPhone [0-9]+ Pro Max)[^$]{0,160}?"
            r"\$([0-9,]+\.[0-9]{2})", text):
        offers.append(_offer(
            "Amazon", m.group(1), upfrontPrice=_money(m.group(2)),
            headline="Amazon unlocked search result",
            sourceUrl=AMAZON_PROBE_URL,
            evidenceText=text[m.start():m.end()][:400]))
        break
    return offers


def _section(account, offers, date, url):
    meta = CHANNEL_META[account]
    return {
        "account": account, "channelGroup": meta["channelGroup"],
        "brandLabel": meta["brandLabel"],
        "parentCarrier": meta["parentCarrier"],
        "requiresBroadband": meta["requiresBroadband"],
        "plans": PLANS.get(account, []),
        "stale": not offers, "probeOnly": not offers,
        "observedDate": date if offers else None,
        "offers": offers,
        "source": {"type": "public_page", "url": url},
    }


def collect_channels(date, fetcher=fetch, sleep=time.sleep):
    probes = []
    sections = {}

    def run(account, url, parser):
        status, body = fetcher(url)
        sleep(SPACING_SECONDS)
        offers = parser(body) if status == 200 and body else []
        probes.append({"site": account, "url": url, "status": status,
                       "bytes": len(body), "offers": len(offers)})
        print(f"Channels {account}: HTTP {status} bytes {len(body)} "
              f"offers {len(offers)}")
        sections[account] = _section(account, offers, date, url)

    run("Charter", CHARTER_URL,
        lambda b: parse_cable("Charter", b, CHARTER_URL))
    run("Dish", BOOST_URL, parse_boost)
    run("Cricket", CRICKET_URL, parse_cricket)
    run("Comcast", COMCAST_URL,
        lambda b: parse_cable("Comcast", b, COMCAST_URL))
    run("Tracfone", TRACFONE_URL, parse_tracfone)

    bby_offers = []
    for _brand, query in BBY_QUERIES:
        url = ("https://www.bestbuy.com/site/searchpage.jsp?st="
               + query.replace(" ", "+"))
        status, body = fetcher(url)
        sleep(SPACING_SECONDS)
        found = parse_bby(body, query) if status == 200 and body else []
        probes.append({"site": "BBY", "url": url, "status": status,
                       "bytes": len(body), "offers": len(found)})
        print(f"Channels BBY '{query}': HTTP {status} offers {len(found)}")
        bby_offers.extend(found)
    # Min price per model across queries (color/SKU variants collapse).
    by_model = {}
    for o in bby_offers:
        cur = by_model.get(o["model"])
        key = o["upfrontPrice"] if o["upfrontPrice"] is not None else 1e9
        cur_key = (cur["upfrontPrice"]
                   if cur and cur["upfrontPrice"] is not None else 1e9)
        if cur is None or key < cur_key:
            by_model[o["model"]] = o
    sections["BBY"] = _section("BBY", list(by_model.values()), date,
                               "https://www.bestbuy.com")

    run("Amazon", AMAZON_PROBE_URL, parse_amazon)
    return {"country": "US", "currency": "USD", "observedDate": date,
            "channels": sections, "probes": probes}


def _preserve(previous, fresh):
    """Fresh section wins; empty fresh keeps previous stale with its own
    observedDate. NR priceHistory accumulates date-wise."""
    if not previous:
        previous = {"channels": {}, "priceHistory": []}
    dataset = dict(fresh)
    channels = dict(fresh.get("channels") or {})
    prev_channels = previous.get("channels") or {}
    for account, section in channels.items():
        old = prev_channels.get(account)
        if not section.get("offers") and old and old.get("offers"):
            kept = dict(old)
            kept["stale"] = True
            kept["probeOnly"] = False
            channels[account] = kept
    # Price time series for NR (and any upfront-priced offer): append
    # today's observed price per account+model, never overwrite history.
    history = list(previous.get("priceHistory") or [])
    seen = {(h["date"], h["account"], h["model"]) for h in history}
    for account, section in channels.items():
        if section.get("stale"):
            continue
        for o in section.get("offers") or []:
            if o.get("upfrontPrice") is None:
                continue
            key = (fresh["observedDate"], account, o["model"])
            if key not in seen:
                history.append({"date": fresh["observedDate"],
                                "account": account, "model": o["model"],
                                "brand": o["brand"],
                                "price": o["upfrontPrice"],
                                "retailPrice": o.get("retailPrice")})
    dataset["channels"] = channels
    dataset["priceHistory"] = history
    dataset["lastCheckedDate"] = fresh["observedDate"]
    return dataset


def stage_for_workflow_commit():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        subprocess.run(
            ["git", "add", str(DATASET.relative_to(ROOT)),
             str((MIRROR / "channels.json").relative_to(ROOT))],
            cwd=ROOT, check=True, capture_output=True, text=True)
        print("channels staged for workflow commit")
    except Exception as exc:
        print(f"channels staging FAILED ({exc}); continuing.")


def main():
    date = datetime.now(timezone.utc).date().isoformat()
    source = MIRROR / "channels.json"
    if not source.exists():
        source = DATASET
    previous = None
    if source.exists():
        try:
            previous = json.loads(source.read_text(encoding="utf-8"))
        except Exception:
            previous = None
    try:
        fresh = collect_channels(date)
    except Exception as exc:
        print(f"Channels collection FAILED ({exc}); preserving previous")
        fresh = {"country": "US", "currency": "USD", "observedDate": date,
                 "channels": {a: _section(a, [], date, "")
                              for a in CHANNEL_META},
                 "probes": []}
    dataset = _preserve(previous, fresh)
    DATA.mkdir(parents=True, exist_ok=True)
    DATASET.write_text(json.dumps(dataset, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    MIRROR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DATASET, MIRROR / "channels.json")
    stage_for_workflow_commit()
    for account, section in dataset["channels"].items():
        offers = section.get("offers") or []
        samsung = sum(1 for o in offers if o["brand"] == "Samsung")
        apple = sum(1 for o in offers if o["brand"] == "Apple")
        print(f"channels {account}: offers={len(offers)} "
              f"samsung={samsung} apple={apple} stale={section.get('stale')}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
