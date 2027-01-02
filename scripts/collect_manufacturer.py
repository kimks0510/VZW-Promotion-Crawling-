"""Daily manufacturer direct-channel collection: Apple, Samsung, Google
Store and Motorola.

Apple (apple.com) public pages are collected: buy page JSON-LD product
prices, Trade In per-model value table (kept as a dated history so TIV
becomes a time series), financing note, and carrier-offers footnote
excerpts for cross-checking carrier collection. Three GETs per day.

Samsung (samsung.com/us) returned 403 from a cloud machine egress in the
2026-12-30 prototype, but the PR #24 status-only probe confirmed the
GitHub runner egress gets 200 on buy and trade-in routes, so Samsung
is now collected the same way: per-model buy pages (JSON-LD offers,
headline instant trade-in credit, no-trade-in discount, financing and
carrier-linked excerpts) plus the standalone trade-in page values,
kept as a dated history next to Apple's. The Samsung parser is
defensive multi-strategy (JSON-LD, tables, headline regexes) because
it could not be live-verified from the VM; a parse that yields no
products and no trade-in values returns None and the previous section
is preserved stale instead of being overwritten with empties. Route
statuses and raw excerpts are recorded so the first runner collection
can be audited against the page text.

Failure isolation mirrors collect_forward_programs.py: mirror-first
read, previous section preserved with stale=true on block/layout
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
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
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
SAMSUNG_BUY_ROUTES = {
    "Galaxy S26 Ultra":
        "https://www.samsung.com/us/smartphones/galaxy-s26-ultra/buy/",
    "Galaxy S26+": "https://www.samsung.com/us/smartphones/galaxy-s26-plus/buy/",
    "Galaxy S26": "https://www.samsung.com/us/smartphones/galaxy-s26/buy/",
    "Galaxy S26 FE":
        "https://www.samsung.com/us/smartphones/galaxy-s26-fe/buy/",
    "Galaxy Z Fold8":
        "https://www.samsung.com/us/smartphones/galaxy-z-fold8/buy/",
    "Galaxy Z Flip8":
        "https://www.samsung.com/us/smartphones/galaxy-z-flip8/buy/",
}
SAMSUNG_TRADE_IN_URL = "https://www.samsung.com/us/trade-in/"
SPACING_SECONDS = 2.0
APPLE_LIST_URL = "https://www.apple.com/shop/buy-iphone"
# Samsung's own trade-in page links here for a sale without a new phone. The
# partner's robots.txt allows everything; samsung.com's /us/api/ does not.
SAMSUNG_PARTNER_URL = "https://us-samsung-tradein.likewize.com/popular-devices.json"
SAMSUNG_LIST_URL = "https://www.samsung.com/us/smartphones/all-smartphones/"


def samsung_routes(list_html):
    """Every Galaxy phone with a buy page on the store's own list page, on
    top of the known flagships (which survive a failed list page)."""
    routes = dict(SAMSUNG_BUY_ROUTES)
    known = set(routes.values())
    for slug in sorted(set(re.findall(
            r"/us/smartphones/(galaxy-[a-z0-9-]+)/buy", list_html))):
        url = f"https://www.samsung.com/us/smartphones/{slug}/buy/"
        if url in known:
            continue
        name = " ".join(w.upper() if re.fullmatch(r"5g|fe|[as]\d+", w) else w.title()
                        for w in slug.split("-")).replace(" Plus", "+")
        routes[name] = url
    return routes


def apple_routes(list_html):
    return [f"{APPLE_LIST_URL}/{slug}" for slug in sorted(set(re.findall(
        r"/shop/buy-iphone/(iphone-[a-z0-9-]+)", list_html)))
        if f"{APPLE_LIST_URL}/{slug}" != APPLE_ROUTES["buy"]]


def fetch(url, timeout=30):
    """One GET. Returns (status, body); status None on transport error."""
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                                "Accept-Language": "en-US"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read(8_000_000).decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        return exc.code, ""
    except Exception:
        return None, ""


def _text(fragment):
    stripped = re.sub(r"<(script|style).*?</\1>", " ", fragment, flags=re.S | re.I)
    stripped = re.sub(r"<[^>]+>", " ", stripped)
    return re.sub(r"\s+", " ", html_lib.unescape(stripped)).strip()


def parse_products(buy_html):
    """JSON-LD Product entries: model + AggregateOffer low/high price.

    Samsung buy pages use ProductGroup with hasVariant Products
    (verified on samsung.com/ca 2026-12-30, same AEM platform as US);
    variants are flattened so model matching sees real variant names.
    """
    products = []

    def add(payload):
        offers = payload.get("offers") or []
        if isinstance(offers, dict):
            offers = [offers]
        low = high = None
        for offer in offers:
            if isinstance(offer, dict):
                low = offer.get("lowPrice", offer.get("price", low))
                high = offer.get("highPrice", high)
        if payload.get("name") and low is not None:
            products.append({"model": payload["name"],
                             "listPriceFrom": float(low),
                             "listPriceTo": float(high) if high else None})

    for match in re.finditer(
            r'<script[^>]+application/ld\+json[^>]*>(.*?)</script>',
            buy_html, re.S | re.I):
        try:
            payload = json.loads(match.group(1))
        except Exception:
            continue
        items = payload if isinstance(payload, list) else [payload]
        for item in items:
            if not isinstance(item, dict):
                continue
            if item.get("@type") == "Product":
                add(item)
            elif item.get("@type") == "ProductGroup":
                for variant in item.get("hasVariant") or []:
                    if isinstance(variant, dict):
                        add(variant)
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


APPLE_ESTIMATE_URL = ("https://www.apple.com/shop/tradein-module"
                      "?fae=true&cat=smartphone&ad=1")
# Every older phone still gets its good-condition value; damaged values cost
# three requests each, so they stop at this generation.
APPLE_DAMAGED_FROM = 13


def _estimate(body):
    """Dollar amount of one estimator answer; recycling only is $0."""
    module = body.get("module")
    if module == "recycle":
        return 0
    match = re.search(r"[Gg]et \$([\d,]+) trade-in credit",
                      re.sub(r"<[^>]+>", "", json.dumps(body)))
    return int(match.group(1).replace(",", "")) if match else None


def apple_trade_values(fetcher=fetch, sleep=time.sleep):
    """[{device, condition, value}] from Apple's own trade-in estimator.

    condition: good; damaged (works, body and display fine, visible wear);
    display (display damaged). A phone that does not work or has a broken
    body is recycled for $0, for every model, so it is not asked.
    """
    def ask(query):
        sleep(1.0)
        status, body = fetcher(APPLE_ESTIMATE_URL + query)
        try:
            return json.loads(body)["body"] if status == 200 else {}
        except (ValueError, KeyError):
            return {}

    data = ask("&module=category").get("moduleData") or {}
    names = ((data.get("dictionaries") or {}).get("dimensions") or {}).get("model") or {}
    rows = []
    for product in data.get("products") or []:
        info = names.get(product["dimensions"]["model"]) or {}
        device = info.get("text") or ""
        best = re.search(r"\$([\d,]+)", info.get("maxValue") or "")
        if not device.startswith("iPhone") or not best:
            continue
        rows.append({"device": device, "condition": "good",
                     "value": int(best.group(1).replace(",", ""))})
        generation = re.match(r"iPhone (\d+)", device)
        if generation and int(generation.group(1)) < APPLE_DAMAGED_FROM \
                or device.startswith(("iPhone SE", "iPhone X")):
            continue
        part = f"&pid={product['part']}"
        questions = (ask(part + "&module=product").get("moduleData") or {}).get("questions") or {}
        key = {q.get("logicalId"): k for k, q in questions.items()}
        steps = [key.get(x) for x in ("iphone_condition", "iphone_is_functional",
                                      "iphone_body_shape", "iphone_display_condition",
                                      "iphone_final_condition")]
        if None in steps:
            continue
        for condition, answers in (("damaged", "21111"), ("display", "2112")):
            value = _estimate(ask(part + "".join(
                f"&tqa.{k}={a}" for k, a in zip(steps, answers))
                + "&module=questions"))
            if value is not None:
                rows.append({"device": device, "condition": condition, "value": value})
    return rows


def samsung_sku_prices(buy_html, model):
    """[{model, storage, msrp, price, lowest}]: struck-through list price and
    today's price per storage, unlocked phones only. Colors can differ, so
    price is what most colors cost and lowest is the cheapest color."""
    colors = {}
    for match in re.finditer(
            r'"productTitle":"([^"]+)"(?:(?!"productTitle").){0,20000}?'
            r'"msrpPrice":([\d.]+),"currentPrice":([\d.]+)', buy_html, re.S):
        title, msrp, price = match.group(1), float(match.group(2)), float(match.group(3))
        size = re.search(r"\b(\d+(?:GB|TB))\b", title)
        if (not size or "Unlocked" not in title or price <= 0
                or re.sub(r"\s*\d+(?:GB|TB).*", "", title).strip() != model):
            continue
        colors.setdefault(size.group(1), []).append((msrp, price))
    rows = []
    for storage, pairs in colors.items():
        msrp, price = Counter(pairs).most_common(1)[0][0]
        rows.append({"model": model, "storage": storage, "msrp": max(msrp, price),
                     "price": price, "lowest": min(p for _, p in pairs)})
    return sorted(rows, key=lambda x: x["msrp"])


def track(history, rows, keys, date):
    """One line per unchanged stretch: {**row, first, last}. A new value
    starts a new line, so every price move keeps its date."""
    latest = {}
    for line in history:
        latest[tuple(line[k] for k in keys)] = line
    for row in rows:
        line = latest.get(tuple(row[k] for k in keys))
        if line and all(line.get(k) == v for k, v in row.items()):
            line["last"] = date
        elif line and line["first"] == date:
            line.update(row)  # same-day rerun: the later reading stands
        else:
            history.append({**row, "first": date, "last": date})
    return history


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
    status, body = fetcher(APPLE_LIST_URL)
    print(f"Apple list: HTTP {status} bytes {len(body)}")
    for url in apple_routes(body if status == 200 else ""):
        sleep(SPACING_SECONDS)
        status, page = fetcher(url)
        found = parse_products(page) if status == 200 else []
        print(f"Apple {url.rsplit('/', 1)[1]}: HTTP {status} products {len(found)}")
        products += [f for f in found if f["model"] not in {x["model"] for x in products}]
    table = parse_trade_in_table(pages["tradeIn"])
    if not products and not table:
        return None
    try:
        values = apple_trade_values(fetcher, sleep)
    except Exception as exc:
        print(f"Apple estimator FAILED ({exc})")
        values = []
    print(f"Apple estimator: {len(values)} values")
    return {
        "channel": "manufacturer",
        "brand": "Apple",
        "observedDate": date,
        "stale": False,
        "products": products,
        "tradeIn": {"perModelTable": table,
                    "maxCredit": max((r["maxCredit"] for r in table), default=None)},
        "tradeInValues": [{"brand": "Apple", **v} for v in values],
        "prices": [{"brand": "Apple", "model": p["model"], "storage": "",
                    "msrp": p["listPriceFrom"], "price": p["listPriceFrom"]}
                   for p in products],
        "financing": parse_financing(pages["buy"]),
        "carrierLinkedOffers": parse_carrier_offers(pages["carrierOffers"]),
        "source": {"type": "public_page", "urls": APPLE_ROUTES},
    }


def _amounts(pattern, text):
    return [int(a.replace(",", "")) for a in re.findall(pattern, text, re.I)]



def _model_matches(product_name, model):
    """True only when a JSON-LD product name is the queried model.

    First runner collection (2026-12-30) showed S26+/FE buy pages
    carrying a base "Galaxy S26" JSON-LD product; accepting it stored
    the wrong price as fact. Mismatched products are dropped (price
    stays unknown) and recorded in diagnostics instead.
    """
    def norm(x):
        return re.sub(r"[^a-z0-9+]+", " ", x.lower()).strip()
    name, want = norm(product_name), norm(model)
    want = want.replace("galaxy ", "")
    if want not in name:
        return False
    # Base S26 must not match S26+/Ultra/FE product names and vice versa.
    for suffix in ("ultra", "fe", "+"):
        if (suffix in name) != (suffix in want):
            return False
    return True


def _embedded_json_prices(buy_html, model):
    """Prices from embedded JSON data blocks (__NEXT_DATA__ etc.).

    Samsung buy pages are JS-rendered; the static HTML may carry the
    real offer data in application/json blocks even when JSON-LD only
    holds one representative product. Only prices in a block that
    also names the queried model are accepted.
    """
    prices = []
    blocks = 0
    for match in re.finditer(
            r'<script[^>]+(?:application/json|__NEXT_DATA__)[^>]*>(.*?)</script>',
            buy_html, re.S | re.I):
        blocks += 1
        blob = match.group(1)
        if not _model_matches(blob[:200000], model) and model.split()[-1].lower() not in blob.lower():
            continue
        for val in re.findall(
                r'"(?:price|salePrice|listPrice|retailPrice|msrp)"\s*:\s*"?([0-9]{3,4}(?:\.[0-9]{2})?)"?',
                blob):
            prices.append(float(val))
    return prices, blocks


def _embedded_script_offers(buy_html):
    """Trade-in amounts from embedded script JSON (AEM buy pages).

    Verified on samsung.com/ca 2026-12-30 (same platform as US): the
    buy page embeds a large text/javascript block whose JSON carries
    services[{"serviceType":"TRADE-IN", optionItems titles like
    "Save up to $1,153.00 on Galaxy S26 Ultra with eligible device
    trade-in"}] and offer-banner foldTitle text. _text() strips
    scripts, so headline regexes over visible text never see these
    amounts; scan script bodies directly, unescaping \\u003c-style
    sequences first. Returns (amounts, script_blocks_scanned).
    """
    amounts = []
    blocks = 0
    for match in re.finditer(r"<script[^>]*>(.*?)</script>",
                             buy_html, re.S | re.I):
        blob = match.group(1)
        if "trade" not in blob.lower():
            continue
        blocks += 1
        decoded = blob.encode("utf-8", "replace").decode(
            "unicode_escape", "replace")
        text = _text(decoded)
        amounts += _amounts(
            r"save up to \$([0-9,]+)(?:\.[0-9]{2})?[^.]{0,80}trade[- ]?in",
            text)
        amounts += _amounts(
            r"\$([0-9,]+)(?:\.[0-9]{2})?[^.]{0,80}with eligible device "
            r"trade[- ]?in", text)
        amounts += _amounts(
            r"up to \$([0-9,]+)(?:\.[0-9]{2})?\s+(?:instant\s+)?"
            r"trade[- ]?in credit", text)
    return amounts, blocks


def _keyword_excerpts(text, keywords, limit=3):
    excerpts = []
    low = text.lower()
    for kw in keywords:
        idx = low.find(kw)
        while idx != -1 and len(excerpts) < limit:
            excerpts.append(text[max(0, idx - 120):idx + 220].strip())
            idx = low.find(kw, idx + len(kw))
    return excerpts

def parse_samsung_buy(buy_html, model):
    """One Samsung buy page: JSON-LD price, headline trade-in credit,
    no-trade-in discount, financing and carrier-linked excerpts.

    Headline wording seen in public offer terms (2026-12): "up to $720
    instant trade-in credit", "$350 off" without trade-in, Samsung
    Financing 0% APR installments. Every field is optional; raw
    excerpts are kept so the first runner collection can be audited.
    """
    text = _text(buy_html)
    all_products = parse_products(buy_html)
    products = [pr for pr in all_products
                if _model_matches(pr["model"], model)]
    embedded_prices, embedded_blocks = _embedded_json_prices(buy_html, model)
    if not products and embedded_prices:
        products = [{"model": model, "listPriceFrom": min(embedded_prices),
                     "listPriceTo": max(embedded_prices),
                     "source": "embedded-json"}]
    trade_credits = _amounts(
        r"up to \$([0-9,]+)(?:\s+instant)?\s+trade[- ]?in credit", text)
    trade_credits += _amounts(
        r"get (?:up to )?\$([0-9,]+) off[^.]{0,80}trade[- ]?in", text)
    trade_credits += _amounts(
        r"\$([0-9,]+)(?:\.00)?\s+instant trade[- ]?in credit", text)
    trade_credits += _amounts(
        r"trade[- ]?in[^.]{0,60}?(?:up to )?\$([0-9,]+)(?:\.00)?\s+"
        r"(?:instant )?credit", text)
    script_credits, script_blocks = _embedded_script_offers(buy_html)
    trade_credits += script_credits
    no_trade = _amounts(
        r"(?:up to )?\$([0-9,]+) off[^.]{0,60}(?:no trade[- ]?in|without "
        r"(?:a )?trade[- ]?in)", text)
    no_trade += _amounts(
        r"no trade[- ]?in[^.]{0,60}(?:up to )?\$([0-9,]+)(?:\s+off|\s+"
        r"(?:instant )?samsung credit)", text)
    financing = None
    if "0% APR" in text:
        term = re.search(r"(\d{2})\s*(?:monthly payments|months|mo\.)[^.]{0,60}"
                         r"0% APR|0% APR[^.]{0,60}(\d{2})\s*(?:monthly|months)"
                         r"|0% APR for (\d{2}) months", text, re.I)
        months = None
        if term:
            months = int(term.group(1) or term.group(2) or term.group(3))
        financing = {"aprNote": "Samsung Financing 0% APR",
                     "termMonths": months}
    carrier_excerpts = []
    for match in re.finditer(
            r"[^.]*(?:Verizon|AT&T|T-Mobile)[^.]*"
            r"(?:bill credits?|carrier)[^.]*\.", text, re.I):
        excerpt = match.group(0).strip()
        if excerpt not in carrier_excerpts:
            carrier_excerpts.append(excerpt[:600])
        if len(carrier_excerpts) >= 6:
            break
    return {
        "model": model,
        "products": products,
        "skuPrices": samsung_sku_prices(buy_html, model),
        "tradeInCreditUpTo": max(trade_credits) if trade_credits else None,
        "noTradeInDiscountUpTo": max(no_trade) if no_trade else None,
        "financing": financing,
        "carrierLinkedExcerpts": carrier_excerpts,
        "diagnostics": {
            "jsonLdProductNames": [pr["model"] for pr in all_products],
            "matchedProducts": len(products),
            "embeddedJsonBlocks": embedded_blocks,
            "embeddedPrices": embedded_prices[:10],
            "scriptOfferBlocks": script_blocks,
            "scriptTradeInCredits": sorted(set(script_credits)),
            "tradeInExcerpts": _keyword_excerpts(
                text, ["trade-in credit", "trade in credit"]),
            "financingExcerpts": _keyword_excerpts(text, ["0% apr"]),
        },
    }


def parse_samsung_trade_in(trade_html):
    """Standalone trade-in page: per-device 'up to $X' values.

    Tries the Apple-style table parse first, then device-name/amount
    proximity in page text (Galaxy/iPhone/Pixel model followed within
    a short window by an up-to amount). Returns [] when neither works,
    which the caller treats as parse failure, not as zero values.
    """
    rows = parse_trade_in_table(trade_html)
    if rows:
        return rows
    text = _text(trade_html)
    rows = []
    seen = set()
    device = (r"((?:Galaxy\s+(?:S\d{2}(?:\s*(?:Ultra|\+|FE))?|"
              r"Z\s+(?:Fold|Flip)\s*\d+|Note\s*\d+(?:\s*Ultra)?)|"
              r"iPhone\s+\d+(?:\s*(?:Pro Max|Pro|Plus|mini))?|"
              r"Pixel\s+\d+(?:\s*(?:Pro XL|Pro|a))?))")
    for match in re.finditer(
            device + r"[^$]{0,80}?(?:up to )?\$([0-9,]+)(?:\.00)?",
            text, re.I):
        name = re.sub(r"\s+", " ", match.group(1)).strip()
        if name.lower() in seen:
            continue
        seen.add(name.lower())
        rows.append({"device": name,
                     "maxCredit": int(match.group(2).replace(",", "")),
                     "category": "standalone trade-in"})
    return rows


def parse_partner_values(body):
    """[{device, condition, value}]: the most a phone fetches in good shape."""
    try:
        devices = json.loads(body).get("popularDevices") or []
    except (ValueError, AttributeError):
        return []
    return [{"device": d["deviceModelName"], "condition": "good",
             "value": float(d["initialTradeInOffer"])}
            for d in devices
            if d.get("deviceModelName") and d.get("initialTradeInOffer")]


def collect_samsung(date, fetcher=fetch, sleep=time.sleep):
    """Returns the Samsung manufacturer record, or None if unusable.

    One GET per buy route plus the trade-in page. A record needs at
    least one parsed product price or trade-in value; route statuses
    are recorded either way by the caller via the returned record or
    the preserved previous section.
    """
    routes = []
    models = []
    status, body = fetcher(SAMSUNG_LIST_URL)
    print(f"Samsung list: HTTP {status} bytes {len(body)}")
    sleep(SPACING_SECONDS)
    buy_routes = samsung_routes(body if status == 200 else "")
    for model, url in buy_routes.items():
        status, body = fetcher(url)
        print(f"Samsung buy {model}: HTTP {status} bytes {len(body)}")
        routes.append({"route": f"buy:{model}", "url": url, "status": status})
        if status == 200 and body:
            models.append(parse_samsung_buy(body, model))
        sleep(SPACING_SECONDS)
    status, body = fetcher(SAMSUNG_TRADE_IN_URL)
    print(f"Samsung tradeIn: HTTP {status} bytes {len(body)}")
    routes.append({"route": "tradeIn", "url": SAMSUNG_TRADE_IN_URL,
                   "status": status})
    sleep(SPACING_SECONDS)
    standalone = parse_samsung_trade_in(body) if status == 200 and body else []
    status, body = fetcher(SAMSUNG_PARTNER_URL)
    values = parse_partner_values(body) if status == 200 else []
    print(f"Samsung partner values: HTTP {status} devices {len(values)}")
    routes.append({"route": "partnerValues", "url": SAMSUNG_PARTNER_URL,
                   "status": status})
    # TIV time series rows: headline credit toward each new model,
    # plus standalone per-old-device values when the page yields them.
    table = [{"device": f"toward {m['model']}",
              "maxCredit": m["tradeInCreditUpTo"],
              "category": "instant trade-in credit"}
             for m in models if m["tradeInCreditUpTo"] is not None]
    table += standalone
    has_price = any(m["products"] for m in models)
    if not has_price and not table:
        return None
    return {
        "channel": "manufacturer",
        "brand": "Samsung",
        "observedDate": date,
        "stale": False,
        "models": models,
        "prices": [{"brand": "Samsung", **p} for m in models for p in m["skuPrices"]],
        "tradeInValues": [{"brand": "Samsung", **v} for v in values],
        "tradeIn": {"perModelTable": table,
                    "maxCredit": max((r["maxCredit"] for r in table),
                                     default=None)},
        "routes": routes,
        "source": {"type": "public_page",
                   "urls": {"buy": buy_routes,
                            "tradeIn": SAMSUNG_TRADE_IN_URL}},
    }


GOOGLE_LIST_URL = "https://store.google.com/us/category/phones?hl=en-US"
MOTOROLA_SITEMAP_URL = "https://www.motorola.com/us/en/sitemap.xml"


def google_sku_prices(config_html):
    """[{model, storage, msrp, price}] from a Pixel configuration page. Each
    storage button names its own phone, so Pro and Pro XL stay apart."""
    rows = {}
    for match in re.finditer(
            r'data-variant-selection="_(pixel_[a-z0-9_]+?)_(\d+[gt]b)_[a-z_]+"'
            r'(?:(?!data-variant-selection=).)*?data-test="(storage_)?selection_panel"'
            r'[^>]*>(.*?)</button>', config_html, re.S):
        prices = [float(p.replace(",", ""))
                  for p in re.findall(r"\$([\d,]+(?:\.\d\d)?)", match.group(4))]
        name = re.match(r"pixel_\d+[a-z]?(?:_pro)?(?:_fold|_xl)?", match.group(1))
        if not prices or not name:
            continue
        model = " ".join("XL" if w == "xl" else w if w[0].isdigit() else w.title()
                         for w in name.group(0).split("_"))
        storage = match.group(2).upper()
        row = {"model": model, "storage": storage,
               "msrp": max(prices), "price": min(prices)}
        if match.group(3):
            rows[model, storage] = row
        else:  # the phone button: starting price of the size it opens with
            rows.setdefault((model, storage), row)
    return list(rows.values())


def google_trade_example(product_html):
    """The store's own example, e.g. $540 toward Pixel 11 Pro for a Pixel 10
    Pro. Values for other phones need a Google sign-in, so they stay out."""
    rows = {}
    for amount, new, old in re.findall(
            r"\$([\d,]+) estimated trade in value for (?:Google )?"
            r"(Pixel [\w ]+?) based on trade in value of ([\w+ ]+?) device",
            product_html):
        rows[new] = {"device": f"toward {new}", "oldDevice": old,
                     "maxCredit": float(amount.replace(",", "")),
                     "category": "typical trade-in, good condition"}
    return list(rows.values())


def collect_google(date, fetcher=fetch, sleep=time.sleep):
    status, body = fetcher(GOOGLE_LIST_URL)
    slugs = sorted(set(re.findall(r"/(?:product|config)/(pixel_\d+[a-z_]*)", body)))
    print(f"Google list: HTTP {status} phones {len(slugs)}")
    prices, table = [], []
    for slug in slugs:
        for kind, parse, out in (("config", google_sku_prices, prices),
                                 ("product", google_trade_example, table)):
            sleep(SPACING_SECONDS)
            status, page = fetcher(
                f"https://store.google.com/us/{kind}/{slug}?hl=en-US")
            found = parse(page) if status == 200 else []
            print(f"Google {kind} {slug}: HTTP {status} rows {len(found)}")
            out += found
    return _store_record("Google", date, prices, table, GOOGLE_LIST_URL)


def motorola_price(page_html):
    """List and sale price of a phone that is in stock, or None."""
    def meta(name):
        found = re.search(rf'<meta name="{name}" content="([^"]*)"', page_html)
        return found.group(1).strip() if found else ""

    name = next((p["model"] for p in parse_products(page_html)), "")
    if (meta("productstatus") != "Available" or not name
            or not meta("productprice")):
        return None
    msrp = float(meta("productprice"))
    model = re.sub(r"^motorola ", "", name, flags=re.I).replace(" - ", " ").strip()
    model = {"RAZRPLUS2025": "razr+ 2025"}.get(model, model)
    # The crystal edition has its own page and price but the plain phone's name.
    if "swarovski" in meta("title").lower() and "swarovski" not in model.lower():
        model += " Swarovski"
    # Pages that open on no particular variant leave hard_drive empty and state
    # the starting price, which is the smallest size on offer.
    sizes = re.findall(r'MOTO_INTERNAL_STORAGE\\?",\s*\\?"name\\?":\s*\\?"(\d+) ?([GT])B',
                       page_html)
    smallest = min(sizes, key=lambda s: int(s[0]) * (1024 if s[1] == "T" else 1),
                   default=None)
    return {"model": model, "msrp": msrp,
            "storage": meta("hard_drive").replace(" ", "")
            or (f"{smallest[0]}{smallest[1]}B" if smallest else ""),
            "price": float(meta("productpromotionprice") or msrp)}


def collect_motorola(date, fetcher=fetch, sleep=time.sleep):
    status, body = fetcher(MOTOROLA_SITEMAP_URL)
    urls = sorted(set(re.findall(
        r"<loc>\s*(https://www\.motorola\.com/us/en/p/phones/[^<\s]+)", body)))
    print(f"Motorola sitemap: HTTP {status} phones {len(urls)}")
    prices = []
    for url in urls:
        sleep(SPACING_SECONDS)
        status, page = fetcher(url)
        row = motorola_price(page) if status == 200 else None
        print(f"Motorola {url.rsplit('/', 2)[1]}: HTTP {status} {row and row['price']}")
        if row:
            prices.append(row)
    return _store_record("Motorola", date, prices, [], MOTOROLA_SITEMAP_URL)


def _store_record(brand, date, prices, table, url):
    if not prices:
        return None
    base = {}
    for row in sorted(prices, key=lambda x: x["msrp"]):
        base.setdefault(row["model"], row)
    return {
        "channel": "manufacturer", "brand": brand, "observedDate": date,
        "stale": False,
        "products": [{"model": m, "listPriceFrom": r["msrp"]}
                     for m, r in base.items()],
        "prices": [{"brand": brand, **r} for r in prices],
        "tradeIn": {"perModelTable": table,
                    "maxCredit": max((r["maxCredit"] for r in table), default=None)},
        "source": {"type": "public_page", "urls": {"list": url}},
    }


def _apply_record(dataset, brand, record, date):
    manufacturers = dataset.setdefault("manufacturers", {})
    if record is not None:
        manufacturers[brand] = record
        # One history row per (date, brand): Apple and Samsung share
        # the tradeInHistory list and must not wipe each other.
        history = [h for h in dataset.get("tradeInHistory", [])
                   if not (h.get("date") == date and h.get("brand") == brand)]
        history.append({"date": date, "brand": brand,
                        "perModelTable": record["tradeIn"]["perModelTable"]})
        history.sort(key=lambda h: (h["date"], h["brand"]))
        dataset["tradeInHistory"] = history
        for name, keys in (("prices", ("brand", "model", "storage")),
                           ("tradeInValues", ("brand", "device", "condition"))):
            field = "priceHistory" if name == "prices" else "tradeInValueHistory"
            dataset[field] = track(dataset.get(field, []), record.pop(name, []),
                                   keys, date)
    elif brand in manufacturers and not manufacturers[brand].get("probeOnly"):
        # Preserve the previous section with its own observedDate.
        manufacturers[brand]["stale"] = True
    else:
        # No real previous section (missing, or only the old Samsung
        # status probe): keep an explicit stale placeholder, never a
        # fresh date on empty data.
        manufacturers[brand] = {"channel": "manufacturer", "brand": brand,
                                "observedDate": None, "stale": True,
                                "products": [],
                                "tradeIn": {"perModelTable": []}}


def update_dataset(previous, apple_record, samsung_record, date, others=None):
    dataset = previous or {"meta": {}, "manufacturers": {}, "tradeInHistory": []}
    _apply_record(dataset, "Apple", apple_record, date)
    _apply_record(dataset, "Samsung", samsung_record, date)
    for brand, record in (others or {}).items():
        _apply_record(dataset, brand, record, date)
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
    def run(collect):
        try:
            return collect(date)
        except Exception as exc:
            print(f"{collect.__name__} FAILED ({exc}); preserving previous")
            return None

    # Four different sites: side by side, each still one request at a time.
    with ThreadPoolExecutor(max_workers=4) as pool:
        apple_record, samsung_record, google_record, motorola_record = pool.map(
            run, (collect_apple, collect_samsung, collect_google, collect_motorola))
    dataset = update_dataset(previous, apple_record, samsung_record, date,
                             {"Google": google_record, "Motorola": motorola_record})
    DATA.mkdir(parents=True, exist_ok=True)
    DATASET.write_text(json.dumps(dataset, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    MIRROR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DATASET, MIRROR / "manufacturer-direct.json")
    stage_for_workflow_commit()
    apple = dataset["manufacturers"]["Apple"]
    samsung = dataset["manufacturers"]["Samsung"]
    print(f"manufacturer direct checked {date}; Apple stale={apple.get('stale')} "
          f"products={len(apple.get('products', []))} "
          f"tradeInRows={len(apple['tradeIn']['perModelTable'])}; "
          f"Samsung stale={samsung.get('stale')} "
          f"models={len(samsung.get('models', []))} "
          f"tradeInRows={len(samsung['tradeIn']['perModelTable'])}; "
          + "; ".join(f"{b} stale={dataset['manufacturers'][b].get('stale')} "
                      f"models={len(dataset['manufacturers'][b]['products'])}"
                      for b in ("Google", "Motorola")))
    return 0


if __name__ == "__main__":
    sys.exit(main())
