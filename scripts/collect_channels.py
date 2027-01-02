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

Verified 2026-12-30 from a cloud machine: Boost in-store deals SSR,
Cricket deals SSR, Tracfone deals SSR (bundle headlines; numeric
prices JS-templated), BBY search SSR (card text + embedded prices).
Comcast is read from Xfinity's sitemap-listed /learn/deals pages.
Spectrum refuses automated clients, so Charter falls back to a dated
third-party comparison site, labelled as such on screen. Amazon PDP is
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
# /mobile/deals answers 403 to automated clients; these pages are listed in
# Xfinity's own sitemap, allowed by robots.txt and state the same offers.
COMCAST_URL = "https://www.xfinity.com/learn/deals/mobile/samsung"
COMCAST_APPLE_URL = "https://www.xfinity.com/learn/deals/mobile/apple"
# spectrum.com refuses automated clients entirely (robots.txt included), and
# that refusal is respected. Fallback: a comparison site whose robots.txt
# allows it and which dates every Spectrum check. Shown as third-party.
CHARTER_ALT_URL = "https://www.bestphoneplans.net/phone-deals/"
CHARTER_ALT_MAX_AGE_DAYS = 45
# The comparison site has no Spectrum deal for the foldables. These are the
# amounts web search shows for Spectrum's own product pages (read by hand, the
# pages carry no date): the total with the device and Unlimited Plus Premium
# discounts, which equals list price minus the monthly price shown there.
CHARTER_SEARCH_DATE = "2027-01-02"
CHARTER_SEARCH = {
    # model: (list price, total off, monthly, page slug)
    "Galaxy Z Fold8 Ultra": (2099.99, 1360.0, 20.56, "galaxy-z-fold8-ultra-samsung"),
    "Galaxy Z Fold8": (1899.99, 1260.0, 17.77, "galaxy-z-fold8-samsung"),
    "Galaxy Z Flip8": (1199.99, 760.0, 12.22, "galaxy-z-flip8-samsung"),
}
# The comparison site counts the trade-in alone; Spectrum's pages add device and
# plan discounts that only Unlimited Plus Premium gets. The total replaces the
# High amount while the site's trade-in amount is still the one it was read with.
CHARTER_TOTAL = {
    # model: (trade-in amount on the comparison site, total off, page slug)
    "Galaxy S26 Ultra": (740.0, 1400.0, "galaxy-s26-ultra-samsung"),
    "Galaxy S26+": (600.0, 1260.0, "galaxy-s26-plus-samsung"),
    "Galaxy S26": (600.0, 1260.0, "galaxy-s26-samsung"),
    "Galaxy S26 FE": (600.0, 760.0, "galaxy-s26-fe-samsung"),
    "iPhone Duo": (640.0, 1000.0, "iphone-duo-apple"),
    "iPhone 18 Pro Max": (640.0, 1000.0, "iphone-18-pro-max-apple"),
    "iPhone 18 Pro": (640.0, 1000.0, "iphone-18-pro-apple"),
    "iPhone 17": (640.0, 1000.0, "iphone-17-apple"),
}
CHARTER_MODELS = {
    "galaxy-z-fold8-ultra": "Galaxy Z Fold8 Ultra",
    "galaxy-z-fold8": "Galaxy Z Fold8", "galaxy-z-flip8": "Galaxy Z Flip8",
    "galaxy-s26-ultra": "Galaxy S26 Ultra", "galaxy-s26-plus": "Galaxy S26+",
    "galaxy-s26": "Galaxy S26", "galaxy-s26-fe": "Galaxy S26 FE",
    "galaxy-a37-5g": "Galaxy A37 5G", "galaxy-a17-5g": "Galaxy A17 5G",
    "iphone-duo": "iPhone Duo", "iphone-18-pro-max": "iPhone 18 Pro Max",
    "iphone-18-pro": "iPhone 18 Pro", "iphone-17e": "iPhone 17e",
    "iphone-17-pro-max": "iPhone 17 Pro Max",
    "iphone-17-pro": "iPhone 17 Pro", "iphone-17": "iPhone 17",
    "iphone-air": "iPhone Air", "iphone-16": "iPhone 16",
}
# BBY search cards carry title + price + comp value in SSR text.
# One query per model family; Samsung and Apple both, A-series too.
BBY_QUERIES = [(brand, f"{model} unlocked") for brand, models in (
    ("Samsung", ("galaxy z fold8 ultra", "galaxy z fold8", "galaxy z flip8",
                 "galaxy s26 ultra", "galaxy s26 plus", "galaxy s26",
                 "galaxy s26 fe", "galaxy a57", "galaxy a37", "galaxy a27",
                 "galaxy a17", "galaxy s25 ultra", "galaxy s25")),
    ("Apple", ("iphone duo", "iphone 18 pro max", "iphone 18 pro",
               "iphone 17 pro max", "iphone 17", "iphone 17e", "iphone air",
               "iphone 16")),
) for model in models]
AMAZON_URL = "https://www.amazon.com/s?k="
AMAZON_QUERIES = ("samsung galaxy s26 unlocked", "samsung galaxy s26 ultra unlocked",
                  "samsung galaxy z fold8 unlocked", "samsung galaxy z flip8 unlocked",
                  "samsung galaxy a57 a37 a17 unlocked", "samsung galaxy s25 unlocked",
                  "apple iphone 18 pro unlocked", "apple iphone 17 unlocked")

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
        # $60, or $55 with Auto Pay (cricketwireless.com/plans/phone, 2026-12-31)
        {"name": "Supreme Unlimited", "tier": "High", "monthly": 55},
    ],
    "Tracfone": [
        # $50 buys 90 days of service, not one month.
        {"name": "3개월 $50 플랜", "tier": "High", "monthly": 16.67},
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
    return attach_plans("Dish", offers)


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
    return attach_plans("Cricket", offers, text)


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
                headline=window[:220], sourceUrl=TRACFONE_URL,
                evidenceText=window[:400]))
    return attach_plans("Tracfone", offers)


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


