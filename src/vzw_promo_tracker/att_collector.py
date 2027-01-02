import hashlib
import json
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from bs4 import BeautifulSoup

from .att_terms import (
    is_page_text, model_key, parse_att_tier_offers, parse_att_trade_steps,
    tier_credits_for_model)


BRAND_URLS = {
    "Apple": "https://www.att.com/buy/phones/browse/apple/",
    "Samsung": "https://www.att.com/buy/phones/browse/samsung/",
    "Google": "https://www.att.com/buy/phones/browse/google/",
    "Motorola": "https://www.att.com/buy/phones/browse/motorola/",
}
MODEL_PATTERN = re.compile(
    r"(iPhone\s+[A-Za-z0-9 +.-]+|Galaxy\s+[A-Za-z0-9 +.-]+|Pixel\s+[A-Za-z0-9 +.-]+|(?:Motorola\s+)?(?:moto|razr|edge)\s+[A-Za-z0-9 +.-]+)",
    re.I,
)
# The brand grid SSR only carries the first few cards; the rest of the
# catalogue (A series, S26+/Flip8, iPhone 17/17e/Air, ...) is present
# only in the page's JSON-LD ItemList and lazy-loads in a browser.
# A-series PDPs are seeded explicitly as well, so an A model dropped
# from the ItemList (A36 after A37 launched) is still probed daily;
# a discontinued PDP yields a recorded diagnostic, never a record.
A_SERIES_PDP_SEEDS = {
    "Galaxy A17 5G": "https://www.att.com/buy/phones/samsung-galaxy-a17-5g.html",
    "Galaxy A36 5G": "https://www.att.com/buy/phones/samsung-galaxy-a36-5g.html",
    "Galaxy A37 5G": "https://www.att.com/buy/phones/samsung-galaxy-a37-5g.html",
    "Galaxy A57 5G": "https://www.att.com/buy/phones/samsung-galaxy-a57-5g.html",
}
MAX_PDP_SUPPLEMENT = 28


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


# Identifiable research UA, one consistent identity: no UA rotation,
# no proxy/CAPTCHA evasion. AT&T live works from some egress (a cloud machine)
# and 403s from datacenter runners; a 403 is recorded and isolated,
# with at most ONE spaced retry after the other brands.
USER_AGENT = "Mozilla/5.0 (compatible; VZW-Promotion-Crawling-research/1.0)"
# robots + 4 brand grids + <=4 spaced 403 retries + <=28 PDP
# supplement pages + 7 ETC pages, all >=2s apart.
MAX_GETS_PER_DAY = 48
MIN_SPACING_SECONDS = 2.0


class AttFetcher:
    """Budget/robots/spacing-aware AT&T fetcher (<=15 GET/day, >=2s apart)."""

    def __init__(self, *, opener=None, sleep=time.sleep,
                 clock=time.monotonic, max_gets=MAX_GETS_PER_DAY,
                 spacing=MIN_SPACING_SECONDS):
        # Resolve the module-level urlopen at construction time, not at
        # class-definition time: a default of opener=urlopen captures the
        # original function, so patching att_collector.urlopen in tests
        # silently bypassed the mock and the "403" tests made real
        # network calls (slow, and pass/fail depended on live AT&T).
        self.opener = opener if opener is not None else urlopen
        self.sleep, self.clock = sleep, clock
        self.max_gets, self.spacing = max_gets, spacing
        self.gets = 0
        self.last_at = None
        self.disallowed: list[str] = []
        self._robots_checked = False
        self.evidence: list[dict] = []

    def _get(self, url: str):
        if self.gets >= self.max_gets:
            self.evidence.append({"url": url, "status": None,
                                  "error": "daily GET budget exhausted"})
            return None, None
        if self.last_at is not None:
            wait = self.spacing - (self.clock() - self.last_at)
            if wait > 0:
                self.sleep(wait)
        self.gets += 1
        self.last_at = self.clock()
        request = Request(url, headers={
            "User-Agent": USER_AGENT, "Accept": "text/html,*/*",
            "Accept-Language": "en-US,en;q=0.9"})
        try:
            with self.opener(request, timeout=60) as response:
                return response.status, response.read().decode(
                    "utf-8", errors="replace")
        except HTTPError as exc:
            return exc.code, None
        except (URLError, TimeoutError, OSError) as exc:
            print(f"AT&T fetch failed for {url}: {exc}")
            return None, None

    def _check_robots(self) -> None:
        if self._robots_checked:
            return
        self._robots_checked = True
        status, text = self._get("https://www.att.com/robots.txt")
        if status != 200 or not text:
            return
        agent = None
        for line in text.splitlines():
            line = line.strip()
            if line.lower().startswith("user-agent:"):
                agent = line.split(":", 1)[1].strip()
            elif line.lower().startswith("disallow:") and agent == "*":
                path = line.split(":", 1)[1].strip()
                if path:
                    self.disallowed.append(path)

    def fetch(self, url: str):
        """(status, html|None); robots-disallowed paths are never fetched."""
        self._check_robots()
        path = urlparse(url).path
        if any(path.startswith(prefix) for prefix in self.disallowed):
            self.evidence.append({"url": url, "status": None,
                                  "error": "robots-disallowed"})
            return None, None
        status, html = self._get(url)
        self.evidence.append({"url": url, "status": status})
        return status, html

    def get_text(self, url: str) -> str | None:
        status, html = self.fetch(url)
        return html if status == 200 else None


