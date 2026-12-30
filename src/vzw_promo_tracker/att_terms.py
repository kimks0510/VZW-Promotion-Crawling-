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