# ---- Comcast: "<headline> <requirements>. Pricing & other info" cards ----
COMCAST_CARD = re.compile(
    r"((?:Get|Save|\$[0-9,]+ off)\b[^.]{5,90}?)\s+"
    r"(?:With (?:lifetime )?device protection[^.]*\.\s+)?"
    r"((?:New Mobile|Qualifying trade-in)[^.]*\.)")


def _end_date(text, date):
    """"Offers end 1/7" -> ISO date, rolling into next year when needed."""
    m = re.search(r"Offers? ends? (\d{1,2})/(\d{1,2})", text)
    if not m or not date:
        return None
    end = f"{date[:4]}-{int(m.group(1)):02d}-{int(m.group(2)):02d}"
    return end if end >= date else f"{int(date[:4]) + 1}{end[4:]}"


def parse_comcast(page_html, url, date=None):
    text = _text(page_html)
    plan = PLANS["Comcast"][0]
    end = _end_date(text, date)
    offers = []
    for m in COMCAST_CARD.finditer(text):
        head, cond = m.group(1), m.group(2)
        if re.search(r"watch|tablet|ipad|tab ", head, re.I):
            continue
        model = re.search(
            r"(Galaxy (?:S\d+(?: Ultra| FE|\+)?|Z (?:Fold|Flip)\d+(?: Ultra)?|"
            r"A\d+(?: 5G)?)|iPhone (?:\d+ Pro Max|\d+ Pro|\d+e?|Air|Duo)\b)", head)
        if model:
            name = model.group(1)
        elif "Galaxy" in head:
            name = "Galaxy 최신 기종"
        elif "iPhone" in head:
            name = "iPhone 전 기종"
        else:
            continue
        credit = re.search(r"\$([0-9,]+)(?: off| on )", head)
        under = re.search(r"less than \$([0-9.]+)/mo", head)
        monthly = (0.0 if re.search(r"\bon us\b", head, re.I)
                   else float(under.group(1)) if under else None)
        if monthly is None and not credit:
            continue
        no_trade = "no trade-in" in head.lower()
        offers.append(_offer(
            "Comcast", name, brand="Apple" if "iPhone" in name else "Samsung",
            category="EIP" if no_trade or "trade-in" not in cond.lower() else "T/I",
            credit=_money(credit.group(1)) if credit else None,
            monthly=monthly, monthlyUnder=bool(under), termMonths=36,
            planName=plan["name"], planMonthly=plan["monthly"],
            planCondition=cond, headline=head, statedEndDate=end,
            sourceUrl=url, evidenceText=f"{head}. {cond}"))
    return offers