def fetch_html(url: str) -> str | None:
    status, html = AttFetcher().fetch(url)
    return html if status == 200 else None


def clean_model_name(value: str) -> str:
    """Strip price-sentence tails the greedy model pattern swallows.

    Plain-price cards read "Pixel 10 Price is $0.00 per month ..." and
    "moto g stylus - 2025 Price is $5.99 ...", which produced models
    literally named "Pixel 10 Price is" in the 2026-12-30 snapshot.
    """
    model = clean(value)
    # Sentence tails the greedy pattern swallows: "Galaxy A57 5G for
    # $0/mo", "Galaxy Z Flip8 is built for ...", "iPhone with AT&T".
    # No real model name contains these words, so cut at the first.
    model = re.split(
        r"\s+(?:Price\s+(?:is|was)|Was|Now|for|is|with|built|and|on|at|"
        r"features?|offers?|comes?|includes?)\b", model, flags=re.I)[0]
    # Storage is a variant, not part of the model name
    # ("iPhone 17e 256GB" -> "iPhone 17e").
    model = re.sub(r"\s+\d+(?:GB|TB)$", "", model, flags=re.I)
    model = re.split(r"\s+\$", model)[0]
    model = re.sub(r"\s+(?:undefined|per month|/mo\.?)$", "", model, flags=re.I)
    model = re.sub(r"^Motorola\s+(?=(?:moto|razr|edge)\b)", "", model, flags=re.I)
    return model.strip(" .-")


def parse_card_text(text: str, brand: str, source: str,
                    known_model: str | None = None) -> dict | None:
    text = clean(text)
    model_matches = list(MODEL_PATTERN.finditer(text))
    price_match = re.search(
        r"Price was \$([0-9,.]+) per month, now (?:undefined )?(?:As low as )?\$([0-9,.]+) per month",
        text,
        re.I,
    )
    if not model_matches:
        return None
    if price_match:
        model = clean_model_name(model_matches[-1].group(1))
        regular = float(price_match.group(1).replace(",", ""))
        monthly = float(price_match.group(2).replace(",", ""))
    else:
        # Plain-price cards (A series etc.) state no "Price was ... now"
        # pair: e.g. "Galaxy A36 5G $5.99 per month ... Retail price
        # starting at: $399.99". Requiring the was/now pair silently
        # dropped every such model from the brand page.
        plain = re.search(r"\$([0-9,.]+)\s*(?:per month|/mo\.?)\b", text, re.I)
        retail_match = re.search(
            r"Retail price(?: starting at)?:?\s*\$([0-9,.]+)", text, re.I)
        if not plain or not retail_match:
            return None
        model = clean_model_name(model_matches[-1].group(1))
        monthly = float(plain.group(1).replace(",", ""))
        regular = round(float(retail_match.group(1).replace(",", "")) / 36, 4)
    model = known_model or model
    if not model:
        return None
    retail = round(regular * 36, 2)
    credit = round((regular - monthly) * 36, 2)
    # Double-count guard: "Includes additional $X/mo. bill credit" may
    # already be inside the advertised monthly (iPhone 17 Pro anomaly:
    # $9.99 incl. $5.56 online credit). Flag unresolved; deep layer
    # withholds the derived credit instead of publishing it as fact.
    additional = re.search(
        r"Includes additional \$([0-9,.]+)/mo\.? bill credit", text, re.I)
    trade_in = bool(re.search(r"eligible trade-in|with trade-in|trade-in req", text, re.I)) \
        and not re.search(r"no trade-in", text, re.I)
    new_line = bool(re.search(r"new line|new lines only", text, re.I))
    mechanic = "Trade-in" if trade_in else "EIP"
    offer_id = hashlib.sha256(f"AT&T|{brand}|{model}|{monthly}|{mechanic}".encode()).hexdigest()[:16]
    return {
        "id": f"att-{offer_id}", "offerId": offer_id, "carrier": "AT&T", "brand": brand,
        "model": model, "mechanic": mechanic, "internalShorthand": f"${monthly:g} / N/C / N/C",
        "anyCondition": bool(re.search(r"any condition", text, re.I)), "tiv": None,
        "eligibleGenerations": None, "tierLadder": {"low": None, "mid": None, "high": monthly},
        "headline": f"${credit:,.0f} off", "verizonDisplay": f"${monthly:g}/mo after 36-month credits",
        "rawText": text[:2400], "credit": credit, "monthly": monthly, "retail": retail,
        "plan": "Eligible unlimited plan", "lineAction": "New line" if new_line else "Offer-dependent",
        "tradeIn": trade_in, "portIn": None, "term": 36, "confidence": "High",
        "status": "Live direct", "source": source, "sourceLabel": f"AT&T {brand} phones",
        "observed": datetime.now(timezone.utc).date().isoformat(),
        "note": "Direct AT&T Grid card and offer terms.", "detailScreenshot": None, "detailText": None,
        "creditUnresolved": bool(additional),
        "additionalMonthlyCredit": (float(additional.group(1).replace(",", ""))
                                    if additional else None),
    }


