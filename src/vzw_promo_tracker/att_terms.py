"""Structured parsing of AT&T offer-detail (legal) terms.

AT&T's brand Grid shows one card per *headline* model, but the legal
terms behind a card state the same trade-in offer for sibling models
that have no card of their own, e.g. (2026-12-19/20 collected terms):

  "Up to $1,200 off Galaxy S26+ and S26 Ultra with activation on
   AT&T Premium 2.0 plan or higher ... Up to $1,000 off Galaxy S26+,
   and S26 Ultra with activation on AT&T Extra 2.0 plan ...
   Up to $500 off eligible devices with activation on AT&T Value 2.0"
  "Up to $1,900 off Galaxy Z Fold8 and Z Fold8 Ultra only with ...
   Premium ... Up to $1,200 off Galaxy Z Flip8, Z Fold8 and
   Z Fold8 Ultra with ... Premium ... $1,000 ... Extra ...
   $500 ... Value"          (the $1,900 tier is Fold-only)
  "Up to $930 off iPhone 18 Pro Max, iPhone Duo, and iPhone 17 with
   activation on AT&T Extra 2.0 plan or higher ...
   Max credit of up to $500 off all eligible devices with activation
   on Value 2.0 plan ..."   (note: no "AT&T" prefix on Value here)

Without parsing the model list, Galaxy S26+ / Galaxy Z Flip8 /
iPhone 17 have no AT&T record at all and the Samsung-vs-Apple MRC
comparison shows 미확인 for them even though the credits were already
collected. This module is stdlib-only so both the AT&T collector
(snapshot tier ladder) and the deep-promotions converter (sibling
record expansion + ladder repair on preserved snapshots) share it.

Semantics kept explicit:
  * A sentence applies only to the models it names, or to every model
    when it says "(all) eligible devices".
  * "Extra 2.0 plan or higher: $930" means High shares the $930 (the
    credit propagates *up* the ladder); a bare "Extra 2.0 plan"
    sentence does not by itself state a Premium amount.
  * Credits are capped at retail by the caller ("Max credit will not
    exceed device cost" in the same terms).
"""
from __future__ import annotations

import re

TIER_ORDER = ["low", "mid", "high"]
PLAN_TIER_MAP = {"premium": "high", "elite": "high",
                 "extra": "mid", "value": "low"}

# Base-storage retail for sibling models that have no AT&T card, so no
# AT&T-collected retail exists. These are the cross-carrier verified
# prices in the Verizon/T-Mobile deep data collected the same week;
# records built with them must label the source as such, never present
# them as AT&T-collected. A sibling with no entry here still gets a
# record (credits known, retail/monthly 미확인) rather than being
# dropped or estimated.
SIBLING_RETAIL_REFERENCE = {
    "Galaxy S26+": (1199.99, "cross-carrier base-storage retail "
                    "(Verizon/T-Mobile deep data); not AT&T-collected"),
    "Galaxy Z Flip8": (1199.99, "cross-carrier base-storage retail "
                       "(Verizon/T-Mobile deep data); not AT&T-collected"),
    "iPhone 17": (929.99, "cross-carrier base-storage retail "
                  "(Verizon/T-Mobile deep data); not AT&T-collected"),
}

# "Up to $X off <models> with activation on [AT&T] <Plan> 2.0 plan
# [or higher]" and the Pixel variant "... off <models> with trade-in
# of ... and activation on AT&T Extra 2.0 plan or higher". The model
# segment may not cross a sentence boundary.
_TIER_OFFER_RE = re.compile(
    r"(?:up to|max credit of(?: up to)?) \$([0-9,]+(?:\.\d{2})?) off "
    r"([^.]{1,140}?) with (?:activation on|trade-in\b[^.]{0,120}?activation on) "
    r"(?:AT&T |FirstNet )?([A-Za-z]+) 2\.0(?: plan)?( or higher)?",
    re.I,
)

# Motorola razr ultra terms state the ladder without "activation on":
#   "Get this phone up to $1320 off w/ installments & trade on
#    Unlimited plans (OR up to $500 off w/ trade on Value 2.0)"
#   "... new line of service or add a line on existing Unlimited Plan
#    (min. $80/mo. before discount) (OR up to $500 off with eligible
#    trade-in and new line of service on Value 2.0 Plan)"
# The $80/mo floor is the Extra 2.0 price point, so that credit is
# Extra-or-higher; the Value sentence names its tier directly. The
# model segment is absent in both shapes, so they apply to the card's
# own model only -- callers pass it via ``card_model``.
_FLOOR_OFFER_RE = re.compile(
    r"up to \$([0-9,]+(?:\.\d{2})?) off[^.]{0,160}?"
    r"\(min\.?\s*\$(\d+)/mo", re.I)