# ---- Charter via comparison site: one block per Spectrum plan ----
ALT_BLOCK = (
    r" \$[0-9,]+ \$\d+/mo Runs on Verizon · (\w+) · (\w+) priority · "
    r"(\w+) hotspot .{0,80}?(\d+)-mo credits · Checked (\w{3} \d{1,2}) "
    r"\$([0-9,]+) off (with your phone trade-in|no trade-in needed)")


ALT_BLOCKS = {
    "Charter": re.compile(r"Spectrum Mobile (Unlimited Plus Premium|Unlimited Plus|Unlimited)" + ALT_BLOCK),
    "Comcast": re.compile(r"Xfinity (Mobile Plus|Mobile Select)" + ALT_BLOCK),
}


def parse_charter_alt(page_html, model, url, date, account="Charter"):
    text = _text(page_html)
    retail = re.search(r"List price \$([0-9,]+)", text)
    if not retail:
        return []
    retail = _money(retail.group(1))
    plans = {p["name"]: p for p in PLANS[account]}
    today = datetime.strptime(date, "%Y-%m-%d")
    groups = {}
    for m in ALT_BLOCKS[account].finditer(text):
        plan, _data, priority, hotspot, term, checked, amount, trade = m.groups()
        seen = datetime.strptime(f"{checked} {today.year}", "%b %d %Y")
        if seen > today:
            seen = seen.replace(year=today.year - 1)
        if (today - seen).days > CHARTER_ALT_MAX_AGE_DAYS:
            continue
        credit, term = _money(amount), int(term)
        group = groups.setdefault(trade, {"seen": seen, "term": term,
                                          "text": m.group(0), "tiers": {}})
        group["seen"] = min(group["seen"], seen)
        group["tiers"].setdefault(plans[plan]["tier"], {
            "label": plans[plan]["tier"], "planName": plan,
            "planMonthly": plans[plan]["monthly"], "credit": credit,
            "monthly": round(max(retail - credit, 0) / term, 2),
            "data": priority, "hotspot": hotspot})
    offers = []
    for trade, g in groups.items():
        tiers = [g["tiers"][t] for t in ("High", "Mid", "Low") if t in g["tiers"]]
        checked = g["seen"].date().isoformat()
        offers.append(_offer(
            account, model, category="T/I" if "with your" in trade else "EIP",
            credit=max(t["credit"] for t in tiers), monthly=tiers[0]["monthly"],
            retailPrice=retail, termMonths=g["term"], planTiers=tiers,
            planCondition="Trade-in required" if "with your" in trade else None,
            headline=f"${tiers[0]['credit']:,.0f} off {trade}",
            sourceType="third-party", sourceUrl=url, sourceCheckedDate=checked,
            sourceNote=f"외부 비교 사이트 bestphoneplans.net ({checked} 확인) · 공식 사이트는 자동 수집 거부",
            evidenceText=g["text"]))
    return offers