def parse_brand_page(raw_html: str, brand: str, source: str) -> list[dict]:
    soup = BeautifulSoup(raw_html, "html.parser")
    offers = []
    seen = set()
    price_nodes = soup.find_all(string=lambda value: value and (
        ("Price was $" in value and "per month, now" in value)
        or ("per month" in value and "$" in value)))
    for node in price_nodes:
        parent = node.parent
        text = ""
        while parent:
            text = clean(" ".join(parent.stripped_strings))
            # Smallest ancestor holding the offer link is the card.
            # Climbing further (the old <3000-char rule) reached the
            # multi-card grid container, whose text mixed sibling
            # models into one record ("Pixel 10 Price is" rawText
            # spanned several cards).
            if "See offer details" in text:
                break
            parent = parent.parent
        offer = (parse_card_text(text, brand, source)
                 if parent and not is_page_text(text) else None)
        if offer and offer["id"] not in seen:
            offers.append(offer)
            seen.add(offer["id"])
    return offers


def _json_ld_objects(raw_html: str) -> list[dict]:
    soup = BeautifulSoup(raw_html, "html.parser")
    objects = []
    for script in soup.find_all("script", type="application/ld+json"):
        try:
            data = json.loads(script.string or "")
        except (json.JSONDecodeError, TypeError):
            continue
        stack = data if isinstance(data, list) else [data]
        while stack:
            item = stack.pop()
            if isinstance(item, dict):
                objects.append(item)
                stack.extend(v for v in item.values()
                             if isinstance(v, (dict, list)))
            elif isinstance(item, list):
                stack.extend(item)
    return objects


def parse_json_ld_products(raw_html: str) -> list[dict]:
    """Catalogue entries from the brand page JSON-LD ItemList.

    The SSR grid renders only the first few cards, but the ItemList
    names every model on the page (A17/A37/A57, S26+, Flip8,
    iPhone 17/17e/Air, ...) with its PDP URL and regular monthly
    price, which is how grid-missing models are discovered.
    """
    products, seen = [], set()
    for obj in _json_ld_objects(raw_html):
        if obj.get("@type") != "ItemList":
            continue
        for entry in obj.get("itemListElement") or []:
            item = entry.get("item") if isinstance(entry, dict) else None
            if not isinstance(item, dict):
                item = entry if isinstance(entry, dict) else {}
            name = clean(str(item.get("name") or ""))
            url = str(item.get("url") or "")
            offers = item.get("offers") or {}
            if isinstance(offers, list):
                offers = offers[0] if offers else {}
            price = offers.get("price") if isinstance(offers, dict) else None
            if not name or name.lower() in seen:
                continue
            seen.add(name.lower())
            products.append({"name": name, "url": url,
                             "price": float(price) if price else None})
    return products


def _model_from_product_name(name: str) -> str | None:
    match = MODEL_PATTERN.search(clean(name))
    return clean_model_name(match.group(1)) if match else None


def parse_pdp_offer(raw_html: str, brand: str, source: str,
                    expected_model: str | None = None) -> dict | None:
    """Headline offer from a product page, for grid-missing models.

    PDP wordings observed 2026-12-30: "Was $13.62 per month.. Now
    $2.99. per month. Retail price: $489.99" (A37), "Get Samsung
    Galaxy A17 5G for $0/mo." + "Full retail price $269.99" (A17),
    "Price was $16.67 per month, now $5.99 per month" (A57 grid/PDP).
    A discontinued PDP ("no longer available", no price) returns
    None so the caller records a diagnostic instead of a record.
    """
    soup = BeautifulSoup(raw_html, "html.parser")
    text = clean(" ".join(soup.stripped_strings))
    if re.search(r"no longer available", text, re.I):
        return None
    model = expected_model
    for obj in _json_ld_objects(raw_html):
        if obj.get("@type") == "Product" and obj.get("name"):
            model = _model_from_product_name(str(obj["name"])) or model
            break
    if not model:
        title = soup.title.string if soup.title else ""
        model = _model_from_product_name(title or "")
    if not model:
        return None
    retail_match = re.search(
        r"(?:Retail price|Full retail price)(?: starting at)?:?\s*\$([0-9,.]+)",
        text, re.I)
    was_now = re.search(
        r"(?:Price was|Was) \$([0-9,]+(?:\.[0-9]{2})?) per month\.?\s*\.?\s*"
        r"(?:As low as\.?\s*)?(?:now|Now) (?:undefined )?(?:As low as )?\$([0-9,]+(?:\.[0-9]{2})?)\.? per month",
        text, re.I)
    get_for = re.search(
        r"Get (?:the new )?(?:Samsung |Apple |Google |Motorola )?"
        + re.escape(model) + r" for (?:up to )?\$([0-9,.]+)/mo", text, re.I)
    if was_now:
        regular = float(was_now.group(1).replace(",", ""))
        monthly = float(was_now.group(2).replace(",", ""))
        segment = text[max(0, was_now.start() - 200):was_now.end() + 400]
    elif get_for and retail_match:
        monthly = float(get_for.group(1).replace(",", ""))
        regular = round(float(retail_match.group(1).replace(",", "")) / 36, 4)
        segment = text[max(0, get_for.start() - 200):get_for.end() + 400]
    else:
        plain = re.search(r"\$([0-9,.]+)\s*(?:per month|/mo\.?)\b", text, re.I)
        if not plain or not retail_match:
            return None
        monthly = float(plain.group(1).replace(",", ""))
        regular = round(float(retail_match.group(1).replace(",", "")) / 36, 4)
        segment = text[max(0, plain.start() - 200):plain.end() + 400]
    if monthly > regular + 0.01:
        return None
    # Reuse the card builder on a synthetic card sentence so PDP and
    # grid records share id/credit/tier shape exactly.
    card = (f"{brand} {model} Price was ${regular} per month, now "
            f"${monthly} per month. {segment} See offer details")
    # The page names its model; the text window around the price can cut
    # the next mention short ("iPhone A|ir"), so never re-guess it here.
    offer = parse_card_text(card, brand, source, known_model=model)
    if not offer:
        return None
    if retail_match:
        offer["retail"] = round(float(retail_match.group(1).replace(",", "")), 2)
        offer["credit"] = round(max(0.0, offer["retail"] - monthly * 36), 2)
        offer["headline"] = f"${offer['credit']:,.0f} off"
    offer["sourceLabel"] = f"AT&T {brand} product page"
    offer["note"] = "Direct AT&T product page (model absent from SSR brand grid)."
    offer["rawText"] = segment[:2400]
    offer["detailText"] = text[:20000]
    apply_detail_terms(offer, text)
    return offer