_BARE_TIER_OFFER_RE = re.compile(
    r"up to \$([0-9,]+(?:\.\d{2})?) off[^.]{0,120}?"
    r"\bon (?:AT&T )?([A-Za-z]+) 2\.0(?: plan)?\b", re.I)
_FLOOR_TIER = {60: "low", 80: "mid", 100: "high"}

_BRAND_PREFIX_RE = re.compile(
    r"^(?:samsung|google|motorola|apple)\s+", re.I)


def normalize_model(name: str) -> str:
    """Canonical model name as used on AT&T cards / in compare tiers.

    "S26 Ultra" -> "Galaxy S26 Ultra" (prefix inherited from the first
    model in the list), "Google Pixel 11 Pro XL" -> "Pixel 11 Pro XL",
    "Motorola razr ultra" -> "razr ultra".
    """
    name = re.sub(r"\s+", " ", str(name or "")).strip(" ,")
    name = re.sub(r"\s+only$", "", name, flags=re.I)
    name = _BRAND_PREFIX_RE.sub("", name)
    if re.match(r"^(?:S\d|Z\s|Note\d)", name):
        name = f"Galaxy {name}"
    return name


def model_key(name: str) -> str:
    """Comparison key: '+' significant, brand/year suffixes ignored.

    "razr ultra - 2025" (card) and "razr ultra" (terms) are one model;
    "Galaxy S26" and "Galaxy S26+" are not.
    """
    key = normalize_model(name).lower().replace("+", "plus")
    key = re.sub(r"\s*-\s*\d{4}$", "", key)
    return re.sub(r"[^a-z0-9]", "", key)


def _split_models(segment: str) -> list[str] | None:
    """Model list from a tier sentence; None = "(all) eligible devices"."""
    segment = re.sub(r"\s+", " ", segment).strip()
    if re.search(r"\beligible devices\b", segment, re.I):
        return None
    segment = re.sub(r",?\s+and\s+", ",", segment)
    models = [normalize_model(part) for part in segment.split(",")]
    return [m for m in models if m]


def parse_att_tier_offers(detail_text: str,
                          card_model: str | None = None) -> list[dict]:
    """[{credit, tier, planWord, orHigher, models|None, evidence}].

    ``models=None`` means the sentence covers all eligible devices.
    FirstNet repeats of the same offer later in the terms are kept;
    callers take the max credit per tier, so duplicates are harmless.
    The razr-style floor/bare-tier sentences name no model, so they
    are only emitted when ``card_model`` identifies the card whose
    terms these are, and they apply to that model alone.
    """
    offers = []
    for match in _TIER_OFFER_RE.finditer(detail_text or ""):
        tier = PLAN_TIER_MAP.get(match.group(3).lower())
        if not tier:
            continue
        # Evidence: the matched sentence head plus the trade-in
        # condition that follows it, bounded so records stay readable.
        tail = (detail_text[match.end():match.end() + 260]
                .split(" Purchase Requirements:")[0].strip())
        offers.append({
            "credit": float(match.group(1).replace(",", "")),
            "tier": tier,
            "planWord": match.group(3).capitalize(),
            "orHigher": bool(match.group(4)),
            "models": _split_models(match.group(2)),
            "evidence": (match.group(0) + " " + tail).strip()[:420],
        })
    if card_model:
        seen = {(o["tier"], o["credit"]) for o in offers}
        for match in _FLOOR_OFFER_RE.finditer(detail_text or ""):
            tier = _FLOOR_TIER.get(int(match.group(2)))
            credit = float(match.group(1).replace(",", ""))
            if not tier or (tier, credit) in seen:
                continue
            seen.add((tier, credit))
            offers.append({
                "credit": credit, "tier": tier,
                "planWord": {"low": "Value", "mid": "Extra",
                             "high": "Premium"}[tier],
                "orHigher": True, "models": [card_model],
                "evidence": match.group(0).strip()[:420],
            })
        for match in _BARE_TIER_OFFER_RE.finditer(detail_text or ""):
            tier = PLAN_TIER_MAP.get(match.group(2).lower())
            credit = float(match.group(1).replace(",", ""))
            if not tier or (tier, credit) in seen:
                continue
            seen.add((tier, credit))
            offers.append({
                "credit": credit, "tier": tier,
                "planWord": match.group(2).capitalize(),
                "orHigher": False, "models": [card_model],
                "evidence": match.group(0).strip()[:420],
            })
    return offers