def _charter_search_expired(date):
    return (datetime.strptime(date, "%Y-%m-%d") - datetime.strptime(
        CHARTER_SEARCH_DATE, "%Y-%m-%d")).days > CHARTER_ALT_MAX_AGE_DAYS


def charter_totals(offers, date):
    """Put the High plan on Spectrum's own total, like the foldables."""
    for o in offers:
        trade, total, slug = CHARTER_TOTAL.get(o["model"], (None, None, None))
        high = next((t for t in o.get("planTiers") or [] if t["label"] == "High"), None)
        if (_charter_search_expired(date) or o["category"] != "T/I"
                or not high or high["credit"] != trade):
            continue
        high["credit"] = o["credit"] = total
        high["monthly"] = o["monthly"] = round(
            max(o["retailPrice"] - total, 0) / o["termMonths"], 2)
        o.update(
            headline=f"기기·요금제 할인 포함 총 ${total:,.0f} 할인",
            sourceType="search-result",
            sourceUrl=f"https://www.spectrum.com/mobile/products/phones/detail?productName={slug}",
            sourceNote=f"High: Spectrum 공식 상품 페이지의 검색 결과 ({CHARTER_SEARCH_DATE} 확인, 페이지에 날짜 없음)"
                       f" · Mid·Low: bestphoneplans.net 반납 할인만 ({o['sourceCheckedDate']} 확인)")
    return offers


def charter_search_offers(have, date):
    """Spectrum foldables no other source gives, for the same 45 days."""
    if _charter_search_expired(date):
        return []
    plan = PLANS["Charter"][0]
    return [_offer(
        "Charter", model, category="T/I", credit=credit, monthly=monthly,
        retailPrice=retail, termMonths=36,
        planTiers=[{"label": plan["tier"], "planName": plan["name"],
                    "planMonthly": plan["monthly"], "credit": credit, "monthly": monthly,
                    "data": "Unlimited", "hotspot": "50GB"}],
        planCondition="Trade-in required",
        headline=f"기기·요금제 할인 포함 총 ${credit:,.0f} 할인",
        sourceType="search-result", sourceCheckedDate=CHARTER_SEARCH_DATE,
        sourceUrl=f"https://www.spectrum.com/mobile/products/phones/detail?productName={slug}",
        sourceNote=f"Spectrum 공식 상품 페이지의 검색 결과 ({CHARTER_SEARCH_DATE} 확인, 페이지에 날짜 없음)")
        for model, (retail, credit, monthly, slug) in CHARTER_SEARCH.items() if model not in have]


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
        # A card that never loaded has no price of its own: the next amount in
        # the text is another product's ($1,599.99 on a $2,099.99 Fold Ultra).
        if text[m.start():m.end()].count("Loading...") > 2:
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


AMAZON_MODEL = re.compile(
    r"(Galaxy (?:S\d+(?: Ultra| Plus|\+| FE| Edge)?|Z (?:Fold|Flip) ?\d+(?: Ultra| FE)?|A\d+)|"
    r"iPhone (?:\d+ Pro Max|\d+ Pro|\d+ Plus|\d+e?|Air|Duo))\b\+?", re.I)