TIER_ORDER = ["low", "mid", "high"]
PLAN_TIER_MAP = {"premium": "high", "elite": "high", "extra": "mid", "value": "low"}
# AT&T's legal text states each plan tier's credit in either order, and
# sometimes states no credit at all when the sentence is really an
# eligibility gate on the card's own single advertised price:
#   "Up to $1,900 off ... AT&T Premium 2.0 plan or higher"        (credit first)
#   "AT&T Value 2.0 plan are eligible for max credit of up to $500" (plan first)
#   "must activate and maintain AT&T Extra 2.0 or higher"          (no credit stated)
# "or higher" is optional: tier sentences also read "...with activation
# on AT&T Extra 2.0 plan (starting at $80/mo..." (no "or higher"), which
# the earlier pattern silently dropped, leaving Mid/Low unmatched.
CREDIT_BEFORE_PLAN = re.compile(
    # "AT&T" is optional: the iPhone Value sentence reads "Max credit
    # of up to $500 off all eligible devices with activation on
    # Value 2.0 plan" -- requiring the prefix left Low 미확인.
    r"Up to \$([0-9,]+(?:\.\d{2})?) off[^.]*?(?:AT&T )?([A-Za-z]+) 2\.0(?: plan)?(?: or higher)?(?=[\s(.,;]|$)", re.I,
)
CREDIT_AFTER_PLAN = re.compile(
    r"AT&T ([A-Za-z]+) 2\.0(?: plan)?[^.]{0,180}?(?:up to|max credit of(?: up to)?) \$([0-9,]+(?:\.\d{2})?)", re.I,
)
ELIGIBLE_UNLIMITED_FROM = re.compile(
    r"eligible postpaid unlimited voice & data plan starting at \$(\d+)/mo", re.I,
)
BARE_PLAN_OR_HIGHER = re.compile(r"AT&T ([A-Za-z]+) 2\.0(?: plan)? or higher", re.I)


