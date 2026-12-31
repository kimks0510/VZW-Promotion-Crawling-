"""Canada collection: Bell + Telus + Rogers + Samsung CA/Apple CA.

Bell device listing is SSR. Telus returns 403 from the Muse VM but
200 with __NEXT_DATA__ on the GitHub runner (2026-12-30 probe), so
Telus cards parse from initialState.products.all[].variants[].price
(runner diagnostics 2026-12-30): msrp,
financing.installment.amountAfterDiscounts is the headline monthly
(Bring-It-Back-applied when promotionalDiscount.amount, the
upfront savings, is positive; plain Easy Payment keep monthly
when it is zero), and buyout comes only from an explicit BIB leaf
or variant.promotions, never derived from upfront savings. Rogers static HTML is an Angular shell, but its public catalog API
(local/devices/search?activityType=NAC, applicationid/lang/province
headers from the public bundle, no auth) returns headline pricing:
regularAmount, rvAmount (Save & Return residual), monthly
installment and tierCode per device (verified 2026-12-30, ON).
That is one headline offer per device, not the plan-tier matrix.
Samsung CA buy pages open locally and reuse the US Samsung parser
(PR #28 embedded-script offers); S26+/S26 FE buy slugs 404 on
samsung.com/ca (2026-12-30), so only verified models are collected.
Apple CA Trade In table is parsed into the manufacturer section.
Return-program monthly (Flex/Bring-It-Back/Save & Return) and buyout
stay separate from any keep/own monthly, never merged.

Data lives under public/data/ca/ (mirror public/downloads/ca/) so US
paths are untouched. currency CAD fixed, country CA on every record.
Failure isolation: previous sections preserved stale with their own
observedDate; both copies self-staged. Wired via update_history hook.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import urllib.robotparser
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data" / "ca"
MIRROR = ROOT / "public" / "downloads" / "ca"
DATASET = DATA / "canada.json"
UA = "VZW-Promotion-Crawling canada check (public pages only)"
SPACING_SECONDS = 2.0

BELL_URL = "https://www.bell.ca/Accessibility_services/Mobile_handsets"
TELUS_URLS = [
    "https://www.telus.com/en/mobility/devices/category/phones",
    "https://www.telus.com/en/mobility/phones",
]
ROGERS_URL = "https://www.rogers.com/phones"
ROGERS_API_URL = ("https://www.rogers.com/api/catalogds/v1/local/"
                  "devices/search?activityType=NAC")
ROGERS_HEADERS = {"applicationid": "rogers.com", "lang": "en",
                  "province": "ON", "Accept": "application/json"}
APPLE_CA_URL = "https://www.apple.com/ca/shop/trade-in"
# Verified live 2026-12-30 from VM: Ultra/S26/Fold8/Flip8 200 with
# JSON-LD variant prices + script trade-in credits; S26+/S26 FE buy
# slugs 404 on samsung.com/ca, so they are not collected (unknown,
# not fabricated).
SAMSUNG_CA_BUY_ROUTES = {
    "Galaxy S26 Ultra":
        "https://www.samsung.com/ca/smartphones/galaxy-s26-ultra/buy/",
    "Galaxy S26": "https://www.samsung.com/ca/smartphones/galaxy-s26/buy/",
    "Galaxy Z Fold8":
        "https://www.samsung.com/ca/smartphones/galaxy-z-fold8/buy/",
    "Galaxy Z Flip8":
        "https://www.samsung.com/ca/smartphones/galaxy-z-flip8/buy/",
}
SAMSUNG_CA_TRADE_IN_URL = "https://www.samsung.com/ca/trade-in/"


def fetch(url, timeout=30, headers=None):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Language": "en-CA",
                      **(headers or {})})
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


_USED_RE = re.compile(r"pre-?owned|occasion|certified|refurb|used|cpo", re.I)


def add_keep_program(cards):
    """Monthly to keep the phone (EIP) for every return-program (RV) card.

    RV finances the price less the residual; keeping the phone finances the
    residual too: EIP = RV monthly + residual / term. Rogers' own breakdown is
    (full price - Save & Return - credit) / 24. Checked 2026-12-30: Bell and
    Rogers both give 112.50 for Z Fold8 Ultra. Marked derived, never presented
    as a quoted price; no residual means no figure."""
    for card in cards:
        rp = card.get("returnProgram") or {}
        if (card.get("keepMonthly") is not None or rp.get("monthly") is None
                or rp.get("buyout") is None):
            continue
        term = rp.get("termMonths") or 24
        monthly = round(rp["monthly"] + rp["buyout"] / term, 2)
        if card.get("retail") and monthly > card["retail"] / term + 0.05:
            continue  # would cost more than the full price: inputs disagree
        card["keepProgram"] = {"name": "EIP", "monthly": monthly,
                               "termMonths": term, "derived": True}
    return cards


def parse_bell_cards(page_html):
    """Bell SSR device cards: model, Flex monthly, term, buyout, plan floor.

    Card text shape (2026-12-30): "<model> $0 down $25 24 monthly
    payments ... Requires an eligible 2-year rate plan starting at
    $90.00/mo ... At the end of the 2-year term, pay $960.00 (0% APR)
    or return your phone". Flex monthly is a return-program price;
    buyout is separate and never merged into an own-it monthly.
    """
    cards = []
    titles = list(re.finditer(r'<h3 class="small-title">([^<]+)</h3>',
                               page_html))
    for i, title in enumerate(titles):
        end = titles[i + 1].start() if i + 1 < len(titles) else len(page_html)
        text = _text(page_html[title.start():end])
        # The product link precedes the title and is the only place Bell says
        # a phone is pre-owned.
        links = re.findall(r'href="(/Accessibility_services/Products/[^"?]+)',
                           page_html[max(0, title.start() - 6000):title.start()])
        used = bool(links and _USED_RE.search(links[-1]))
        monthly = re.search(
            r"\$\s*([0-9]+(?:\s*\.[0-9]{2})?)\s+(\d{2})\s+monthly payments",
            text)
        if not monthly:
            continue
        buyout = re.search(r"pay \$([0-9,]+(?:\.[0-9]{2})?) \(0% APR\)", text)
        plan = re.search(r"rate plan starting at \$([0-9]+(?:\.[0-9]{2})?)/mo",
                         text)
        down = re.search(r"\$\s*([0-9]+(?:\.[0-9]{2})?)\s+down", text)
        # Full (retail) price and the stated 24-month saving sit in the
        # same card text: "full price: $ 2,370 NOW SAVE $ 1,682.64 Over
        # 24 months on SmartPay vs. our device full price ...".
        full = re.search(
            r"full price:\s*\$\s*([0-9,]+(?:\s*\.[0-9]{2})?)", text)
        save = re.search(
            r"NOW SAVE\s*\$\s*([0-9,]+(?:\s*\.[0-9]{2})?)", text)
        cards.append({
            "country": "CA", "currency": "CAD", "carrier": "Bell",
            "model": re.sub(r"\s+", " ", title.group(1)).strip(),
            "condition": "Preowned" if used else "New",
            "retail": (float(full.group(1).replace(",", "").replace(" ", ""))
                       if full else None),
            "saveOverTerm": (float(save.group(1).replace(",", "")
                                   .replace(" ", "")) if save else None),
            "sourceUrl": BELL_URL,
            "evidenceText": text[:600],
            "downPayment": float(down.group(1)) if down else None,
            # Only cards stating the Flex buyout sentence are return
            # type. The rest are SmartPay ownership ("monthly price
            # before discount" x term ~= full price); labelling them
            # Flex left buyout 미확인 on 22/39 cards (2026-12-30).
            "returnProgram": ({
                "name": "Flex Option",
                "monthly": float(monthly.group(1).replace(" ", "")),
                "termMonths": int(monthly.group(2)),
                "buyout": float(buyout.group(1).replace(",", "")),
            } if buyout else None),
            "keepMonthly": (None if buyout else
                            float(monthly.group(1).replace(" ", ""))),
            "planMonthlyFrom": float(plan.group(1)) if plan else None,
        })
    # Dedupe by model, keep first.
    seen, out = set(), []
    for card in cards:
        if (card["model"], card["condition"]) not in seen:
            seen.add((card["model"], card["condition"]))
            out.append(card)
    return out


def parse_apple_ca_trade_in(page_html):
    rows = []
    for table in re.finditer(r"<table.*?</table>", page_html, re.S | re.I):
        for row in re.finditer(r"<tr[^>]*>(.*?)</tr>", table.group(0),
                               re.S | re.I):
            cells = [_text(c) for c in re.findall(
                r"<t[dh][^>]*>(.*?)</t[dh]>", row.group(1), re.S | re.I)]
            if len(cells) < 2:
                continue
            amount = re.search(r"Up to \$([0-9,]+)", cells[1])
            if amount and cells[0] and cells[0].lower() != "your device":
                rows.append({"device": cells[0],
                             "maxCredit": int(amount.group(1).replace(",", "")),
                             "currency": "CAD"})
    return rows


def probe_route(name, url, fetcher=fetch):
    status, body = fetcher(url)
    print(f"Canada probe {name}: HTTP {status} bytes {len(body)}")
    return {
        "site": name, "url": url, "status": status, "bytes": len(body),
        "hasNextData": "__NEXT_DATA__" in body,
        "hasJsonLd": "application/ld+json" in body,
        "priceSnippets": re.findall(r"\$[0-9,]+\.[0-9]{2}", body)[:5],
    }, body



_MODEL_RE = re.compile(
    r"(Galaxy\s+(?:S\d{2}(?:\s*(?:Ultra|\+|FE))?|Z\s+(?:Fold|Flip)\s*\d+)|"
    r"iPhone\s+\d+(?:\s*(?:Pro Max|Pro|Plus|Air|e))?|"
    r"Pixel\s+\d+(?:\s*(?:Pro XL|Pro|a))?)", re.I)
_FIELD_PATTERNS = {
    "returnMonthly": r"bring|bib|return",
    "keepMonthly": r"keep|easy.?payment|financing|monthly",
    "retail": r"retail|full.?price|msrp|outright|regular.?price",
    "buyout": r"buyout|deferred|balloon|remaining|bib.?amount|bring.?it.?back.?amount",
    "termMonths": r"term|months",
    "plan": r"plan.?name|eligible.?plan|rate.?plan",
}


def _num(value):
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, str):
        m = re.search(r"\$?\s*([0-9,]+(?:\.[0-9]{1,2})?)", value)
        if m:
            return float(m.group(1).replace(",", ""))
    return None


def _amount(value, lo, hi):
    """Normalize a JSON amount; cents values (>hi, /100 in range) scaled."""
    n = _num(value)
    if n is None:
        return None
    if lo <= n <= hi:
        return n
    if lo <= n / 100 <= hi:
        return n / 100
    return None


def _walk(node, path=""):
    if isinstance(node, dict):
        yield path, node
        for k, v in node.items():
            yield from _walk(v, f"{path}.{k}")
    elif isinstance(node, list):
        for i, v in enumerate(node[:200]):
            yield from _walk(v, f"{path}[{i}]")


def _flatten_numbers(node, prefix=""):
    """Numeric leaves of a JSON node as {dotted.key.path: float}."""
    out = {}
    if isinstance(node, dict):
        for k, v in node.items():
            out.update(_flatten_numbers(v, f"{prefix}.{k}" if prefix else k))
    elif isinstance(node, list):
        for i, v in enumerate(node[:20]):
            out.update(_flatten_numbers(v, f"{prefix}[{i}]"))
    elif isinstance(node, (int, float)) and not isinstance(node, bool):
        out[prefix] = float(node)
    elif isinstance(node, str):
        n = _num(node)
        if n is not None and re.fullmatch(r"\$?[0-9,]+(?:\.[0-9]{1,2})?", node.strip()):
            out[prefix] = n
    return out


def _telus_price_fields(price):
    """Classify a Telus variant price object (2026-12-30 schema).

    Runner diagnostics pinned the exact leaves:
    msrp, financing.installment.amountAfterDiscounts (headline
    monthly), financing.installment.duration and
    promotionalDiscount.amount (upfront savings: retail minus
    monthly x term, e.g. S26 Ultra $24/mo, save $1,904 upfront,
    retail $2,480). The headline monthly is Bring-It-Back-applied
    when upfront savings are positive; with zero savings it is the
    plain Easy Payment keep monthly. promotionalDiscount.amount is
    NOT the buyout: it bundles the promo credit with the deferred
    Bring-It-Back amount, so buyout stays unknown unless an
    explicit BIB leaf is present. Older/other shapes fall back to
    key-pattern classification plus the BIB invariant. Ambiguous
    leaves stay unassigned rather than guessed.
    """
    leaves = _flatten_numbers(price)
    # Normalize cents-denominated leaves (>3500 that /100 lands in range).
    leaves = {k: (v / 100 if v > 3500 and v / 100 <= 3500 else v)
              for k, v in leaves.items()}
    monthly_key = "financing.installment.amountAfterDiscounts"
    if monthly_key in leaves:
        monthly = leaves[monthly_key]
        upfront = leaves.get("promotionalDiscount.amount")
        term = int(leaves["financing.installment.duration"]) \
            if "financing.installment.duration" in leaves else 24
        if upfront is None and leaves.get("msrp") is not None:
            # Some variants omit the savings leaf (2026-12-30: 3 of
            # 31 cards); it is exactly retail - monthly x term.
            upfront = round(leaves["msrp"] - monthly * term, 2)
        fields = {
            "retail": leaves.get("msrp"),
            "termMonths": term,
            # Upfront savings, not a pure promo credit and not buyout.
            "upfrontSavings": upfront,
            "promoDiscount": None,
        }
        # Explicit buyout leaf only; never derive it from savings.
        for k, v in leaves.items():
            if re.search(r"(bring|bib|deferred|balloon)", k, re.I) \
                    and not re.search(r"month|payment|discount", k, re.I) \
                    and 0 < v <= 3000:
                fields["buyout"] = v
                break
        if upfront is not None and upfront > 1:
            fields["returnMonthly"] = monthly
        elif upfront is not None:
            fields["keepMonthly"] = monthly
        else:
            # No savings leaf: cannot tell BIB from keep; leave both
            # unknown rather than guessing.
            fields["headlineMonthly"] = monthly
        return fields, leaves
    fields = {}

    used = set()
    for name, pat, lo, hi, excl in (
            ("retail", r"retail|full.?price|msrp|outright|regular", 300, 3500, None),
            ("returnMonthly", r"(bring|bib).*(month|payment)|(month|payment).*(bring|bib)",
             0, 150, None),
            ("keepMonthly", r"(easy|keep|financ).*(month|payment)|(month|payment).*(easy|keep)",
             0, 200, r"bring|bib"),
            ("buyout", r"bring|bib|deferred|balloon", 0, 3000, r"month|payment"),
            ("promoDiscount", r"promotionalDiscount\.amount$|promoDiscount$",
             0, 3000, r"afterDiscounts"),
            ("termMonths", r"term|months", 12, 36, None)):
        for k, v in leaves.items():
            if k in used or (excl and re.search(excl, k, re.I)):
                continue
            if re.search(pat, k, re.I) and lo <= v <= hi:
                fields[name] = int(v) if name == "termMonths" else v
                used.add(k)
                break
    # Invariant completion: find (retail, monthly, bib) triple among
    # remaining leaves with monthly*24 + bib == retail (within $1).
    if not (fields.get("retail") and fields.get("returnMonthly")
            and fields.get("buyout") is not None):
        rest = {k: v for k, v in leaves.items() if k not in used}
        for rk, retail in rest.items():
            if not 300 <= retail <= 3500:
                continue
            for mk, monthly in rest.items():
                if mk == rk or not 0 <= monthly <= 150:
                    continue
                bib = retail - monthly * 24
                if bib < 0:
                    continue
                for bk, bv in rest.items():
                    if bk in (rk, mk) or re.search(r"discount", bk, re.I):
                        # A discount leaf is upfront savings, not buyout.
                        continue
                    if abs(bv - bib) <= 1.0:
                        fields.setdefault("retail", retail)
                        fields.setdefault("returnMonthly", monthly)
                        fields.setdefault("buyout", bv)
                        break
    return fields, leaves


def _telus_promotions_buyout(variant, diagnostics):
    """Explicit Bring-It-Back amount from variant.promotions, if any.

    The price object carries no buyout leaf (2026-12-30 diagnostics),
    so search promotions for a BIB-named numeric leaf. Record a
    small promotions sample in diagnostics to pin the shape on the
    next runner run. Returns None when nothing explicit is found;
    buyout is never derived from upfront savings.
    """
    promotions = variant.get("promotions")
    if promotions in (None, [], {}):
        return None
    if "promotionsSample" not in diagnostics:
        sample = json.dumps(promotions)[:600]
        diagnostics["promotionsSample"] = sample
    for k, v in _flatten_numbers(promotions).items():
        if re.search(r"(bring|bib)", k, re.I) \
                and not re.search(r"month|discount|save", k, re.I) \
                and 0 < v <= 3000:
            return v
    return None


def _telus_product_cards(payload, diagnostics):
    """Cards from initialState.products.all (runner-pinned schema)."""
    try:
        products = payload["props"]["pageProps"]["initialState"]["products"]["all"]
    except (KeyError, TypeError):
        return []
    if not isinstance(products, list):
        return []
    diagnostics["productCount"] = len(products)
    cards = []
    for product in products:
        if not isinstance(product, dict):
            continue
        if "productKeys" not in diagnostics:
            diagnostics["productKeys"] = sorted(product.keys())[:30]
        model = None
        for v in product.values():
            if isinstance(v, str) and len(v) < 120 and _MODEL_RE.search(v):
                model = re.sub(r"\s+", " ", v).strip()
                break
        if not model:
            continue
        condition = str(product.get("condition") or "")
        seen_conditions = diagnostics.setdefault("conditions", [])
        if condition not in seen_conditions:
            seen_conditions.append(condition)
        variants = product.get("variants") or [product]
        best = None
        for variant in variants:
            if not isinstance(variant, dict):
                continue
            if "variantKeys" not in diagnostics:
                diagnostics["variantKeys"] = sorted(variant.keys())[:30]
            price = variant.get("price") if isinstance(
                variant.get("price"), (dict, list)) else variant
            fields, leaves = _telus_price_fields(price)
            if fields.get("buyout") is None:
                fields["buyout"] = _telus_promotions_buyout(
                    variant, diagnostics)
            if "priceLeavesSample" not in diagnostics and leaves:
                diagnostics["priceLeavesSample"] = {
                    k: leaves[k] for k in list(leaves)[:25]}
            if not (fields.get("retail") or fields.get("returnMonthly")
                    or fields.get("keepMonthly")):
                continue
            fields["url"] = variant.get("redirectionUrl")
            headline = lambda f: (f.get("returnMonthly")
                                  or f.get("keepMonthly") or 999)
            if best is None or headline(fields) < headline(best):
                best = fields
        if not best:
            continue
        flags = []
        keep, ret, retail = (best.get("keepMonthly"),
                             best.get("returnMonthly"), best.get("retail"))
        if keep and retail and keep * 24 > retail + 1:
            flags.append("keepMonthly*24>retail")
        if keep and ret and ret > keep:
            flags.append("returnMonthly>keepMonthly")
        # ret*24 + buyout need not equal retail (promo credit sits
        # between them); the checkable invariant is upfront savings.
        upfront = best.get("upfrontSavings")
        if ret is not None and upfront is not None and retail \
                and abs(ret * 24 + upfront - retail) > 1.0:
            flags.append("bibMonthly*24+upfrontSavings!=retail")
        cards.append({
            "country": "CA", "currency": "CAD", "carrier": "Telus",
            "model": model,
            "condition": "Preowned" if _USED_RE.search(condition) else "New",
            "detailUrl": best.get("url"),
            "retail": retail,
            "returnProgram": {
                "name": "Bring-It-Back",
                "monthly": ret,
                "termMonths": best.get("termMonths", 24),
                "buyout": best.get("buyout"),
            },
            "keepMonthly": keep,
            "keepProgram": {"name": "Easy Payment", "monthly": keep,
                            "termMonths": best.get("termMonths", 24)},
            "upfrontSavings": best.get("upfrontSavings"),
            "promoDiscount": best.get("promoDiscount"),
            "planCondition": None,
            "flags": flags,
        })
    # Dedupe by model, keep lowest return monthly.
    by_model = {}
    for card in cards:
        key = (card["model"], card["condition"])
        cur = by_model.get(key)
        headline = lambda c: (c["returnProgram"]["monthly"]
                              or c.get("keepMonthly") or 999)
        if cur is None or headline(card) < headline(cur):
            by_model[key] = card
    return list(by_model.values())


def parse_telus_buyout(page_html):
    """Bring-It-Back amount stated on a Telus product page, plus a sample.

    Only an explicit "return it or pay $X" amount or a leaf named after the
    Bring-It-Back amount counts; the listing's savings figure mixes it with
    the promo credit and is never used. The sample shows what the page says
    when nothing matched."""
    m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
                  page_html, re.S | re.I)
    leaves = {}
    if m:
        try:
            leaves = _flatten_numbers(json.loads(m.group(1)))
        except Exception:
            leaves = {}
    # Product pages (2026-12-31) carry no __NEXT_DATA__ prices: the numbers sit
    # in escaped JSON inside other scripts.
    raw = page_html.replace('\\"', '"')
    for key, value in re.findall(
            r'"(\w*(?:bring|bib|buyout|deferred|balloon|residual)\w*)"\s*:\s*'
            r'"?\$?([0-9][0-9,]*(?:\.[0-9]+)?)\b', raw, re.I):
        leaves[f"{key}"] = float(value.replace(",", ""))
    named = {k[-120:]: v for k, v in leaves.items()
             if re.search(r"bring|bib|buyout|deferred|balloon|residual", k, re.I)}
    text = _text(page_html)
    snippets = [text[max(0, x.start() - 80):x.end() + 160]
                for x in list(re.finditer(r"Bring-It-Back", text))[:6]]
    amounts = {v for k, v in named.items()
               if re.search(r"(amount|value|buyout|balloon)$", k, re.I)
               and not re.search(r"month|discount|sav", k, re.I) and 100 < v <= 2500}
    stated = re.search(
        r"(?:return[^.$]{0,120}\bor pay|Bring-It-Back amount(?: of)?:?)\s*\$"
        r"([0-9,]+(?:\.[0-9]{2})?)", text, re.I)
    if stated:
        amounts = {float(stated.group(1).replace(",", ""))}
    return (amounts.pop() if len(amounts) == 1 else None), {
        "bytes": len(page_html), "leaves": dict(list(named.items())[:25]),
        "priceText": [text[max(0, x.start() - 60):x.end() + 40]
                      for x in list(re.finditer(r"\$\s?[0-9]", text))[:15]],
        "rawKeys": [raw[max(0, x.start() - 100):x.end() + 200] for x in list(
            re.finditer(r"bringItBack|bring-it-back|\bbib|easyPayment|installment",
                        raw, re.I))[:12]],
        "snippets": snippets}


def add_telus_buyouts(cards, diagnostics, fetcher, sleep, limit=16):
    """Read the product page of each new phone sold with Bring-It-Back."""
    todo = [c for c in cards if c["condition"] == "New" and c.get("detailUrl")
            and c["returnProgram"]["monthly"] is not None
            and c["returnProgram"]["buyout"] is None][:limit]
    if not todo:
        return
    status, rules = fetcher("https://www.telus.com/robots.txt")
    robots = urllib.robotparser.RobotFileParser()
    robots.parse(rules.splitlines())
    diagnostics["robotsStatus"] = status
    if status != 200:
        return
    diagnostics["detail"] = {}
    for card in todo:
        url = urllib.parse.urljoin("https://www.telus.com/", card["detailUrl"])
        if (urllib.parse.urlparse(url).hostname != "www.telus.com"
                or not robots.can_fetch(UA, url)):
            diagnostics["detail"][card["model"]] = {"url": url, "skipped": True}
            continue
        sleep(SPACING_SECONDS)
        status, body = fetcher(url)
        if status in (401, 403, 429):  # refused: stop, do not retry
            diagnostics["detail"][card["model"]] = {"url": url, "status": status}
            break
        buyout, sample = parse_telus_buyout(body)
        # The savings figure contains the residual, so it is the ceiling.
        if buyout is not None and buyout <= (card.get("upfrontSavings") or 0) + 1:
            card["returnProgram"]["buyout"] = buyout
        diagnostics["detail"][card["model"]] = {
            "url": url, "status": status, "buyout": buyout,
            **(sample if len(diagnostics["detail"]) < 2 else {})}


def parse_telus_next_data(page_html):
    """Telus cards from __NEXT_DATA__ JSON.

    Primary path is the runner-pinned schema
    props.pageProps.initialState.products.all[].variants[].price
    (2026-12-30 diagnostics; VM egress 403, runner 200). Leaf keys
    are classified by pattern + the BIB invariant, and diagnostics
    carry product/variant keys plus a price-leaf sample so the next
    runner run pins exact key names. The generic model-node walk
    remains as fallback if the schema moves.
    """
    m = re.search(r'<script[^>]+id="__NEXT_DATA__"[^>]*>(.*?)</script>',
                  page_html, re.S | re.I)
    diagnostics = {"hasNextData": bool(m), "keyPaths": []}
    if not m:
        return [], diagnostics
    try:
        payload = json.loads(m.group(1))
    except Exception:
        diagnostics["nextDataParseError"] = True
        return [], diagnostics
    cards = _telus_product_cards(payload, diagnostics)
    if cards:
        diagnostics["schema"] = "initialState.products.all"
        return cards, diagnostics
    diagnostics["schema"] = "generic-walk-fallback"
    cards, seen = [], set()
    for path, node in _walk(payload):
        strings = {k: v for k, v in node.items() if isinstance(v, str)}
        model = None
        for v in strings.values():
            mm = _MODEL_RE.search(v)
            if mm and len(v) < 120:
                model = re.sub(r"\s+", " ", v).strip()
                break
        blob = " ".join(strings.values())
        if ("bring" in blob.lower() or (model and "Ultra" in model)) \
                and len(diagnostics["keyPaths"]) < 20:
            diagnostics["keyPaths"].append(path)
        if not model:
            continue
        fields = {}
        for key, val in node.items():
            for name, pat in _FIELD_PATTERNS.items():
                if name == "keepMonthly" and re.search(
                        r"bring|bib|return", key, re.I):
                    continue
                if name in fields or not re.search(pat, key, re.I):
                    continue
                if name == "plan":
                    if isinstance(val, str) and len(val) < 80:
                        fields[name] = val
                elif name == "termMonths":
                    n = _num(val)
                    if n and 12 <= n <= 36:
                        fields[name] = int(n)
                elif name == "retail":
                    fields[name] = _amount(val, 300, 3500)
                elif name == "buyout":
                    fields[name] = _amount(val, 0, 1500)
                else:
                    fields[name] = _amount(val, 0, 150)
        fields = {k: v for k, v in fields.items() if v is not None}
        if not (fields.get("retail") or fields.get("returnMonthly")
                or fields.get("keepMonthly")):
            continue
        dedupe = (model, fields.get("retail"), fields.get("returnMonthly"),
                  fields.get("keepMonthly"))
        if dedupe in seen:
            continue
        seen.add(dedupe)
        flags = []
        keep, ret, retail = (fields.get("keepMonthly"),
                             fields.get("returnMonthly"), fields.get("retail"))
        if keep and retail and keep * 24 > retail + 1:
            flags.append("keepMonthly*24>retail")
        if keep and ret and ret > keep:
            flags.append("returnMonthly>keepMonthly")
        cards.append({
            "country": "CA", "currency": "CAD", "carrier": "Telus",
            "model": model,
            "retail": retail,
            "returnProgram": {
                "name": "Bring-It-Back",
                "monthly": ret,
                "termMonths": fields.get("termMonths", 24),
                "buyout": fields.get("buyout"),
            },
            "keepMonthly": keep,
            "planCondition": fields.get("plan"),
            "flags": flags,
        })
    return cards, diagnostics

def parse_rogers(page_html):
    """Rogers Save & Return cards if embedded data ever appears.

    Static HTML is an Angular shell (31KB, no prices, 2026-12-30);
    this only extracts explicit Save & Return credit/monthly/retail
    text near a model name and otherwise returns no cards, leaving
    the section probe-only with diagnostics. Never fabricated.
    """
    text = _text(page_html)
    diagnostics = {
        "bytes": len(page_html),
        "hasSaveAndReturn": "save & return" in text.lower()
        or "save and return" in text.lower(),
        "hasNextData": "__NEXT_DATA__" in page_html,
        "hasJsonLd": "application/ld+json" in page_html,
        "priceSnippets": re.findall(r"\$[0-9,]+\.[0-9]{2}", page_html)[:5],
    }
    cards = []
    for mm in _MODEL_RE.finditer(text):
        window = text[mm.start():mm.start() + 600]
        credit = re.search(
            r"Save (?:&|and) Return[^$]{0,120}\$([0-9,]+(?:\.[0-9]{2})?)",
            window, re.I)
        monthly = re.search(r"\$([0-9]+(?:\.[0-9]{2})?)\s*/\s*mo", window)
        retail = re.search(
            r"(?:retail|full price)[^$]{0,40}\$([0-9,]+(?:\.[0-9]{2})?)",
            window, re.I)
        if not (credit or monthly):
            continue
        cards.append({
            "country": "CA", "currency": "CAD", "carrier": "Rogers",
            "model": re.sub(r"\s+", " ", mm.group(1)).strip(),
            "retail": (float(retail.group(1).replace(",", ""))
                       if retail else None),
            "returnProgram": {
                "name": "Save & Return",
                "monthly": float(monthly.group(1)) if monthly else None,
                "termMonths": 24,
                "credit": (float(credit.group(1).replace(",", ""))
                           if credit else None),
                "buyout": None,
            },
            "planCondition": ("Ultimate" if "ultimate" in window.lower()
                              else None),
        })
    seen, out = set(), []
    for c in cards:
        key = (c["model"], c["returnProgram"]["monthly"],
               c["returnProgram"]["credit"])
        if key not in seen:
            seen.add(key)
            out.append(c)
    return out, diagnostics


def parse_rogers_api(body):
    """Rogers headline cards from the public catalog search API.

    rvAmount is the Save & Return residual/credit: (regular - rv)
    minus total recurring credit over the term equals the monthly
    installment (verified arithmetically 2026-12-30). One headline
    pricing per device with its tierCode; plan-tier matrix is not
    in this response and stays unknown, never inferred.
    """
    try:
        payload = json.loads(body)
    except Exception:
        return [], {"apiParseError": True}
    cards = []
    for dev in payload.get("devices") or []:
        pricing = dev.get("pricing") or {}
        if not dev.get("deviceName") or pricing.get("regularAmount") is None:
            continue
        cards.append({
            "country": "CA", "currency": "CAD", "carrier": "Rogers",
            "province": "ON",
            "model": dev["deviceName"],
            "memory": dev.get("memory"),
            "condition": ("Preowned" if _USED_RE.search(
                str(dev.get("deviceCondition") or "")) else "New"),
            "manufacturer": dev.get("manufacturer"),
            "retail": pricing.get("regularAmount"),
            # rvAmount present = Save & Return headline. Without it
            # (TIEREDHARDWARE/FINANCING tiers, financingAmount ==
            # retail) the monthly is ownership after recurring
            # credit; labelling it Save & Return left buyout/credit
            # 미확인 on 47/72 cards (2026-12-30).
            "returnProgram": ({
                "name": "Save & Return",
                "monthly": pricing.get("monthlyInstallmentAmount"),
                "termMonths": pricing.get("recurringChargePeriod", 24),
                "credit": pricing.get("rvAmount"),
                "buyout": pricing.get("rvAmount"),
            } if pricing.get("rvAmount") is not None else None),
            "keepMonthly": (None if pricing.get("rvAmount") is not None
                            else pricing.get("monthlyInstallmentAmount")),
            "monthlyStrikePrice": pricing.get("monthlyStrikePrice"),
            "recurringCreditMonthly": pricing.get("recurringCreditAmount"),
            "totalRecurringCredit": pricing.get("totalRecurringCreditAmount"),
            "financingAmount": pricing.get("financingAmount"),
            "tierCode": pricing.get("tierCode"),
            "priceTier": pricing.get("priceTier"),
            "planCondition": None,
        })
    return cards, {"apiDevices": len(payload.get("devices") or []),
                   "headlineOnly": True}


def collect_samsung_ca(date, fetcher=fetch, sleep=time.sleep):
    """Samsung CA manufacturer record via the US Samsung parser."""
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    import collect_manufacturer as cm
    routes, models = [], []
    for model, url in SAMSUNG_CA_BUY_ROUTES.items():
        status, body = fetcher(url)
        print(f"Samsung CA buy {model}: HTTP {status} bytes {len(body)}")
        routes.append({"route": f"buy:{model}", "url": url, "status": status})
        if status == 200 and body:
            models.append(cm.parse_samsung_buy(body, model))
        sleep(SPACING_SECONDS)
    status, body = fetcher(SAMSUNG_CA_TRADE_IN_URL)
    print(f"Samsung CA tradeIn: HTTP {status} bytes {len(body)}")
    routes.append({"route": "tradeIn", "url": SAMSUNG_CA_TRADE_IN_URL,
                   "status": status})
    sleep(SPACING_SECONDS)
    standalone = cm.parse_samsung_trade_in(body) if status == 200 and body else []
    table = [{"device": f"toward {m['model']}",
              "maxCredit": m["tradeInCreditUpTo"], "currency": "CAD",
              "category": "instant trade-in credit"}
             for m in models if m["tradeInCreditUpTo"] is not None]
    table += [{**r, "currency": "CAD"} for r in standalone]
    if not any(m["products"] for m in models) and not table:
        return None
    return {
        "channel": "manufacturer", "brand": "Samsung", "country": "CA",
        "currency": "CAD", "observedDate": date, "stale": False,
        "models": models,
        "tradeIn": {"perModelTable": table,
                    "maxCredit": max((r["maxCredit"] for r in table),
                                     default=None)},
        "routes": routes,
        "source": {"type": "public_page",
                   "urls": {"buy": SAMSUNG_CA_BUY_ROUTES,
                            "tradeIn": SAMSUNG_CA_TRADE_IN_URL}},
    }


def collect_canada(date, fetcher=fetch, sleep=time.sleep):
    probes = []
    # Telus: listing first, phones fallback; runner-only route.
    telus_cards, telus_diag, telus_status = [], {}, None
    for url in TELUS_URLS:
        status, body = fetcher(url)
        print(f"Canada Telus {url}: HTTP {status} bytes {len(body)}")
        telus_status = status
        probes.append({"site": "Telus", "url": url, "status": status,
                       "bytes": len(body),
                       "hasNextData": "__NEXT_DATA__" in body})
        sleep(SPACING_SECONDS)
        if status == 200 and body:
            telus_cards, telus_diag = parse_telus_next_data(body)
            if telus_cards:
                try:
                    add_telus_buyouts(telus_cards, telus_diag, fetcher, sleep)
                except Exception as exc:
                    telus_diag["detailError"] = str(exc)[:200]
                add_keep_program(telus_cards)
                break
    try:
        status, rogers_body = fetcher(ROGERS_API_URL,
                                      headers=ROGERS_HEADERS)
    except TypeError:
        status, rogers_body = fetcher(ROGERS_API_URL)
    print(f"Canada Rogers API: HTTP {status} bytes {len(rogers_body)}")
    sleep(SPACING_SECONDS)
    rogers_cards, rogers_diag = (parse_rogers_api(rogers_body)
                                 if status == 200 else ([], {}))
    add_keep_program(rogers_cards)
    if not rogers_cards:
        # Shell fallback keeps diagnostics honest if the API moves.
        s2, shell = fetcher(ROGERS_URL)
        sleep(SPACING_SECONDS)
        _, shell_diag = parse_rogers(shell) if s2 == 200 else ([], {})
        rogers_diag = {**rogers_diag, "shell": shell_diag}
    probes.append({"site": "Rogers", "url": ROGERS_API_URL,
                   "status": status, "bytes": len(rogers_body),
                   **rogers_diag})
    status, apple_html = fetcher(APPLE_CA_URL)
    print(f"Canada AppleCA: HTTP {status} bytes {len(apple_html)}")
    sleep(SPACING_SECONDS)
    probes.append({"site": "AppleCA", "url": APPLE_CA_URL, "status": status,
                   "bytes": len(apple_html)})
    apple_rows = parse_apple_ca_trade_in(apple_html) if status == 200 else []
    status, bell_html = fetcher(BELL_URL)
    print(f"Canada Bell: HTTP {status} bytes {len(bell_html)}")
    sleep(SPACING_SECONDS)
    bell_cards = (add_keep_program(parse_bell_cards(bell_html))
                  if status == 200 else [])
    try:
        samsung_ca = collect_samsung_ca(date, fetcher, sleep)
    except Exception as exc:
        print(f"Samsung CA collection FAILED ({exc}); preserving previous")
        samsung_ca = None
    return {
        "country": "CA", "currency": "CAD", "observedDate": date,
        "bell": {"stale": not bell_cards, "cards": bell_cards,
                 "observedDate": date if bell_cards else None,
                 "source": {"type": "public_page", "url": BELL_URL}},
        "telus": {"stale": not telus_cards, "cards": telus_cards,
                  "observedDate": date if telus_cards else None,
                  "diagnostics": telus_diag,
                  "source": {"type": "public_page", "urls": TELUS_URLS}},
        "rogers": {"stale": not rogers_cards, "cards": rogers_cards,
                   "observedDate": date if rogers_cards else None,
                   "probeOnly": not rogers_cards,
                   "diagnostics": rogers_diag,
                   "source": {"type": "public_api", "url": ROGERS_API_URL,
                              "province": "ON"}},
        "probes": probes,
        "manufacturers": {
            "AppleCA": {"channel": "manufacturer", "country": "CA",
                        "currency": "CAD", "stale": not apple_rows,
                        "observedDate": date if apple_rows else None,
                        "tradeIn": {"perModelTable": apple_rows}},
            "SamsungCA": samsung_ca,
        },
    }


def _preserve(previous, fresh, key, has_data):
    """Fresh section wins; empty fresh keeps previous, marked stale
    with its own observedDate (never re-stamped)."""
    if has_data(fresh.get(key)) or not previous or key not in previous:
        return fresh.get(key)
    old = previous[key]
    if isinstance(old, dict):
        old = dict(old)
        old["stale"] = True
    return old


def track_prices(previous, dataset):
    """Carry how long each card's monthly price has held.

    priceSince..lastSeen are days we saw this price, never a stated promo
    period. A change closes the old price into pastPrices."""
    def key(card):
        return (card.get("model"), card.get("memory"), card.get("condition") or "New")

    def price(card):
        return ((card.get("returnProgram") or {}).get("monthly"), card.get("keepMonthly"))

    for name in ("bell", "telus", "rogers"):
        section, old = dataset.get(name) or {}, (previous or {}).get(name) or {}
        if section.get("stale"):
            continue  # preserved cards keep the dates they had
        before = {}
        for card in old.get("cards") or []:
            before.setdefault(key(card), card)
        for card in section.get("cards") or []:
            day = section.get("observedDate")
            card.update(priceSince=day, lastSeen=day)
            prev = before.get(key(card))
            # Rows from before pre-owned phones were told apart may be another
            # item under the same name: only an unchanged price links them.
            if not prev or ("condition" not in prev and price(prev) != price(card)):
                continue
            since = prev.get("priceSince") or old.get("observedDate") or day
            past = prev.get("pastPrices") or []
            if price(prev) == price(card):
                card["priceSince"] = since
            else:
                past = past + [{
                    "from": since, "to": prev.get("lastSeen") or old.get("observedDate"),
                    "rv": price(prev)[0],
                    "eip": (prev.get("keepProgram") or {}).get("monthly") or price(prev)[1]}]
            if past:
                card["pastPrices"] = past
    return dataset


def update_dataset(previous, fresh, date):
    if not previous:
        dataset = fresh
        if dataset["manufacturers"].get("SamsungCA") is None:
            dataset["manufacturers"]["SamsungCA"] = {
                "channel": "manufacturer", "brand": "Samsung",
                "country": "CA", "currency": "CAD", "probeOnly": True,
                "stale": True, "observedDate": None,
                "tradeIn": {"perModelTable": []}}
        return dataset
    dataset = dict(fresh)
    dataset["bell"] = _preserve(previous, fresh, "bell",
                                lambda s: bool(s and s.get("cards")))
    dataset["telus"] = _preserve(previous, fresh, "telus",
                                 lambda s: bool(s and s.get("cards")))
    if not fresh.get("telus", {}).get("cards") \
            and dataset.get("telus") is not fresh.get("telus") \
            and isinstance(dataset.get("telus"), dict):
        dataset["telus"]["diagnostics"] = fresh["telus"]["diagnostics"]
    dataset["rogers"] = _preserve(previous, fresh, "rogers",
                                  lambda s: bool(s and s.get("cards")))
    if not fresh.get("rogers", {}).get("cards") and "rogers" in fresh:
        # Keep latest probe diagnostics visible even when preserving.
        base = dict(dataset["rogers"] or {})
        base["diagnostics"] = fresh["rogers"]["diagnostics"]
        base["probeOnly"] = not base.get("cards")
        base["stale"] = True
        dataset["rogers"] = base
    manufacturers = dict(fresh.get("manufacturers") or {
        "AppleCA": {"stale": True, "tradeIn": {"perModelTable": []}},
        "SamsungCA": None})
    prev_m = previous.get("manufacturers", {})
    if not manufacturers["AppleCA"]["tradeIn"]["perModelTable"] \
            and prev_m.get("AppleCA", {}).get("tradeIn", {}).get("perModelTable"):
        old = dict(prev_m["AppleCA"])
        old["stale"] = True
        manufacturers["AppleCA"] = old
    if manufacturers.get("SamsungCA") is None:
        old = prev_m.get("SamsungCA")
        if old and not old.get("probeOnly"):
            old = dict(old)
            old["stale"] = True
            manufacturers["SamsungCA"] = old
        else:
            manufacturers["SamsungCA"] = old or {
                "channel": "manufacturer", "brand": "Samsung",
                "country": "CA", "currency": "CAD", "probeOnly": True,
                "stale": True, "observedDate": None,
                "tradeIn": {"perModelTable": []}}
    dataset["manufacturers"] = manufacturers
    dataset["lastCheckedDate"] = date
    return dataset


def stage_for_workflow_commit():
    if os.environ.get("GITHUB_ACTIONS") != "true":
        return
    try:
        subprocess.run(
            ["git", "add", str(DATASET.relative_to(ROOT)),
             str((MIRROR / "canada.json").relative_to(ROOT))],
            cwd=ROOT, check=True, capture_output=True, text=True)
        print("canada staged for workflow commit")
    except Exception as exc:
        print(f"canada staging FAILED ({exc}); continuing.")


def main():
    date = datetime.now(timezone.utc).date().isoformat()
    source = MIRROR / "canada.json"
    if not source.exists():
        source = DATASET
    previous = None
    if source.exists():
        try:
            previous = json.loads(source.read_text(encoding="utf-8"))
        except Exception:
            previous = None
    try:
        fresh = collect_canada(date)
    except Exception as exc:
        print(f"Canada collection FAILED ({exc}); preserving previous")
        fresh = {"country": "CA", "currency": "CAD", "observedDate": date,
                 "bell": {"stale": True, "cards": []},
                 "telus": {"stale": True, "cards": [], "diagnostics": {}},
                 "rogers": {"stale": True, "cards": [], "diagnostics": {}},
                 "probes": [],
                 "manufacturers": {
                     "AppleCA": {"stale": True,
                                 "tradeIn": {"perModelTable": []}},
                     "SamsungCA": None}}
    dataset = track_prices(previous, update_dataset(previous, fresh, date))
    DATA.mkdir(parents=True, exist_ok=True)
    DATASET.write_text(json.dumps(dataset, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    MIRROR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DATASET, MIRROR / "canada.json")
    stage_for_workflow_commit()
    samsung = dataset["manufacturers"].get("SamsungCA") or {}
    print(f"canada checked {date}; Bell={len(dataset['bell']['cards'])} "
          f"Telus={len(dataset['telus']['cards'])} "
          f"Rogers={len(dataset['rogers']['cards'])} "
          f"SamsungCA stale={samsung.get('stale')} "
          f"models={len(samsung.get('models', []))}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