def parse_amazon(page_html, query=""):
    """New unlocked phones from the result cards, lowest price per model.
    Renewed/used, accessories and import models are not the US retail offer."""
    best = {}
    for card in re.split(r'(?=<div[^>]+data-component-type="s-search-result")',
                         page_html)[1:]:
        title = " ".join(_text(h) for h in re.findall(r"(?s)<h2[^>]*>.*?</h2>", card))
        m = AMAZON_MODEL.search(title)
        if (not m or not re.search(r"unlocked", title, re.I)
                or not re.search(r"\d+ ?(?:GB|TB)", title)
                or re.search(r"renewed|refurb|pre-?owned|used|international|global|dual sim|"
                             r"/DS|case|protector|cover|charger|\bfor\b(?! US)", title, re.I)):
            continue
        price = re.search(r'class="a-offscreen">\s*\$([0-9,]+\.[0-9]{2})', card)
        price = _money(price.group(1)) if price else None
        if price is None or price < 100:
            continue
        listed = re.search(r'(?:List|Typical)(?: Price)?:.{0,300}?\$([0-9,]+\.[0-9]{2})', card, re.S)
        listed = _money(listed.group(1)) if listed else None
        model = re.sub(r"(Fold|Flip) (\d)", r"\1\2", m.group(0).strip()).replace(" Plus", "+")
        if model not in best or price < best[model]["upfrontPrice"]:
            best[model] = _offer(
                "Amazon", model, upfrontPrice=price, retailPrice=listed,
                credit=round(listed - price, 2) if listed and listed > price else None,
                headline=title[:220], sourceUrl=AMAZON_URL + query.replace(" ", "+"),
                evidenceText=f"{title[:300]} ${price:,.2f}")
    return list(best.values())