def apply_detail_terms(offer: dict, detail_text: str) -> None:
    any_condition = bool(re.search(r"any year,? (?:in )?any condition", detail_text, re.I))
    condition_excluded = offer["credit"] >= 1249 and bool(re.search(
        r"any year,? (?:in )?any condition does not apply", detail_text, re.I
    ))
    offer["anyCondition"] = any_condition and not condition_excluded
    steps = parse_att_trade_steps(detail_text, offer["model"])
    if steps:  # does the top credit accept a phone in any condition?
        offer["anyCondition"] = max(steps, key=lambda s: s["credit"])["anyCondition"]

    matched_plans: list[str] = []

    def set_tier(plan_word: str, credit_value: float) -> None:
        tier = PLAN_TIER_MAP.get(plan_word.lower())
        if not tier or offer["tierLadder"].get(tier) is not None:
            return
        offer["tierLadder"][tier] = round(max(0.0, offer["retail"] - credit_value) / offer["term"], 2)
        matched_plans.append(f"{plan_word} 2.0 or higher: up to ${credit_value:,.0f} credit")

    # Model-aware primary parse (att_terms): a tier sentence applies
    # only to the models it names (or all eligible devices), so the
    # Fold-only $1,900 Premium tier never leaks onto the Flip8 and the
    # Pixel 11 Pro XL $1,350 tier never leaks onto the Pixel 11 Pro.
    # Exact stated credits are kept in tierCredits (capped at retail:
    # "Max credit will not exceed device cost") so the deep layer does
    # not re-derive them from rounded monthlies (cents artifacts).
    tier_offers = parse_att_tier_offers(detail_text, offer["model"])
    applicable = tier_credits_for_model(tier_offers, offer["model"])
    if applicable:
        offer["tierCredits"] = {
            tier: round(min(credit, offer["retail"]), 2)
            for tier, (credit, _src) in applicable.items()}
        for tier in ("high", "mid", "low"):
            if tier not in applicable:
                continue
            credit, src = applicable[tier]
            if offer["tierLadder"].get(tier) is None:
                offer["tierLadder"][tier] = round(
                    max(0.0, offer["retail"] - credit) / offer["term"], 2)
            matched_plans.append(
                f"{src['planWord']} 2.0{' or higher' if src['orHigher'] else ''}"
                f": up to ${credit:,.0f} credit")
    # Generic fallbacks below must not re-introduce a sentence that
    # names only sibling models.
    sibling_only = {(o["tier"], o["credit"]) for o in tier_offers
                    if o["models"] is not None
                    and model_key(offer["model"]) not in
                    {model_key(m) for m in o["models"]}}
    sibling_only_tiers = {tier for tier, _c in sibling_only
                          if tier not in applicable}

    for match in CREDIT_BEFORE_PLAN.finditer(detail_text):
        credit_value = float(match.group(1).replace(",", ""))
        tier = PLAN_TIER_MAP.get(match.group(2).lower())
        if (tier, credit_value) in sibling_only:
            continue
        set_tier(match.group(2), credit_value)
    for match in CREDIT_AFTER_PLAN.finditer(detail_text):
        set_tier(match.group(1), float(match.group(2).replace(",", "")))
    for match in BARE_PLAN_OR_HIGHER.finditer(detail_text):
        if PLAN_TIER_MAP.get(match.group(1).lower()) in sibling_only_tiers:
            continue
        # No credit amount tied to this specific plan mention: it is a
        # blanket eligibility gate, so this tier and every tier above it
        # share the card's own single advertised price.
        tier = PLAN_TIER_MAP.get(match.group(1).lower())
        if not tier:
            continue
        newly_set = [
            higher_tier for higher_tier in TIER_ORDER[TIER_ORDER.index(tier):]
            if offer["tierLadder"].get(higher_tier) is None
        ]
        for higher_tier in newly_set:
            offer["tierLadder"][higher_tier] = offer["monthly"]
        if newly_set:
            matched_plans.append(f"{match.group(1)} 2.0 or higher for advertised credit")

    if matched_plans:
        offer["plan"] = "; ".join(matched_plans)
    elif (m := ELIGIBLE_UNLIMITED_FROM.search(detail_text)):
        # No per-tier credit split anywhere in the terms, but the
        # matched-plan floor is stated: eligible unlimited starting at
        # the Value 2.0 price point ($60/mo before discounts; Extra
        # $80, Premium $100). The Discounts section states one single
        # credit for the offer, so the card's advertised monthly is
        # the amount at the floor tier and every tier above it --
        # leaving Mid/Low 미확인 overstated the gap (2026-12-30: six
        # EIP offers showed H/M/L credit/미확인/미확인 while their
        # terms required only a Value 2.0-or-higher plan).
        floor = {60: "low", 80: "mid", 100: "high"}.get(int(m.group(1)))
        if floor:
            for tier in TIER_ORDER[TIER_ORDER.index(floor):]:
                if offer["tierLadder"].get(tier) is None:
                    offer["tierLadder"][tier] = offer["monthly"]
        offer["plan"] = (f"Eligible unlimited plan starting at ${m.group(1)}/mo "
                         f"(AT&T Value 2.0 price point)")

    tiv_values = [int(value.replace(",", "")) for value in re.findall(
        r"(?:trade-in value|Trade-In value|TiV)[^$]{0,45}\$([0-9,]+)", detail_text, re.I
    )]
    if tiv_values:
        if offer["credit"] >= 1249 and 200 in tiv_values:
            offer["tiv"] = "$200"
        elif offer["credit"] >= 1049 and offer["credit"] < 1100 and 35 in tiv_values:
            offer["tiv"] = "$35"
        else:
            offer["tiv"] = " / ".join(f"${value}" for value in sorted(set(tiv_values)))

    def tier_text(value):
        if value is None:
            return "N/C"
        if value == 0:
            return "free"
        return f"${value:g}"

    ladder = offer["tierLadder"]
    offer["internalShorthand"] = " / ".join(
        tier_text(ladder[key]) for key in ("high", "mid", "low")
    )


def dismiss_cookie_banner(page) -> None:
    # AT&T's persistent cookie-consent banner sits on top of the page and
    # intercepts clicks on "See additional terms" even when that link is
    # itself visible/enabled, which was silently turning into a TimeoutError
    # on most offers. "Opt out" is the most privacy-preserving dismissal.
    banner = page.locator("#gpc-banner-container")
    if banner.count():
        opt_out = banner.get_by_text("Opt out", exact=True)
        if opt_out.count():
            try:
                opt_out.first.click(timeout=5000)
                page.wait_for_timeout(300)
            except Exception:
                pass


# AT&T sometimes answers "See offer details" with an error dialog. Its text is
# not terms: storing it blanked the Mid tier on 2026-12-30.
DIALOG_ERROR = re.compile(r"something isn.t working|can.t show you this offer", re.I)
CARRIED_FIELDS = ("detailText", "detailScreenshot", "detailInitialScreenshot",
                  "additionalTermsExpanded")


def is_terms_text(text: str | None) -> bool:
    return bool(text) and not DIALOG_ERROR.search(text)


def carry_detail_terms(offers: list[dict], previous: list[dict]) -> int:
    """Reuse the last good terms when today's dialog failed and the card
    still shows the same offer (same id, credit and monthly)."""
    prev = {p.get("offerId"): p for p in previous}
    carried = 0
    for offer in offers:
        old = prev.get(offer.get("offerId"))
        if (is_terms_text(offer.get("detailText")) or not old
                or not is_terms_text(old.get("detailText"))
                or any(offer.get(k) != old.get(k) for k in ("model", "credit", "monthly"))):
            continue
        for field in CARRIED_FIELDS:
            if old.get(field) is not None:
                offer[field] = old[field]
        offer["detailTextObserved"] = old.get("detailTextObserved") or old.get("observed")
        apply_detail_terms(offer, offer["detailText"])
        carried += 1
    return carried