def tier_credits_for_model(offers: list[dict], model: str) -> dict:
    """Effective {tier: (credit, offer)} for one model.

    Only sentences naming the model (or all eligible devices) count --
    the Fold-only $1,900 Premium sentence must not leak onto the
    Flip8, and the Pixel 11 Pro XL $1,350 sentence must not leak onto
    the Pixel 11 Pro. An "or higher" credit propagates up the ladder
    (Extra-or-higher $930 => High $930 for iPhone 17, which has no
    Premium sentence of its own); an explicit higher-tier credit wins
    over a propagated lower one.
    """
    key = model_key(model)
    explicit: dict[str, tuple[float, dict]] = {}
    for offer in offers:
        if offer["models"] is not None and key not in {
                model_key(m) for m in offer["models"]}:
            continue
        current = explicit.get(offer["tier"])
        if current is None or offer["credit"] > current[0]:
            explicit[offer["tier"]] = (offer["credit"], offer)
    effective = dict(explicit)
    for tier in TIER_ORDER:  # low -> high, propagate "or higher" up
        if tier not in explicit:
            continue
        credit, offer = explicit[tier]
        if not offer["orHigher"]:
            continue
        for higher in TIER_ORDER[TIER_ORDER.index(tier) + 1:]:
            if higher not in effective or credit > effective[higher][0]:
                effective[higher] = (credit, offer)
    return effective


# ---- trade-in steps: what phone gets which credit, per plan tier ----
_AMOUNT_RE = re.compile(
    r"(?:up to|max (?:credit|value) of|max of)(?: up to)? \$([0-9,]+(?:\.\d{2})?)", re.I)
_PLAN_RE = re.compile(r"([A-Za-z]+) 2\.0(?: plan)?( or higher)?", re.I)
_TIV_RE = re.compile(r"trade-in value of \$([\d,]+)(?:\s*-\s*\$?([\d,]+))?", re.I)
_AC_DEVICES_RE = re.compile(
    r"trade-in of (?:an? |any )?((?:(?!trade-in of|eligible smartphone)[^;])+?),? in any condition",
    re.I)


def is_page_text(text: str | None) -> bool:
    """True when a "card" is really the whole listing page.

    A promo tile without its own price made the card search climb to the page
    container (2026-12-30: "Galaxy Z Flip8" carried the S26 Ultra's price)."""
    text = text or ""
    return "Filter & sort" in text or text.count("Quick view") > 1


_BLOCK_RE = re.compile(r"minimum trade-in value must be \$([\d,]+)", re.I)
_LIST_RE = re.compile(
    r"Eligible (?:\W*(any condition|AYAC)\W*)?Trade-in devices(?: with min\. \$[\d,]+(?:-\$?[\d,]+)? TiV)?\s*:",
    re.I)
_MAKER_RE = re.compile(
    r"\b(Non-Any Condition Samsung|Apple iPhone|Samsung Galaxy|Google(?: Pixel)?|Other)\s*:", re.I)
_MAKERS = {"non-any condition samsung": "Galaxy", "apple iphone": "iPhone",
           "samsung galaxy": "Galaxy", "google": "Pixel", "google pixel": "Pixel"}


def parse_att_device_lists(detail_text: str | None) -> dict[int, list[dict]]:
    """Phones AT&T names per minimum trade-in value.

    {290: [{"anyCondition": False, "maker": "iPhone", "devices": [...]}]}.
    Names stay as AT&T writes them, minus the maker already in the heading."""
    text = detail_text or ""
    start = text.find("Eligible Trade-in Devices:")
    if start < 0:
        return {}
    section = re.split(r"Next Up Anytime:|Trade-in Offer Details|Discounts:", text[start:])[0]
    blocks = list(_BLOCK_RE.finditer(section))
    found: dict[int, list[dict]] = {}
    for i, block in enumerate(blocks):
        end = blocks[i + 1].start() if i + 1 < len(blocks) else len(section)
        body = section[block.end():end].split("To qualify for")[0]
        groups = []
        heads = list(_LIST_RE.finditer(body))
        for j, head in enumerate(heads):
            chunk = body[head.end():heads[j + 1].start() if j + 1 < len(heads) else None]
            makers = list(_MAKER_RE.finditer(chunk))
            for k, name in enumerate(makers):
                maker = _MAKERS.get(name.group(1).lower(), "기타")
                names = chunk[name.end():makers[k + 1].start() if k + 1 < len(makers) else None]
                devices = [re.sub(rf"^{maker} (?=\S)", "", d.strip(" ."))
                           for d in re.split(r"[,;]", names)]
                devices = list(dict.fromkeys(d for d in devices if d))
                if devices:
                    groups.append({"anyCondition": bool(head.group(1)),
                                   "maker": maker, "devices": devices})
        if groups:
            found.setdefault(int(block.group(1).replace(",", "")), groups)
    return found