# ---- Prepaid brands: a "$0 phone" always comes with a required plan ----
def attach_plans(account, offers, page_text=""):
    """Adds the plan the offer requires, its price and what is paid up front.
    Left empty when the page does not name one."""
    for o in offers:
        cond = f"{o.get('planCondition') or ''} {o.get('evidenceText') or ''}"
        if account == "Cricket":
            # Terms sit in a "Close <model> ..." block further down the page.
            legal = " ".join(re.findall(
                rf"Close (?:[^.]{{0,40}} or )?{re.escape(o['model'])}\b.{{0,420}}", page_text))
            cond = f"{cond} {legal}"
        plan = next((p for p in PLANS[account] if p["name"].lower() in cond.lower()), None)
        if account == "Cricket" and not plan and "$60/mo. plan" in cond:
            plan = PLANS[account][0]
        if account == "Tracfone" and re.search(r"3-month \$50", cond):
            plan = PLANS[account][0]
        if not plan:
            continue
        o["planName"], o["planMonthly"] = plan["name"], plan["monthly"]
        months = re.search(r"(?:prepay for|first) (\d+|two|three) months", cond)
        if account == "Tracfone":
            o["prepayMonths"], o["prepayTotal"] = 3, 50
        elif months:
            n = {"two": 2, "three": 3}.get(months.group(1)) or int(months.group(1))
            o["prepayMonths"], o["prepayTotal"] = n, n * 60
        elif account == "Cricket":
            o["prepayMonths"], o["prepayTotal"] = 1, 60
        if account == "Cricket":
            o["planCondition"] = f"switch/port-in on {plan['name']}"
        if account == "Tracfone":
            o["planCondition"] = "3개월 $50 플랜 이상 구매"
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

    alt_pages = {}

    def alt_offers(account, slugs):
        """Comparison-site offers; each page is fetched once for both accounts."""
        found = []
        for slug in slugs:
            url = CHARTER_ALT_URL + slug
            if slug not in alt_pages:
                alt_pages[slug] = fetcher(url)
                sleep(SPACING_SECONDS)
            status, body = alt_pages[slug]
            got = (parse_charter_alt(body, CHARTER_MODELS[slug], url, date, account)
                   if status == 200 and body else [])
            probes.append({"site": account, "url": url, "status": status,
                           "bytes": len(body), "offers": len(got)})
            found.extend(got)
        print(f"Channels {account} (third-party): offers {len(found)}")
        return found

    run("Charter", CHARTER_URL,
        lambda b: parse_cable("Charter", b, CHARTER_URL))
    if not sections["Charter"]["offers"]:
        found = alt_offers("Charter", CHARTER_MODELS)
        if found:  # alone they would hide that the daily source failed
            found = charter_totals(found, date) + charter_search_offers(
                {o["model"] for o in found}, date)
        sections["Charter"] = _section("Charter", found, date, CHARTER_ALT_URL)
    run("Dish", BOOST_URL, parse_boost)
    run("Cricket", CRICKET_URL, parse_cricket)
    run("Comcast", COMCAST_URL,
        lambda b: parse_comcast(b, COMCAST_URL, date))
    samsung = sections["Comcast"]["offers"]
    run("Comcast", COMCAST_APPLE_URL,
        lambda b: parse_comcast(b, COMCAST_APPLE_URL, date))
    apple = sections["Comcast"]["offers"]
    if not apple:  # the Apple page refuses GitHub's servers
        apple = alt_offers("Comcast", [x for x in CHARTER_MODELS if "iphone" in x])
    sections["Comcast"] = _section("Comcast", samsung + apple, date, COMCAST_URL)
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

    # Amazon answers one search and refuses the next ones (503): one query a
    # day, in turn. _preserve keeps the other models from earlier days.
    query = AMAZON_QUERIES[datetime.strptime(date, "%Y-%m-%d").toordinal()
                           % len(AMAZON_QUERIES)]
    url = AMAZON_URL + query.replace(" ", "+")
    status, body = fetcher(url)
    found = parse_amazon(body, query) if status == 200 and body else []
    for o in found:
        o["sourceCheckedDate"] = date
        o["sourceNote"] = f"Amazon {date} 확인"
    probes.append({"site": "Amazon", "url": url, "status": status,
                   "bytes": len(body), "offers": len(found)})
    print(f"Channels Amazon '{query}': HTTP {status} offers {len(found)}")
    sections["Amazon"] = _section("Amazon", found, date,
                                  "https://www.amazon.com")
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
            # A refused rerun does not undo the same day's earlier success.
            kept["stale"] = old.get("observedDate") != fresh.get("observedDate")
            kept["probeOnly"] = False
            channels[account] = kept
    # Amazon rotates one query a day: models another day found stay, with their
    # own check date, until a full round and two spare days have passed.
    # Best Buy shows one priced card per search, not always the phone asked
    # for, so a phone missing from today's cards stays a few days as well.
    for account, days in (("Amazon", len(AMAZON_QUERIES) + 2), ("BBY", 3)):
        section, old = channels.get(account), prev_channels.get(account) or {}
        if not section or not old.get("offers"):
            continue
        today = datetime.strptime(fresh["observedDate"], "%Y-%m-%d")
        fresh_offers = [] if section.get("stale") else section["offers"]
        have = {o["model"] for o in fresh_offers}
        kept = []
        for o in old["offers"]:
            day = o.get("sourceCheckedDate") or old.get("observedDate")
            if (o["model"] not in have and day and
                    (today - datetime.strptime(day, "%Y-%m-%d")).days
                    <= days):
                kept.append({**o, "sourceCheckedDate": day, "sourceNote": f"{section['brandLabel']} {day} 확인"})
        channels[account] = {**section, "offers": fresh_offers + kept}
    # First-seen date carries over while an offer's terms stay the same, so
    # bars grow day by day instead of restarting at every collection.
    def terms(o):
        return tuple(o.get(k) for k in ("model", "category", "credit",
                                        "monthly", "upfrontPrice"))
    for account, section in channels.items():
        if section.get("stale"):
            continue
        old = prev_channels.get(account) or {}
        first = {terms(o): o.get("firstSeenDate") or old.get("observedDate")
                 for o in old.get("offers") or []}
        for o in section.get("offers") or []:
            o["firstSeenDate"] = first.get(terms(o)) or fresh["observedDate"]
    # Price time series for NR (and any upfront-priced offer): append
    # today's observed price per account+model, never overwrite history.
    history = list(previous.get("priceHistory") or [])
    seen = {(h["date"], h["account"], h["model"]) for h in history}
    for account, section in channels.items():
        if section.get("stale"):
            continue
        for o in section.get("offers") or []:
            if (o.get("upfrontPrice") is None or
                    o.get("sourceCheckedDate") not in (None, fresh["observedDate"])):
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