REGIONAL_TERMS = re.compile(r"available in select locations", re.I)


def prefer_national_terms(offers: list[dict]) -> int:
    """Swap region-limited terms for the national ones naming the same model.

    AT&T answers the iPhone 18 Pro card at random with either the national
    offer (new line or upgrade) or an upgrade-only one "available in select
    locations", so the line action flipped between runs (2026-12-30) while
    the credits stayed equal. A sibling card's national terms are used only
    when they name this model and state the same credit for every tier.
    """
    def stated(text, model):
        tiers = parse_att_tier_offers(text, model)
        named = any(model_key(model) in {model_key(m) for m in t["models"] or []}
                    for t in tiers)
        return named, {tier: credit for tier, (credit, _src)
                       in tier_credits_for_model(tiers, model).items()}

    swapped = 0
    for offer in offers:
        text = offer.get("detailText") or ""
        if not REGIONAL_TERMS.search(text):
            continue
        _named, own = stated(text, offer["model"])
        for other in offers:
            national = other.get("detailText")
            if (other is offer or other.get("brand") != offer.get("brand")
                    or not is_terms_text(national) or REGIONAL_TERMS.search(national)):
                continue
            named, credits = stated(national, offer["model"])
            if named and own and credits == own:
                for field in CARRIED_FIELDS:
                    if other.get(field) is not None:
                        offer[field] = other[field]
                offer["regionalTerms"] = text[:400]
                swapped += 1
                break
    return swapped


def capture_brand_evidence(offers: list[dict], output_dir: Path) -> None:
    from playwright.sync_api import sync_playwright

    output_dir.mkdir(parents=True, exist_ok=True)
    offer_map = {(item["brand"], clean(item["model"]).lower()): item for item in offers}
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="en-US", viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        for brand, url in BRAND_URLS.items():
            try:
                page.goto(url, wait_until="domcontentloaded", timeout=90000)
                page.wait_for_timeout(7000)
                dismiss_cookie_banner(page)
                # Grid cards beyond the SSR first few lazy-load on
                # scroll (A series etc.); scroll through so their
                # offer dialogs exist for detail capture.
                for _ in range(12):
                    page.mouse.wheel(0, 2400)
                    page.wait_for_timeout(700)
                page.mouse.wheel(0, -100000)
                page.wait_for_timeout(700)
                page.screenshot(path=output_dir / f"{brand.lower()}-grid.jpg", type="jpeg", quality=72, full_page=True)
            except Exception as exc:
                # Evidence capture is best-effort; a blocked/timed-out
                # brand page must not discard offers already collected.
                print(f"AT&T evidence capture failed for {brand} ({url}): {exc}")
                continue
            controls = page.get_by_text("See offer details", exact=True)
            for index in range(controls.count()):
                control = controls.nth(index)
                card_text = control.evaluate(r"""el => {
                  let node = el;
                  while (node && node !== document.body) {
                    const text = (node.innerText || '').replace(/\s+/g, ' ').trim();
                    if (/\$[0-9,.]+\s*(per month|\/mo)/i.test(text)
                        && /See offer details/i.test(text)) return text;
                    node = node.parentElement;
                  }
                  return '';
                }""")
                parsed = parse_card_text(card_text, brand, url)
                if not parsed:
                    continue
                target = offer_map.get((brand, clean(parsed["model"]).lower()))
                if not target:
                    continue
                try:
                    # One retry: a missed dialog left detailText empty
                    # and Mid/Low 미확인 for edge/razr on 2026-12-30
                    # with no recorded reason.
                    visible_dialog = None
                    for _attempt in range(3):
                        # Lazy-loaded cards below the fold: a click on
                        # an off-screen control silently missed the
                        # dialog (Pixel 10a/moto g/razr detailText
                        # empty 2026-12-30, Mid/Low left 미확인).
                        try:
                            control.scroll_into_view_if_needed(timeout=5000)
                            page.wait_for_timeout(300)
                            control.click(timeout=5000)
                            page.wait_for_timeout(600)
                            visible_dialog = next(
                                (dialog for dialog in page.locator("[role='dialog']").all()
                                 if dialog.is_visible()), None)
                            if visible_dialog and is_terms_text(
                                    clean(visible_dialog.inner_text(timeout=5000))):
                                break
                        except Exception as exc:
                            # e.g. the previous dialog still covers the card
                            print(f"AT&T offer dialog retry {target['model']}: {type(exc).__name__}")
                        visible_dialog = None
                        page.keyboard.press("Escape")
                        page.wait_for_timeout(2000)
                    if not visible_dialog:
                        target["detailCaptureError"] = "dialog-not-visible"
                    if visible_dialog:
                        initial_filename = f"{target['offerId']}-offer.jpg"
                        visible_dialog.screenshot(path=output_dir / "details" / initial_filename, type="jpeg", quality=82)
                        target["detailInitialScreenshot"] = f"./att-evidence/details/{initial_filename}"
                        target["detailScreenshot"] = target["detailInitialScreenshot"]
                        initial_text = clean(visible_dialog.inner_text(timeout=5000))
                        target["detailText"] = initial_text[:20000]
                        target["additionalTermsExpanded"] = False

                        additional = visible_dialog.get_by_text(
                            re.compile(r"See additional (?:terms|details)", re.I)
                        )
                        try:
                            if additional.count() > 0 and additional.first.is_visible():
                                additional.first.click(timeout=5000)
                                page.wait_for_timeout(500)
                                expanded_text = clean(visible_dialog.inner_text(timeout=5000))
                                expanded_filename = f"{target['offerId']}-expanded.jpg"
                                target["detailText"] = expanded_text[:20000]
                                target["additionalTermsExpanded"] = True
                                try:
                                    visible_dialog.screenshot(
                                        path=output_dir / "details" / expanded_filename,
                                        type="jpeg",
                                        quality=82,
                                        animations="disabled",
                                        timeout=8000,
                                    )
                                except Exception:
                                    page.screenshot(
                                        path=output_dir / "details" / expanded_filename,
                                        type="jpeg",
                                        quality=82,
                                        full_page=False,
                                        animations="disabled",
                                        timeout=8000,
                                    )
                                target["detailScreenshot"] = f"./att-evidence/details/{expanded_filename}"
                        except Exception as error:
                            target["additionalTermsError"] = type(error).__name__

                        apply_detail_terms(target, target["detailText"])
                    page.keyboard.press("Escape")
                except Exception:
                    page.keyboard.press("Escape")
        browser.close()