def parse_att_trade_steps(detail_text: str | None, model: str) -> list[dict]:
    """Every stated credit for ``model`` with the trade-in it requires.

    [{credit, tier, orHigher, tivMin, devices|None, anyCondition}]. AT&T states
    a top credit and, in brackets, a reduced one for older phones or a lower
    trade-in value; only the top one used to be kept. Legacy-plan sentences
    ("Customers on legacy Starter ...") are not part of the current ladder."""
    start = (detail_text or "").find("Discounts:")
    if start < 0:
        return []
    section = re.split(r"Purchase Requirements", detail_text[start:])[0]
    matches = list(_AMOUNT_RE.finditer(section))
    steps, plan, models = [], None, []
    for i, match in enumerate(matches):
        clause = section[match.start():
                         matches[i + 1].start() if i + 1 < len(matches) else None]
        lead = re.split(r"\. ", section[:match.start()])[-1]
        if re.search(r"customers on", lead, re.I):
            continue
        named = _PLAN_RE.search(clause)
        if named and PLAN_TIER_MAP.get(named.group(1).lower()):
            plan = (PLAN_TIER_MAP[named.group(1).lower()], bool(named.group(2)))
        elif re.search(r"any eligible unlimited plan", clause, re.I):
            plan = ("low", True)
        off = re.match(r"[^$]*\$[\d,.]+ off (?:the )?([^.]{1,140}?) with (?!trade-in value)",
                       clause, re.I)
        # A bracketed reduced credit names no model: it keeps the sentence's.
        if off and not re.search(r"trade", off.group(1), re.I):
            models = _split_models(off.group(1))
        value = _TIV_RE.search(clause)
        if not plan or not value or (
                models is not None and model_key(model) not in
                {model_key(m) for m in models}):
            continue
        devices = _AC_DEVICES_RE.search(clause)
        steps.append({
            "credit": float(match.group(1).replace(",", "")),
            "tier": plan[0], "orHigher": plan[1],
            "tivMin": int(value.group(1).replace(",", "")),
            "devices": devices.group(1).strip() if devices else None,
            "anyCondition": bool(devices)})
    return steps


def trade_step_rows(steps: list[dict], retail: float | None,
                    device_lists: dict[int, list[dict]] | None = None) -> list[dict]:
    """Steps -> rows by trade-in value band, High/Mid/Low credit per row."""
    bands = sorted({s["tivMin"] for s in steps}, reverse=True)
    rows, listed = [], set()
    for idx, band in enumerate(bands):
        amounts = []
        for tier in ("high", "mid", "low"):
            credits = [s["credit"] for s in steps if s["tivMin"] <= band and (
                s["tier"] == tier or s["orHigher"]
                and TIER_ORDER.index(s["tier"]) < TIER_ORDER.index(tier))]
            best = max(credits) if credits else None
            amounts.append(best if best is None or retail is None
                           else round(min(best, retail), 2))
        # A device list belongs to the best band it opens.
        devices = next((s["devices"] for s in steps if s["tivMin"] == band
                        and s["devices"] and s["devices"] not in listed), None)
        listed.add(devices)
        rows.append({
            "label": f"Tier{idx + 1}",
            "generationRule": (f"{devices}, any condition; or " if devices else "")
            + f"trade-in value ${band}"
            + (f"-{bands[idx - 1] - 1}" if idx else " or more"),
            "eligibleDevices": [], "devicesText": devices,
            "anyCondition": bool(devices), "tivMin": band,
            "tivMax": bands[idx - 1] - 1 if idx else None,
            "amountsByPlanTier": amounts, "amountUnit": "credit_total",
            "deviceLists": (device_lists or {}).get(band, [])})
    return rows