DEALS_URL = "https://www.att.com/deals/cell-phone-deals/"
_DEAL_RE = re.compile(
    r"Get (?:the )?new ((?:Samsung |Google )?(?:iPhone|Galaxy|Pixel) [\w+ ]{1,24}?)"
    r" for (?:(?!Shop now).){0,260}?Ends (\d{1,2})/(\d{1,2})/(\d{2,4})", re.S)


def parse_deal_end_dates(text: str) -> dict[tuple[str, bool], str]:
    """{(model, is_trade_in): ISO end date} stated on the AT&T deals page.

    The brand grid shows no dates. Only the model named in the deal gets the
    date; other phones are never assumed to share it."""
    ends = {}
    for m in _DEAL_RE.finditer(re.sub(r"\s+", " ", text)):
        model = re.sub(r"^(Samsung|Google) ", "", m.group(1)).strip().lower()
        year = int(m.group(4)) % 100 + 2000
        trade = "trade-in" in m.group(0).lower() and "no trade-in" not in m.group(0).lower()
        ends[(model, trade)] = f"{year}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    return ends


KEEP_UNREAD_DAYS = 14


def keep_missing(previous: list[dict], have: set, unread: set,
                 today: str) -> list[dict]:
    """Offers of the previous run whose phone shows no offer today.

    One empty page is not an end: pages also come back half rendered. The
    offer stays, with its own read date, until a second day confirms it is
    gone. A page that could not be read (unread) says nothing about the offer.
    """
    kept = []
    for promo in previous:
        key = (promo.get("brand"), clean(str(promo.get("model") or "")).lower())
        seen = promo.get("observed")
        if not key[1] or not seen or key in have \
                or (promo.get("statedEndDate") or today) < today \
                or (datetime.fromisoformat(today)
                    - datetime.fromisoformat(seen)).days > KEEP_UNREAD_DAYS:
            continue
        since = promo.get("missingSince")
        if key not in unread:
            if since and since < today:
                continue
            since = since or today
        kept.append({**promo, **({"missingSince": since} if since else {})})
    return kept


def collect_att(output_path: Path, evidence_dir: Path,
                fetcher: AttFetcher | None = None) -> dict:
    fetcher = fetcher or AttFetcher()
    previous = {}
    if output_path.exists():
        try:
            previous = json.loads(output_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            previous = {}
    prev_by_brand: dict[str, list[dict]] = {}
    for promo in previous.get("promotions") or []:
        prev_by_brand.setdefault(promo.get("brand"), []).append(promo)

    offers, sources, failed = [], [], []
    catalog: dict[str, list[dict]] = {}
    for brand, url in BRAND_URLS.items():
        status, raw_html = fetcher.fetch(url)
        brand_offers = (parse_brand_page(raw_html, brand, url)
                        if status == 200 and raw_html else [])
        if status == 200 and raw_html:
            catalog[brand] = parse_json_ld_products(raw_html)
        if brand_offers:
            offers.extend(brand_offers)
            capture = f"{len(brand_offers)} direct offer cards"
        else:
            failed.append((brand, url, status))
            capture = f"fetch failed (HTTP {status}); retry/preserve pending"
        sources.append({"label": f"AT&T {brand}", "url": url,
                        "priority": "P0", "capture": capture})
    # At most one spaced retry per failed brand, after the others.
    still_failed = []
    for brand, url, status in failed:
        if status != 403:
            still_failed.append(brand)
            continue
        retry_status, raw_html = fetcher.fetch(url)
        brand_offers = (parse_brand_page(raw_html, brand, url)
                        if retry_status == 200 and raw_html else [])
        if retry_status == 200 and raw_html:
            catalog[brand] = parse_json_ld_products(raw_html)
        if brand_offers:
            offers.extend(brand_offers)
        else:
            still_failed.append(brand)
    # PDP supplement: models in the JSON-LD catalogue (or the A-series
    # seeds) with no SSR grid card. Failure-isolated per PDP; every
    # attempt is recorded so a missing A model is a stated diagnostic
    # (discontinued / blocked / unparsed), never a silent absence.
    pdp_supplement = []
    have = {(o["brand"], clean(o["model"]).lower()) for o in offers}
    targets: list[tuple[int, str, str, str]] = []
    for model, url in A_SERIES_PDP_SEEDS.items():
        if ("Samsung", model.lower()) not in have:
            targets.append((0, "Samsung", model, url))
    brand_rank = {"Samsung": 1, "Apple": 2, "Google": 3, "Motorola": 4}
    for brand, products in catalog.items():
        for product in products:
            if re.search(r"certified pre-owned|prepaid", product["name"], re.I):
                continue
            model = _model_from_product_name(product["name"])
            if not model or (brand, model.lower()) in have:
                continue
            if not product["url"]:
                continue
            targets.append((brand_rank.get(brand, 5), brand, model,
                            product["url"]))
    targets.sort(key=lambda item: item[0])
    seen_targets = set()
    had = {(p.get("brand"), clean(str(p.get("model") or "")).lower())
           for p in previous.get("promotions") or []}
    for _rank, brand, model, url in targets:
        key = (brand, model.lower())
        if key in seen_targets or key in have:
            continue
        seen_targets.add(key)
        # Reserve GETs for the ETC leg that follows.
        if len(pdp_supplement) >= MAX_PDP_SUPPLEMENT or \
                fetcher.gets >= fetcher.max_gets - 8:
            pdp_supplement.append({"brand": brand, "model": model,
                                   "url": url, "status": None,
                                   "result": "skipped-get-budget"})
            continue
        status, raw_html = fetcher.fetch(url)
        offer = (parse_pdp_offer(raw_html, brand, url, model)
                 if status == 200 and raw_html else None)
        if status == 200 and not offer and key in had \
                and fetcher.gets < fetcher.max_gets - 8:
            # It had an offer last time: read the page once more.
            status, raw_html = fetcher.fetch(url)
            offer = (parse_pdp_offer(raw_html, brand, url, model)
                     if status == 200 and raw_html else None)
        if offer:
            offers.append(offer)
            have.add(key)
            result = "collected"
        elif status == 200:
            result = "no-offer-on-pdp"
        else:
            result = "fetch-failed"
        pdp_supplement.append({"brand": brand, "model": model, "url": url,
                               "status": status, "result": result})
    # Per-brand preservation: a blocked brand keeps its previous
    # snapshot records (with their own observed dates), never empty.
    preserved = []
    for brand in still_failed:
        kept = [p for p in prev_by_brand.get(brand) or []
                if (brand, clean(str(p.get("model") or "")).lower()) not in have]
        offers.extend(kept)
        if kept:
            preserved.append(brand)
    unread = {(s["brand"], s["model"].lower()) for s in pdp_supplement
              if s["status"] != 200}
    missing = keep_missing(
        [p for p in previous.get("promotions") or []
         if p.get("brand") not in still_failed],
        have, unread, datetime.now(timezone.utc).date().isoformat())
    offers.extend(missing)
    print(f"AT&T offers not on today's pages, kept: {[p['model'] for p in missing]}")
    etc_records = []
    try:
        from .public_offers import att_etc_records
        etc_records = att_etc_records(
            fetcher.get_text, datetime.now(timezone.utc).date().isoformat())
    except Exception as exc:  # ETC leg isolated from grid collection
        print(f"AT&T ETC collection failed: {exc}")
    ends = parse_deal_end_dates(clean(re.sub(
        r"(?is)<(script|style)\b.*?</\1>|<[^>]+>", " ", fetcher.get_text(DEALS_URL) or "")))
    print(f"AT&T stated end dates: {ends}")
    today = datetime.now(timezone.utc).date().isoformat()
    for offer in offers:
        end = ends.get((clean(str(offer.get("model") or "")).lower(), bool(offer.get("tradeIn"))))
        if end and end >= today:
            offer["statedEndDate"] = end
    fresh = [o for o in offers if o.get("observed") == today]
    # A preserved snapshot keeps its own date: stamping today on
    # 403-preserved records would present stale offers as current and
    # make the deep layer treat them as a fresh observation (extending
    # observed periods / ending absent entities). Only a run with at
    # least one freshly collected device offer earns today's date;
    # fresh ETC records carry their own observedDate either way.
    snapshot_date = today if fresh else (
        (previous.get("meta") or {}).get("snapshotDate") or today)
    payload = {
        "meta": {"carrier": "AT&T", "market": "US", "snapshotDate": snapshot_date,
                 "zipCode": "Public national listing", "verification": "Direct AT&T brand Grid and offer details"},
        "promotions": offers, "etcRecords": etc_records,
        "plans": [], "targets": sources,
        "collectionEvidence": fetcher.evidence,
        "preservedBrands": preserved,
        "pdpSupplement": pdp_supplement,
        "catalogModels": {brand: [p["name"] for p in products]
                          for brand, products in catalog.items()},
    }
    if not offers:
        payload["runFailed"] = True
        print(
            "AT&T collection FAILED (no offers collected; fetch blocked/error); "
            "keeping the previous att-snapshot.json instead of overwriting it."
        )
        if previous:
            return previous
        return payload
    if fresh:
        (evidence_dir / "details").mkdir(parents=True, exist_ok=True)
        try:
            capture_brand_evidence(fresh, evidence_dir)
        except Exception as exc:  # evidence is best-effort
            print(f"AT&T evidence capture failed: {exc}")
        print("AT&T terms carried from the previous run: "
              f"{carry_detail_terms(fresh, previous.get('promotions') or [])}")
        print(f"AT&T regional terms replaced by national: {prefer_national_terms(fresh)}")
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
