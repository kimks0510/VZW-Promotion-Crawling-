"""Full-depth promotion records (NAx-style schema) from public sources.

Depth target: one record per promotion split by category
(T/I / EIP / CRM / ETC) and line action, with High/Mid/Low plan tiers
(actual plan names recorded inside each tier), trade-in detail, dates and
follow-up terms *when the public source states them*. Anything the source
does not state stays null and is listed in ``unknownFields`` (reported as
미확인); values are never invented to fill the format. CRM offers, target
segments/sizes and follow-up plans are not public data and need an internal
calendar merged in -- they are always unknown here.

Counting rule (two views, both written by the collector script):
  * by-model view: one record per (model x promotion). This is what a
    per-model query shows, e.g. a bundle repeated on 73 models counts 73.
  * entity view: records grouped by promotionId; the same bundle is ONE
    promotion entity whose ``queryModels`` lists every model it attaches
    to (internal-reporting style). Per-model amount differences, when a
    promotion's credit/monthly/retail varies by model, are preserved in
    ``legacy.modelVariants`` and the entity headline amounts become null
    instead of picking one model's numbers.

Sources (public only; no login, no personal info, no block bypass):
  * Verizon: Grid API ``GET /us/json/smartphones`` DPP ``allPromotions``
    for every product (the old snapshot collapsed each model to its best
    1 offer; the payload already carries every promotion).
  * T-Mobile / AT&T: the existing public snapshots
    (``tmobile-snapshot.json`` / ``att-snapshot.json``) converted to the
    same schema. AT&T live collection is 403-blocked from datacenter IPs,
    so its deep file carries the preserved snapshot's own date and a
    stale flag -- never presented as current.
"""
from __future__ import annotations

import html
import json
import hashlib
import re
import time
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import date, datetime, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from .att_terms import (
    SIBLING_RETAIL_REFERENCE, is_page_text, model_key, parse_att_tier_offers,
    parse_att_device_lists, parse_att_trade_steps, tier_credits_for_model,
    trade_step_rows)
from .plan_catalog import (
    VERIZON_PLAN_ID_TIER as _CATALOG_TIER, tmobile_plans_in_text,
    verizon_plan_entry)

VERIZON_BASE = "https://www.verizon.com"
VERIZON_GRID_URL = f"{VERIZON_BASE}/us/json/smartphones"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

CATEGORIES = ("T/I", "EIP", "CRM", "ETC")
LINE_ACTIONS = ("NEW_PORT", "NEW_NON_PORT", "NEW", "UPG", "UPG_NON_HPU",
                "AAL_PORT", "AAL_NON_PORT", "AAL", "BYOD_PLUS", "PORT_IN",
                "UNKNOWN")

# Verizon planId -> tier; verified from the promotion-detail shell mapping.
VERIZON_PLAN_ID_TIER = _CATALOG_TIER
CARRIER_TIER_PLANS = {
    "Verizon": {1: ("High", ["Unlimited Ultimate"]),
                2: ("Mid", ["Unlimited Plus"]),
                3: ("Low", ["Unlimited Welcome"])},
    # T-Mix replaced Experience Beyond/More/Essentials (late Oct 2026):
    # Loaded $95+/3 Picks, More $75+/2 Picks, Standard $55+/1 Pick.
    # Saver $45 sits outside the ladder (like Verizon Simplicity).
    "T-Mobile": {1: ("High", ["T-Mix Loaded"]),
                 2: ("Mid", ["T-Mix More"]),
                 3: ("Low", ["T-Mix Standard"])},
    # AT&T 2.0 ladder evidenced in detail terms / appreciation page.
    "AT&T": {1: ("High", ["AT&T Premium 2.0"]),
             2: ("Mid", ["AT&T Extra 2.0"]),
             3: ("Low", ["AT&T Value 2.0"])},
}
FLOW_ACTION = {"NSE": "NEW", "AAL": "AAL", "EUP": "UPG"}
PROMO_CATEGORY = {"TRADEIN_PROMO": "T/I", "BIC": "EIP", "SIMPLE": "EIP",
                  "BICBMSM": "ETC"}
# Fields no public source states; always unknown in this collector.
# startDate/endDate are site-stated dates only; the promotion period is
# derived from daily-run observation (observedPeriod), not a gap item.
# lineCharge/followUp/crm are internal-calendar fields (see
# internal_calendar.py); public collection leaves them unknown and the
# import merge fills them when the user drops an internal file in.
ALWAYS_UNKNOWN = ["lineCharge", "followUp", "crm"]


def utc_today() -> str:
    return datetime.now(timezone.utc).date().isoformat()


def fetch_json(url: str):
    """Return (status, payload|None, error|None). Never bypasses a block."""
    try:
        req = Request(url, headers={"User-Agent": UA, "Accept-Language": "en-US"})
        with urlopen(req, timeout=60) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8")), None
    except HTTPError as exc:
        return exc.code, None, f"HTTP {exc.code}"
    except Exception as exc:  # network boundary: record, do not bypass
        return None, None, str(exc)


# ---------------------------------------------------------------- Verizon

TIER_LABELS = {1: "high", 2: "mid", 3: "low"}


def tier_status_of(rec: dict) -> dict:
    """Per-tier status: filled / ineligible / not_applicable / unknown.

    Structured copy in legacy.tierStatus; unknownFields suffixes carry
    the same distinction for report rendering (미적용/해당 없음 vs 미확인).
    """
    stored = (rec.get("legacy") or {}).get("tierStatus") or {}
    status = {}
    for tier_no, label in TIER_LABELS.items():
        tier = next((t for t in rec.get("planTiers") or []
                     if t["tier"] == tier_no), None)
        if tier is not None and tier.get("credit") is not None:
            status[label] = "filled"
        elif label in stored:
            status[label] = stored[label]
        elif not rec.get("planTiers"):
            status[label] = "not_applicable"
        else:
            status[label] = "unknown"
    return status


def matched_plans_of(rec: dict) -> list[dict]:
    """Plans this offer provably matches, from eligibility evidence.

    Eligibility, not filled amounts: a sibling-filled tier amount does
    not make that tier matched. Every legacy.planId appears exactly
    once (catalog name, off-ladder Simplicity variant, or explicit
    unmapped legacy entry -- never dropped, never lumped). Literal
    T-Mobile plan names in terms keep current/legacy/segment status.
    Wearable $15+/mo resolves to Watch Plan Plus 3.0 (verified live
    2026-12-20); generic eligible-plan text stays raw + 미확인.
    """
    legacy = rec.get("legacy") or {}
    notes = rec.get("eligibilityNotes") or []
    requirement = next((n for n in notes if re.search(
        r"plan required|\+/mo\.? plan|eligible .*plan", n, re.I)), None) \
        or legacy.get("plan")
    matched, seen_ids = [], set()
    for pid in legacy.get("planIds") or []:
        if str(pid) in seen_ids:
            continue
        seen_ids.add(str(pid))
        entry = verizon_plan_entry(str(pid))
        entry["requirement"] = requirement
        matched.append(entry)
    text = " ".join(str(x or "") for x in (
        rec.get("title"), requirement, " ".join(notes),
        legacy.get("rawText"), legacy.get("detailText")))
    if rec.get("carrier") == "T-Mobile":
        known = {m["name"].lower() for m in matched}
        for entry in tmobile_plans_in_text(text):
            if entry["name"].lower() not in known:
                entry["requirement"] = requirement
                matched.append(entry)
        if re.search(r"\$15\+/mo", text) and not any(
                "Watch Plan" in m["name"] for m in matched):
            matched.append({"name": "Watch Plan Plus 3.0", "tier": None,
                            "status": "wearable",
                            "requirement": requirement, "planIds": []})
        if (legacy.get("etcKind") == "byod_saver" or
                "BYOD Saver" in str(rec.get("title") or "")) and not any(
                "Saver" in m["name"] for m in matched):
            matched.append({"name": "T-Mix Saver", "tier": None,
                            "status": "off-ladder",
                            "requirement": requirement, "planIds": []})
        if legacy.get("etcKind") == "segment_plan" and legacy.get("plan"):
            name = legacy["plan"]
            if not any(m["name"].lower() == name.lower() for m in matched):
                matched.extend(tmobile_plans_in_text(name) or
                               [{"name": name, "tier": None,
                                 "status": "segment",
                                 "requirement": requirement, "planIds": []}])
    if matched:
        return matched
    # No planId/literal name: filled tiers are the only evidence left
    # (AT&T eligible-unlimited floor etc.), labeled as such.
    for tier in rec.get("planTiers") or []:
        if tier.get("credit") is not None or tier.get("monthly") is not None:
            for name in tier.get("planNames") or []:
                matched.append({"name": name, "tier": tier.get("label"),
                                "status": "current",
                                "requirement": requirement, "planIds": []})
    if matched:
        return matched
    if any("simplicity" in u.lower() for u in rec.get("unknownFields") or []) or \
            any("Simplicity" in n for n in notes):
        return [{"name": "Simplicity Plan", "tier": None,
                 "status": "off-ladder",
                 "requirement": requirement or "Simplicity Plan required.",
                 "planIds": []}]
    if requirement:
        return [{"name": requirement, "tier": None, "status": "unknown",
                 "requirement": requirement, "planIds": []}]
    return []


def attach_matched_plans(records: list[dict]) -> None:
    for rec in records:
        rec["matchedPlans"] = matched_plans_of(rec)
        unmapped = [m["planIds"][0] for m in rec["matchedPlans"]
                    if m.get("status") == "unmapped" and m.get("planIds")]
        unknown = rec.setdefault("unknownFields", [])
        for pid in unmapped:
            tag = f"matchedPlans.planId.{pid}(unmapped)"
            if tag not in unknown:
                unknown.append(tag)


def _verizon_plan_tiers(promo: dict, credit, monthly, actions=()):
    """Fill only tiers evidenced by planIds / planReqmt; others null."""
    req = promo.get("planReqmt") or ""
    if "Any plan" in req:
        evidenced = {1, 2, 3}
    elif "Simplicity" in req:
        # Simplicity sits outside the High/Mid/Low ladder.
        return [], ["planTiers(simplicity-outside-high-mid-low)"]
    else:
        evidenced = {VERIZON_PLAN_ID_TIER[str(p)] for p in promo.get("planIds") or []
                     if str(p) in VERIZON_PLAN_ID_TIER}
    tiers, unknown = [], []
    for tier in (1, 2, 3):
        label, names = CARRIER_TIER_PLANS["Verizon"][tier]
        if tier in evidenced:
            tiers.append({"tier": tier, "label": label, "planNames": names,
                          "credit": credit, "monthly": monthly})
        else:
            tiers.append({"tier": tier, "label": label, "planNames": names,
                          "credit": None, "monthly": None})
            if list(actions) == ["UPG"]:
                # This entity is ineligible at lower tiers (planIds /
                # planReqmt evidence); a hidden sibling may exist
                # (rotation proves Mid/Low siblings for BIC) but its
                # amount is unknown until rotation fills it.
                unknown.append(
                    f"planTiers.{label.lower()}"
                    "(entity-ineligible-sibling-unknown)")
            else:
                unknown.append(f"planTiers.{label.lower()}")
    return tiers, unknown


def _benefit_model(promo: dict, headline: str) -> str:
    badge = ((promo.get("promoBadgeMessages") or [{}])[0].get("badgeText") or "")
    match = re.search(r"on an? (.+?)\s*$", badge.strip())
    if promo.get("promoType") == "BICBMSM" and match:
        return match.group(1).strip()
    return headline


def verizon_records(payload: dict, observed: str) -> tuple[list[dict], list[dict]]:
    """Grid API payload -> (by-model records, skipped products)."""
    records, skipped = [], []
    products = list((payload.get("productListById") or {}).values())
    for product in products:
        display = html.unescape(product.get("displayName") or "").strip()
        price = product.get("price") or {}
        dpp = price.get("DPP") or {}
        promos = (((dpp.get("promotion") or {}).get("price") or {})
                  .get("allPromotions") or [])
        if not promos:
            skipped.append({
                "displayName": display, "brand": product.get("brandName"),
                "reason": ("FRP-only (unlocked, no DPP)" if "DPP" not in price
                           else "DPP present but promotion=null (no allPromotions)")})
            continue
        retail_raw = (price.get("FRP") or {}).get("originalPrice")
        retail = float(retail_raw) if retail_raw is not None else None
        term = int(dpp.get("contractTerm") or 36)
        headline = display.replace("Samsung ", "", 1)
        for promo in promos:
            credit, monthly = promo.get("discAmount"), promo.get("discountedPrice")
            flows = promo.get("eligibleFlows") or []
            actions = [FLOW_ACTION[f] for f in flows if f in FLOW_ACTION] or ["UNKNOWN"]
            if promo.get("isPortInRestricted") is False:
                # No device-credit port split exists publicly (696/696
                # promos unrestricted): Port and Non-Port are the same
                # amount, so both actions are stated, not unknown.
                expanded = []
                for action in actions:
                    if action == "NEW":
                        expanded += ["NEW_PORT", "NEW_NON_PORT"]
                    elif action == "AAL":
                        expanded += ["AAL_PORT", "AAL_NON_PORT"]
                    else:
                        expanded.append(action)
                actions = expanded
            tiers, unknown = _verizon_plan_tiers(promo, credit, monthly, actions)
            if actions == ["UNKNOWN"]:
                unknown.append("lineActions")
            badge_msg = (promo.get("promoBadgeMessages") or [{}])[0]
            badge = (badge_msg.get("badgeText") or "").strip()
            detail = badge_msg.get("badgeToolTipUrl")
            category = PROMO_CATEGORY.get(promo.get("promoType"), "ETC")
            unknown += ALWAYS_UNKNOWN
            if category == "T/I":
                unknown.append("tradeIn.generationTiers")
            notes = [x for x in [
                promo.get("planReqmt"),
                f"promoType={promo.get('promoType')}",
                f"campaignIds={promo.get('campaignIds')}",
                f"sedOfferId={promo.get('sedOfferId')}",
                f"isPortInRestricted={promo.get('isPortInRestricted')}",
                "up-to credit: actual amount depends on trade-in device"
                if category == "T/I" else None,
                # discountedPrice is the headline phone's DPP monthly while
                # discAmount is the benefit device's credit for bundles.
                "bundle: headlineMonthly is headline-device DPP monthly from "
                "Grid API discountedPrice; headlineCredit applies to benefitModel"
                if promo.get("promoType") == "BICBMSM" else None,
            ] if x]
            records.append({
                "id": f"verizon-{product.get('productId')}-{promo.get('promotionId')}",
                "carrier": "Verizon",
                "brand": product.get("brandName") or "미확인",
                "queryModels": [headline],
                "headlineModel": headline,
                "benefitModel": _benefit_model(promo, headline),
                "benefitType": "bill_credits" if category in ("T/I", "EIP") else "discount",
                "category": category,
                "title": "Simplicity" if promo.get("promoType") == "SIMPLE" else None,
                "lineActions": actions,
                "lineActionRaw": "/".join(flows) + (f" ({badge})" if badge else ""),
                "planTiers": tiers,
                "headlineCredit": credit,
                "headlineMonthly": monthly,
                "retail": retail,
                "termMonths": term,
                "tradeIn": {"required": category == "T/I", "anyCondition": None,
                            "generationTiers": []},
                "startDate": None, "endDate": None, "endDateUndetermined": False,
                "followUp": None, "crm": None, "lineCharge": None,
                "eligibilityNotes": notes,
                "source": {"type": "public_grid",
                           "url": (VERIZON_BASE + detail
                                   if detail and detail.startswith("/")
                                   else VERIZON_GRID_URL),
                           "label": "Verizon Grid API (/us/json/smartphones) DPP allPromotions"},
                "observedDate": observed,
                "confidence": "High",
                "rawText": badge,
                "evidence": None,
                "unknownFields": sorted(set(unknown)),
                "legacy": {"tierStatus": (
                               {t: "not_applicable" for t in TIER_LABELS.values()}
                               if not tiers else {
                                   TIER_LABELS[t["tier"]]: (
                                       "filled" if t["credit"] is not None else
                                       "ineligible" if actions == ["UPG"]
                                       else "unknown")
                                   for t in tiers}),
                           "promotionId": promo.get("promotionId"),
                           "promoType": promo.get("promoType"),
                           "campaignIds": promo.get("campaignIds"),
                           "planIds": promo.get("planIds"),
                           "eligibleFlows": flows,
                           "storage": product.get("skuStorage"),
                           "productId": product.get("productId"),
                           "sedOfferId": promo.get("sedOfferId"),
                           "isPortInRestricted": promo.get("isPortInRestricted"),
                           "canonicalUrl": product.get("canonicalUrl"),
                           "sorId": product.get("defaultSkuId"),
                           "defaultSkuId": product.get("defaultObjSkuId")},
            })
    return records, skipped


def group_entities(records: list[dict]) -> list[dict]:
    """Group by-model records into promotion entities by promotionId.

    Records without a promotionId stay singletons. The entity keeps every
    attached model in ``queryModels``; amounts that vary by model move to
    ``legacy.modelVariants`` with headline amounts null (미확인 at entity
    level) rather than silently keeping one model's numbers.
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        key = (rec.get("legacy") or {}).get("promotionId") or rec["id"]
        groups[str(key)].append(rec)
    entities = []
    for key, group in groups.items():
        entity = deepcopy(group[0])
        models = sorted({m for r in group for m in r.get("queryModels") or []})
        entity["queryModels"] = models
        entity["id"] = f"{group[0]['carrier'].lower()}-entity-{key}"
        legacy = entity.setdefault("legacy", {})
        legacy["modelCount"] = len(group)
        legacy["byModelRecordIds"] = [r["id"] for r in group]
        if len(group) > 1:
            entity["headlineModel"] = models[0] if len(models) == 1 else (
                f"{group[0].get('benefitModel') or key} (외 {len(models) - 1}개 모델 공통)"
                if group[0]["category"] == "ETC" else f"{len(models)}개 모델 공통")
            variants = [{"model": r["headlineModel"],
                         "credit": r.get("headlineCredit"),
                         "monthly": r.get("headlineMonthly"),
                         "retail": r.get("retail")} for r in group]
            legacy["modelVariants"] = variants
            for field in ("headlineCredit", "headlineMonthly", "retail"):
                if len({str(v[{"headlineCredit": "credit",
                                "headlineMonthly": "monthly",
                                "retail": "retail"}[field]]) for v in variants}) > 1:
                    entity[field] = None
                    entity["unknownFields"] = sorted(
                        set(entity.get("unknownFields") or [])
                        | {f"{field}(varies-by-model; see legacy.modelVariants)"})
            # Tier amounts that vary by model are likewise not entity facts.
            for tier in entity.get("planTiers") or []:
                for field in ("credit", "monthly"):
                    values = {str(next((t.get(field) for t in r.get("planTiers") or []
                                         if t["tier"] == tier["tier"]), None))
                              for r in group}
                    if len(values) > 1:
                        tier[field] = None
            entity["eligibilityNotes"] = list(entity.get("eligibilityNotes") or []) + [
                f"entity view: 1 promotion attached to {len(models)} models; "
                "per-model amounts in legacy.modelVariants / by-model file"]
        entities.append(entity)
    entities.sort(key=lambda r: (r["category"], r["id"]))
    return entities


# ------------------------------------------------- T-Mobile / AT&T legacy

_DATE_RE = re.compile(r"\b(?:through|ends?|until)\s+(\d{1,2})/(\d{1,2})/(\d{4})\b", re.I)


def _legacy_line_actions(promo: dict, carrier: str = "") -> tuple[list[str], list[str]]:
    """Line action from requirement phrasing in the full-terms text.

    Boilerplate ("upgrade fee", "early upgrade may stop credits") appears
    on nearly every offer, so only requirement phrasing counts. Trade-in
    with no new-line wording is an existing-line upgrade (flagged as
    inference in eligibilityNotes by the caller via legacy flag).
    """
    field = str(promo.get("lineAction") or "").lower()
    text = " ".join(str(promo.get(k) or "") for k in
                    ("headline", "rawText", "detailText")).lower()
    actions, unknown = [], []
    port = "port-in" in text and bool(re.search(
        r"port-in\s*(?:\(|required|from|your)", text))
    new_line = bool(re.search(r"new (?:voice )?line", text)) or "new line" in field
    if port and new_line:
        actions.append("NEW_PORT")
    elif re.search(r"add a (?:new )?line", text):
        actions.append("AAL")
    elif new_line:
        # Terms say "new voice line" for both brand-new and add-a-line;
        # port is not required, so Non-Port is stated, NEW-vs-AAL is not.
        actions.append("NEW_NON_PORT")
        unknown.append("lineActions.new_vs_aal")
    if "no new line activation" in text:
        actions.append("UPG")  # Picks-only existing-customer mechanic
    if re.search(r"eligible upgrade|upgrade (?:required|an existing|your existing)"
                 # AT&T eligibility: "New and existing customers
                 # activating a new line or upgrading an existing
                 # line" -- explicit UPG, not boilerplate.
                 r"|upgrading an existing line", text) \
            or field == "upgrade":
        actions.append("UPG")
    if not actions and ("wearable service" in text or "watch line" in text):
        # Wearable line must be active/added; terms never say "new
        # line" -- inferred AAL, flagged (exhaust 2026-12-19).
        actions.append("AAL")
        unknown.append("lineActions.wearable_inferred")
    trade_text = bool(re.search(r"with trade\b|trade in an eligible", text))
    if not actions and (promo.get("tradeIn") or trade_text) and carrier == "T-Mobile":
        actions.append("UPG")
        unknown.append("lineActions.upg_inferred_from_trade_only")
    if not actions:
        actions, unknown = ["UNKNOWN"], ["lineActions"]
    return actions, unknown


_THRESHOLD_RE = re.compile(r"\$(\d+)\+/mo\.? plan", re.I)
_PICKS_RE = re.compile(r"requires? (\d+) picks", re.I)
_ANCHOR_RE = re.compile(
    r"(?:Save:?\s*|[/;]\s*)\$([\d,]+(?:\.\d{2})?):\s*"
    r"([A-Za-z0-9][A-Za-z0-9 +]*?)(?=\s*/|\)|;|$)", re.I)


def _tmobile_tiers(promo: dict, unknown: list[str]) -> list[dict]:
    """T-Mix ladder from the plan-price threshold in the terms.

    $95+ = Loaded only, $75+ = More+Loaded, $55+ = all three, same
    advertised amount for every qualifying tier. A tier below the
    threshold is ineligible for that offer (미적용), not 미확인 --
    no reduced lower-tier amount is published. Picks are separate
    (pool grows with line count; Picks != tier).
    """
    text = " ".join(str(promo.get(k) or "") for k in
                    ("headline", "rawText", "detailText"))
    match = _THRESHOLD_RE.search(text)
    if match and int(match.group(1)) not in (55, 75, 95):
        match = None  # legacy/other threshold: keep snapshot ladder
    ladder = promo.get("tierLadder") or {}
    tiers = []
    for tier, key in ((1, "high"), (2, "mid"), (3, "low")):
        label, names = CARRIER_TIER_PLANS["T-Mobile"][tier]
        monthly = ladder.get(key)
        if match:
            threshold = int(match.group(1))
            qualifies = threshold <= {1: 95, 2: 75, 3: 55}[tier]
            monthly = promo.get("monthly") if qualifies else None
            if not qualifies:
                unknown.append(f"planTiers.{label.lower()}(ineligible-below-threshold)")
        elif monthly is None:
            unknown.append(f"planTiers.{label.lower()}")
        tiers.append({"tier": tier, "label": label, "planNames": names,
                      "credit": promo.get("credit") if monthly is not None else None,
                      "monthly": monthly})
    return tiers


def fill_tmobile_picks(records: list[dict], page: dict) -> int:
    """Lower-plan amounts from T-Mobile's phone pages (3/2/1 Picks).

    The offer pages this collector reads state the top amount only. The phone
    pages list every Pick count but refuse automated browsers, so they are
    read by hand into tmobile-plan-amounts.json. An entry is used only while
    the amount collected today still equals the one read with it: when
    T-Mobile changes the offer, the lower plans go back to blank.
    """
    filled = 0
    for rec in records:
        amounts = ((page.get("offers") or {}).get(rec["headlineModel"])
                   or {}).get(rec["category"])
        need, retail = rec["legacy"].get("picksRequired"), rec.get("retail")
        if not amounts or not need or not retail:
            continue
        # null = "On Us": the whole price.
        credit = {int(n): round(min(retail if v is None else v, retail), 2)
                  for n, v in amounts.items()}
        if abs(credit.get(need, -1) - (rec.get("headlineCredit") or 0)) > 1:
            continue
        for tier in rec["planTiers"]:
            picks = 4 - tier["tier"]  # Loaded 3, More 2, Standard 1
            if picks >= need or picks not in credit:
                continue
            tier.update(credit=credit[picks], picks=picks,
                        monthly=round((retail - credit[picks])
                                      / (rec.get("termMonths") or 36), 2))
            label = tier["label"].lower()
            rec["unknownFields"] = [u for u in rec["unknownFields"]
                                    if not u.startswith(f"planTiers.{label}")]
            rec["legacy"].setdefault("tierStatus", {})[label] = "filled"
            filled += 1
        # Lesser trade-ins: each Pick count is an offer with its own amounts.
        groups = (rec.get("tradeIn") or {}).get("generationTiers") or []
        for group, lower in zip(groups[1:], page["offers"][rec["headlineModel"]]
                                .get("lowerTradeIn") or []):
            group["amountsByPlanTier"] = [
                lower.get(str(4 - tier["tier"]), old) for tier, old in
                zip(rec["planTiers"], group["amountsByPlanTier"])]
        rec["legacy"]["pickAmountsObserved"] = page.get("observed")
    return filled


def add_tmobile_flip8(records: list[dict], page: dict) -> int:
    """The Z Flip8 new-line offer, which T-Mobile's offer list leaves out.

    Its phone page gave the same amounts per Pick as the Z Fold8's, so it is
    shown only while the collected Fold8 offer still has them."""
    model, amounts = "Galaxy Z Flip8", (page.get("offers") or {}).get("Galaxy Z Flip8", {}).get("EIP")
    mine = [r for r in records if r["headlineModel"] == model]
    twin = next((r for r in records if r["headlineModel"] == "Galaxy Z Fold8"
                 and r["category"] == "EIP" and amounts
                 and [t["credit"] for t in r["planTiers"]]
                 == [amounts.get(n) for n in "321"]), None)
    retail = next((r["retail"] for r in mine if r.get("retail")), None)
    if not twin or not retail or any(r["category"] == "EIP" for r in mine):
        return 0
    rec = json.loads(json.dumps(twin))
    for tier in rec["planTiers"]:
        tier["credit"] = min(tier["credit"], retail)
        tier["monthly"] = round((retail - tier["credit"]) / rec["termMonths"], 2)
    rid, label = "phone-page-z-flip8-eip", f"T-Mobile 기종 페이지 ({page.get('observed')} 확인)"
    keep = ("mechanic", "plan", "lineAction", "picksRequired", "fees", "lineChargeUpTo",
            "pickAmountsObserved", "tierStatus")
    rec.update({
        "id": f"tmobile-{rid}", "queryModels": [model], "headlineModel": model,
        "benefitModel": model, "retail": retail, "rawText": None, "evidence": None,
        "headlineCredit": rec["planTiers"][0]["credit"],
        "headlineMonthly": rec["planTiers"][0]["monthly"],
        "eligibilityNotes": [f"금액 출처: {label}"] + twin["eligibilityNotes"][:1],
        "source": {"type": "public_terms", "label": label,
                   "url": "https://www.t-mobile.com/cell-phone/samsung-galaxy-z-flip8"},
        "legacy": {"offerId": rid, **{k: v for k, v in twin["legacy"].items() if k in keep}}})
    rec.pop("observedPeriod", None)
    records.append(rec)
    return 1


def _trade_anchors(promo: dict) -> list[dict]:
    """Structured anchor amounts from terms ("Save $X: <device>").

    T-Mobile's split is flagship-vs-budget, not a generation cut, so
    anchors are recorded as-is; no N-4/N-5 tiers are fabricated.
    """
    text = " ".join(str(promo.get(k) or "") for k in ("rawText", "detailText"))
    anchors, seen = [], set()
    for amount, device in _ANCHOR_RE.findall(text):
        device = device.strip()
        key = (amount, device.lower())
        if device and key not in seen:
            seen.add(key)
            anchors.append({"device": device,
                            "credit": float(amount.replace(",", "")),
                            # e.g. literal "iPhone 1" in official terms:
                            # source truncation, never guess the model.
                            "deviceNameTruncated": bool(re.search(
                                r"\b(iPhone|Galaxy|Pixel) \d$", device))})
    return anchors[:6]


_BRAND_BY_MODEL = (("Galaxy", "Samsung"), ("iPhone", "Apple"),
                   ("Pixel", "Google"))


def _att_repair_and_expand(promos: list[dict]) -> list[dict]:
    """Repair AT&T tier ladders from detail terms; expand siblings.

    The preserved snapshot may predate a parser fix (e.g. the iPhone
    Value sentence has no "AT&T" prefix, Samsung Extra/Value omit
    "or higher"), so missing ladder tiers are re-derived here from
    the already-collected detailText -- a 403-preserved snapshot then
    still yields complete deep records. Models named in a tier
    sentence but with no Grid card of their own (Galaxy S26+,
    Galaxy Z Flip8, iPhone 17 in the 2026-12-19/20 terms) become
    their own snapshot-shaped promos, deduplicated across the cards
    whose terms repeat the same offer. Retail for a sibling comes
    only from SIBLING_RETAIL_REFERENCE, labeled cross-carrier; with
    no reference the record keeps its stated credits and retail /
    monthly stay 미확인 rather than being estimated.
    """
    promos = deepcopy(promos)
    existing = {model_key(p.get("model") or "") for p in promos}
    siblings: dict[str, dict] = {}
    # Tier offers from every card's terms: a model whose own PDP capture
    # has no tier sentences (Galaxy S26+, iPhone 17) is still named in
    # a sibling card's terms with its Extra/Value credits.
    all_offers = []
    for _p in promos:
        all_offers.extend(parse_att_tier_offers(
            _p.get("detailText") or "", _p.get("model")))
    for promo in promos:
        if not promo.get("tierCredits") and promo.get("mechanic") == "Trade-in":
            cross = tier_credits_for_model(all_offers, promo.get("model") or "")
            if cross and promo.get("retail") is not None:
                term_x = promo.get("term") or 36
                ladder_x = promo.setdefault(
                    "tierLadder", {"low": None, "mid": None, "high": None})
                credits_x = promo.setdefault("tierCredits", {})
                for tier, (credit, _src) in cross.items():
                    credits_x.setdefault(
                        tier, round(min(credit, promo["retail"]), 2))
                    # Recompute: a PDP record's ladder holds plain
                    # retail/term, which the stated credit replaces.
                    ladder_x[tier] = round(
                        max(0.0, promo["retail"] - credit) / term_x, 2)
                if promo.get("credit") in (None, 0):
                    headline = next((cross[t][0] for t in ("high", "mid", "low")
                                     if t in cross), None)
                    if headline:
                        promo["credit"] = round(
                            min(headline, promo["retail"]), 2)
                        promo["monthly"] = ladder_x.get("high", promo.get("monthly"))
        # EIP single-credit offers: terms state a qualifying-unlimited
        # requirement with no tier split (PDP captures: "new line on
        # installment with qualifying unlimited plan. No trade-in
        # required. Savings via bill credits"), and the cards whose
        # terms do state a floor put it at Value 2.0 ($60/mo) with the
        # same monthly at every tier. Fill all tiers with the
        # advertised monthly instead of 미확인. Credit-0 PDP records
        # are plain installment with no promotion credit at any tier:
        # monthly is the same everywhere, credit 0, MRC computable.
        if (promo.get("mechanic") == "EIP" and not promo.get("tierCredits")
                and promo.get("monthly") is not None):
            ladder_e = promo.setdefault(
                "tierLadder", {"low": None, "mid": None, "high": None})
            for tier in ("low", "mid", "high"):
                if ladder_e.get(tier) is None:
                    ladder_e[tier] = promo["monthly"]
        # Single-credit EIP offers whose terms state only a plan floor
        # ("eligible unlimited ... starting at $60/mo ... Value 2.0")
        # carry the same advertised monthly at the floor tier and
        # above; a preserved snapshot collected before that rule
        # still has Mid/Low empty, so repair it here from the stored
        # plan text instead of reporting 미확인.
        if not promo.get("tierCredits") and promo.get("monthly") is not None:
            floor_match = re.search(
                r"(?:starting at|min\.) \$(\d+)/mo",
                str(promo.get("plan") or "") + " "
                + str(promo.get("detailText") or ""))
            floor = {60: "low", 80: "mid", 100: "high"}.get(
                int(floor_match.group(1))) if floor_match else None
            if floor:
                ladder = promo.setdefault(
                    "tierLadder", {"low": None, "mid": None, "high": None})
                for tier in ("low", "mid", "high")[
                        ("low", "mid", "high").index(floor):]:
                    if ladder.get(tier) is None:
                        ladder[tier] = promo["monthly"]
        offers = parse_att_tier_offers(promo.get("detailText") or "",
                                       promo.get("model"))
        if not offers:
            continue
        term = promo.get("term") or 36
        applicable = tier_credits_for_model(offers, promo.get("model") or "")
        if applicable and promo.get("retail") is not None:
            ladder = promo.setdefault(
                "tierLadder", {"low": None, "mid": None, "high": None})
            credits = promo.setdefault("tierCredits", {})
            for tier, (credit, _src) in applicable.items():
                credits.setdefault(
                    tier, round(min(credit, promo["retail"]), 2))
                if ladder.get(tier) is None:
                    ladder[tier] = round(
                        max(0.0, promo["retail"] - credit) / term, 2)
            if promo.get("plan") in (None, "Eligible unlimited plan"):
                promo["plan"] = "; ".join(
                    f"{applicable[t][1]['planWord']} 2.0"
                    f"{' or higher' if applicable[t][1]['orHigher'] else ''}"
                    f": up to ${applicable[t][0]:,.0f} credit"
                    for t in ("high", "mid", "low") if t in applicable)
        named = {model for offer in offers for model in (offer["models"] or [])}
        for model in sorted(named):
            if model_key(model) in existing:
                continue
            credits = tier_credits_for_model(offers, model)
            if not credits:
                continue
            sibling = siblings.get(model_key(model))
            if sibling is None:
                retail, retail_source = SIBLING_RETAIL_REFERENCE.get(
                    model, (None, None))
                offer_id = hashlib.sha256(
                    f"AT&T|sibling|{model}|{promo.get('mechanic')}"
                    .encode()).hexdigest()[:16]
                sibling = {
                    "id": f"att-{offer_id}", "offerId": offer_id,
                    "carrier": "AT&T",
                    "brand": next((b for prefix, b in _BRAND_BY_MODEL
                                   if model.startswith(prefix)),
                                  promo.get("brand")),
                    "model": model, "mechanic": promo.get("mechanic"),
                    "anyCondition": promo.get("anyCondition"),
                    "tiv": promo.get("tiv"),
                    "eligibleGenerations": None,
                    "tierLadder": {"low": None, "mid": None, "high": None},
                    "tierCredits": {},
                    "headline": None, "rawText": None,
                    "credit": None, "monthly": None, "retail": retail,
                    "retailSource": retail_source,
                    "plan": None, "lineAction": promo.get("lineAction"),
                    "tradeIn": promo.get("tradeIn"),
                    "portIn": promo.get("portIn"), "term": term,
                    "confidence": promo.get("confidence"),
                    "status": "Live direct (sibling in offer terms)",
                    "source": promo.get("source"),
                    "sourceLabel": promo.get("sourceLabel"),
                    "observed": promo.get("observed"),
                    "note": None, "detailText": promo.get("detailText"),
                    "siblingOf": [],
                }
                siblings[model_key(model)] = sibling
            if promo.get("model") not in sibling["siblingOf"]:
                sibling["siblingOf"].append(promo.get("model"))
            for tier, (credit, src) in credits.items():
                capped = (round(min(credit, sibling["retail"]), 2)
                          if sibling["retail"] is not None else credit)
                if capped > sibling["tierCredits"].get(tier, -1):
                    sibling["tierCredits"][tier] = capped
                    if sibling["retail"] is not None:
                        sibling["tierLadder"][tier] = round(
                            max(0.0, sibling["retail"] - credit) / term, 2)
                evidence = src["evidence"]
                if evidence not in (sibling["rawText"] or ""):
                    sibling["rawText"] = " ".join(
                        x for x in (sibling["rawText"], evidence) if x)
    for sibling in siblings.values():
        credits, ladder = sibling["tierCredits"], sibling["tierLadder"]
        headline_tier = next((t for t in ("high", "mid", "low")
                              if t in credits), None)
        if headline_tier:
            sibling["credit"] = credits[headline_tier]
            sibling["monthly"] = ladder.get(headline_tier)
            sibling["headline"] = f"${credits[headline_tier]:,.0f} off"
            sibling["plan"] = "; ".join(
                f"{t.capitalize()} tier: up to ${credits[t]:,.0f} credit"
                for t in ("high", "mid", "low") if t in credits)
        sibling["note"] = (
            f"No AT&T Grid card for {sibling['model']}; expanded from "
            f"the offer terms collected on "
            f"{', '.join(sibling['siblingOf'])} card(s) (see rawText "
            f"evidence). Retail: {sibling['retailSource'] or '미확인'}."
            + (" Credits capped at retail." if sibling["retail"]
               is not None else ""))
    return promos + list(siblings.values())


def fill_tmobile_devices(records: list[dict], apple: dict) -> int:
    """Name every phone in T-Mobile's iPhone trade-in tiers.

    T-Mobile prints one example per tier. Apple's store shows the T-Mobile
    credit for each old phone; its amounts order the phones into the same
    tiers. Used for CARRY_DAYS, while both sides have the same number of tiers
    and T-Mobile's own examples land in the tier T-Mobile gives them."""
    by_credit: dict[float, list[str]] = {}
    for row in apple.get("devices") or []:
        credit = row["credits"].get("T-Mobile")
        if credit:
            by_credit.setdefault(credit, []).append(row["device"])
    tiers = [by_credit[c] for c in sorted(by_credit, reverse=True)]
    filled = 0
    for rec in records:
        groups = (rec.get("tradeIn") or {}).get("generationTiers") or []
        if rec["brand"] != "Apple" or len(groups) != len(tiers) or (
                date.fromisoformat(rec["observedDate"])
                - date.fromisoformat(apple["observed"])).days > CARRY_DAYS or any(
                d in names for i, g in enumerate(groups) for d in g["eligibleDevices"]
                for j, names in enumerate(tiers) if i != j):
            continue
        for group, names in zip(groups, tiers):
            lists: dict[str, list[str]] = {}
            for name in names:
                found = re.match(r"(?:Google )?(iPhone|Galaxy|Pixel) (.+)", name)
                maker, device = found.groups() if found else ("기타", name)
                lists.setdefault(maker, []).append(device)
            group["deviceLists"] = [{"anyCondition": False, "maker": m, "devices": d}
                                    for m, d in lists.items()]
        rec["legacy"]["deviceListsRead"] = {
            "date": apple["observed"], "read": len(apple["devices"]), "listed": apple["listed"]}
        filled += 1
    return filled


def official_tmobile_offers(promo: dict, anchors: list[dict],
                            official: list[dict]) -> list[dict]:
    """Official-list entries for this trade-in offer: same maker, same plan
    floor and the same credit per tier. T-Mobile names one example phone per
    tier, but the same offer for its other plans names different ones, which
    shows where the tiers part: those come along as sisterExamples."""
    floor = re.search(r"\$(\d+)", str(promo.get("plan") or ""))
    amounts = {a["credit"] for a in anchors}
    maker = {"Apple": "iPhone", "Samsung": "Samsung", "Google": "Pixel"}.get(promo.get("brand"), "?")

    def sisters(own):
        named = {e["device"] for e in own["tradeExamples"]}
        return [{"code": o["code"], "examples": new} for o in official
                if o is not own and o["startDate"] == own["startDate"] and not o["endDate"]
                and {e["credit"] for e in o["tradeExamples"]} == amounts
                and maker in o["title"] and "Trade" in o["title"]
                and (new := [e for e in o["tradeExamples"] if e["device"] not in named])]

    return [{**{k: o[k] for k in ("id", "code", "startDate", "endDate")},
             **({"sisterExamples": found} if (found := sisters(o)) else {})}
            for o in official
            if floor and amounts and o["planFloor"] == int(floor.group(1))
            and {e["credit"] for e in o["tradeExamples"]} == amounts
            and maker in o["title"]]


def _att_terms_source(promo: dict, promos: list[dict]) -> tuple[list[dict], dict]:
    """(trade-in steps, the promo whose terms state them): own terms first, then
    a sibling card's terms naming this model (S26+ and iPhone 17 are captured
    from product pages, which carry no legal text)."""
    model = promo.get("model") or ""
    for other in [promo] + [p for p in promos if p is not promo
                            and p.get("brand") == promo.get("brand")]:
        text = other.get("detailText") or ""
        steps = parse_att_trade_steps(text, model)
        if steps and (other is promo or re.search(
                re.escape(re.sub(r"^Galaxy ", "", model)) + r"(?![+\w]| (?:Pro|Ultra|FE|Plus|Max))",
                text.split("Purchase Requirements")[0])):
            return steps, other
    return [], promo


def normalize_trade_tiers(records: list[dict]) -> None:
    """Make trade-in rows agree with the offer they belong to.

    Carrier device maps are campaign-wide, so a $270 phone listed a $1,020
    trade-in credit. Cap at the offer's credit, and give the best row the
    stated plan-tier credits it was missing."""
    for rec in records:
        trade = rec.get("tradeIn") or {}
        if not trade.get("required"):
            if trade:
                rec["tradeIn"] = {**trade, "anyCondition": None, "generationTiers": []}
            continue
        plan = [t.get("credit") for t in rec.get("planTiers") or []]
        cap = rec.get("headlineCredit")
        rows = []
        for idx, row in enumerate(trade.get("generationTiers") or []):
            amounts = list(row.get("amountsByPlanTier") or [])
            for i, amount in enumerate(amounts):
                stated = plan[i] if i < len(plan) else None
                if amount is None and stated is not None and idx == 0:
                    amount = stated
                limits = [v for v in (cap, stated) if v is not None]
                amounts[i] = min([amount] + limits) if amount is not None else None
            rows.append({**row, "amountsByPlanTier": amounts})
        rec["tradeIn"] = {**trade, "generationTiers": rows}


def legacy_records(snapshot: dict, carrier: str) -> list[dict]:
    """Convert an existing public snapshot (T-Mobile/AT&T) to schema records."""
    meta = snapshot.get("meta") or {}
    observed = meta.get("snapshotDate") or utc_today()
    records = []
    promos = snapshot.get("promotions") or []
    if carrier == "AT&T":
        promos = _att_repair_and_expand(
            [p for p in promos if not is_page_text(p.get("rawText"))])
    for promo in promos:
        if re.search(r"New Line Offer\s*:.*Trade Offer\s*:",
                     promo.get("detailText") or "", re.I | re.S):
            # One dialog, two offers: rawText holds this offer's half only.
            promo = {**promo, "detailText": promo.get("rawText"), "headline": None}
        elif re.search(r"new line or trade", str(promo.get("headline") or ""), re.I):
            promo = {**promo, "headline": None}  # shared headline of the same pair
        # Anchors parse unconditionally: gating on category dropped
        # trade records whose mechanic was misclassified EIP (the
        # "Save: $X:" / any-condition wording variants).
        anchors = _trade_anchors(promo)
        category = {"Trade-in": "T/I", "EIP": "EIP"}.get(promo.get("mechanic"), "ETC")
        if anchors or promo.get("tradeIn"):
            category = "T/I"
        actions, unknown = _legacy_line_actions(promo, carrier)
        steps, terms = (_att_terms_source(promo, promos)
                        if carrier == "AT&T" and category == "T/I" else ([], promo))
        if terms is not promo:
            actions, unknown = _legacy_line_actions(terms, carrier)
        model_text = str(promo.get("model") or "")
        full_text = " ".join(str(promo.get(k) or "") for k in
                             ("headline", "rawText", "detailText")).lower()
        # Tablets ride a mobile-internet line, not the voice plan
        # ladder -- same not_applicable state as wearables (Galaxy
        # Tab A11+ terms: "mobile internet line of service ($60
        # w/AutoPay before account discount, $20 after ...)").
        is_wearable_accessory = bool(
            re.search(r"watch|ring|buds|glasses|\btab\b|tablet",
                      model_text, re.I)
            or "wearable service" in full_text
            or "mobile internet line" in full_text)
        if is_wearable_accessory and actions == ["UNKNOWN"]:
            # Accessory: line action not applicable, not unknown.
            unknown = [u for u in unknown if u != "lineActions"]
            unknown.append("lineActions(not_applicable-accessory)")
        if carrier == "T-Mobile":
            tiers = _tmobile_tiers(promo, unknown)
        else:
            ladder = promo.get("tierLadder") or {}
            tiers = []
            for tier, key in ((1, "high"), (2, "mid"), (3, "low")):
                label, names = CARRIER_TIER_PLANS[carrier][tier]
                monthly = ladder.get(key)
                # Per-tier credit: an exact credit stated in the
                # detail terms (tierCredits) wins; otherwise the
                # headline credit belongs to the advertised monthly
                # only and a different tier monthly means a different
                # (lower) credit, derived from retail.
                stated = (promo.get("tierCredits") or {}).get(key)
                if stated is not None:
                    credit = stated
                elif monthly is None:
                    credit = None
                elif monthly == promo.get("monthly"):
                    credit = promo.get("credit")
                elif promo.get("retail") is not None:
                    credit = round(promo["retail"]
                                   - monthly * (promo.get("term") or 36), 2)
                else:
                    credit = None
                tiers.append({"tier": tier, "label": label, "planNames": names,
                              "credit": credit, "monthly": monthly})
                if monthly is None and credit is None:
                    unknown.append(f"planTiers.{label.lower()}")
        if promo.get("retail") is None and carrier == "AT&T":
            # Sibling expanded from terms with no retail reference:
            # stated credits are known, retail/monthly are 미확인.
            unknown.append("retail")
        if is_wearable_accessory and carrier == "T-Mobile":
            # Outside the voice ladder: not_applicable, and excluded
            # from the Mid/Low coverage denominator.
            for tier in tiers:
                tier["credit"] = tier["monthly"] = None
            unknown = [u for u in unknown
                       if not u.startswith("planTiers.")]
            unknown.append("planTiers(not_applicable-wearable-accessory)")
        end_date = promo.get("statedEndDate")
        match = None if end_date else _DATE_RE.search(str(promo.get("rawText") or "")
                                + " " + str(promo.get("detailText") or ""))
        if match:
            end_date = f"{match.group(3)}-{int(match.group(1)):02d}-{int(match.group(2)):02d}"
        unknown += ALWAYS_UNKNOWN
        if carrier == "T-Mobile":
            # Public per-line charge: device connection charge up to
            # $35/line (plan/PDP pages) -- fills lineCharge; AutoPay
            # $10/line/mo and regulatory fees ride in legacy.fees.
            unknown.remove("lineCharge")
        generation_tiers = []
        if anchors:
            # Anchor tiers: full-anchor vs reduced-anchor devices, amounts
            # as stated in terms (High tier; lower tiers share the offer
            # amount only where the plan threshold qualifies them).
            by_amount: dict[float, list[str]] = {}
            for anchor in anchors:
                by_amount.setdefault(anchor["credit"], []).append(anchor["device"])
            for idx, amount in enumerate(sorted(by_amount, reverse=True)):
                generation_tiers.append({
                    "label": f"Tier{idx + 1}",
                    "generationRule": ("full-anchor device" if idx == 0
                                       else "reduced-anchor device"),
                    "eligibleDevices": sorted(by_amount[amount]),
                    "amountsByPlanTier": [amount, None, None],
                    "amountUnit": "credit_total"})
            # One plan threshold gates the whole offer, so a reduced amount is
            # the same on every plan that qualifies.
            for row in generation_tiers:
                row["amountsByPlanTier"] = [
                    row["amountsByPlanTier"][0] if t["credit"] is not None else None
                    for t in tiers]
        elif steps:
            generation_tiers = trade_step_rows(
                steps, promo.get("retail"),
                parse_att_device_lists(terms.get("detailText")))
            for row in generation_tiers:
                # Terms name Extra only while the card gives Premium the same
                # credit (Galaxy S26): the reduced credit is shared too.
                high, mid, _low = row["amountsByPlanTier"]
                if high is None and tiers[0]["credit"] and tiers[1]["credit"] \
                        and round(tiers[0]["credit"]) == round(tiers[1]["credit"]):
                    row["amountsByPlanTier"][0] = mid
        elif category == "T/I":
            unknown.append("tradeIn.generationTiers")
        notes = [x for x in [
            promo.get("plan"),
            f"trade-in device amounts (public terms): {promo['tiv']}"
            if promo.get("tiv") else None,
            promo.get("note"),
        ] if x]
        records.append({
            "id": promo.get("id") or f"{carrier.lower()}-{promo.get('offerId')}",
            "carrier": carrier,
            "brand": promo.get("brand") or "미확인",
            "queryModels": [promo["model"]] if promo.get("model") else [],
            "headlineModel": promo.get("model") or "미확인",
            "benefitModel": promo.get("model"),
            "benefitType": "bill_credits",
            "category": category,
            "title": None,
            "lineActions": actions,
            "lineActionRaw": promo.get("lineAction"),
            "planTiers": tiers,
            "headlineCredit": (None if promo.get("creditUnresolved")
                               else promo.get("credit")),
            "headlineMonthly": promo.get("monthly"),
            "retail": promo.get("retail"),
            "termMonths": promo.get("term"),
            "tradeIn": {"required": bool(promo.get("tradeIn")),
                        "anyCondition": (any(s["anyCondition"] for s in steps)
                                         if steps else promo.get("anyCondition")),
                        "generationTiers": generation_tiers},
            "startDate": None, "endDate": end_date, "endDateUndetermined": False,
            "followUp": None, "crm": None,
            "lineCharge": 35.0 if carrier == "T-Mobile" else None,
            "eligibilityNotes": notes + ([
                "headline credit unresolved: card states an additional "
                "monthly bill credit that may already be inside the "
                "advertised monthly (double-count guard); monthly kept, "
                "credit not published until detail terms resolve it"]
                if promo.get("creditUnresolved") else []),
            "source": {"type": "public_grid", "url": promo.get("source"),
                       "label": promo.get("sourceLabel")},
            "observedDate": promo.get("observed") or observed,
            **({"missingSince": promo["missingSince"]}
               if promo.get("missingSince") else {}),
            "confidence": promo.get("confidence")
            if promo.get("confidence") in ("High", "Medium", "Low", "Unknown")
            else "Unknown",
            "rawText": promo.get("rawText"),
            "evidence": None,
            "unknownFields": sorted(set(unknown) | (
                {"headlineCredit(double-count-unresolved)"}
                if promo.get("creditUnresolved") else set())),
            "legacy": {**{k: promo.get(k) for k in
                          ("offerId", "mechanic", "plan", "lineAction", "headline",
                           "tiv", "eligibleGenerations", "portIn", "status",
                           "tierCredits", "retailSource", "siblingOf",
                           "detailScreenshot", "detailInitialScreenshot")},
                       "tradeInAnchors": anchors,
                       "officialOffers": official_tmobile_offers(
                           promo, anchors, snapshot.get("officialOffers") or []),
                       "tierStatus": {
                           TIER_LABELS[t["tier"]]: (
                               "not_applicable" if is_wearable_accessory
                               and carrier == "T-Mobile" else
                               "filled" if t["credit"] is not None else
                               "ineligible" if any(
                                   u.startswith(
                                       f"planTiers.{t['label'].lower()}(")
                                   for u in unknown) else "unknown")
                           for t in tiers},
                       "lineChargeUpTo": True if carrier == "T-Mobile" else None,
                       "fees": ({"deviceConnectionCharge": 35.0,
                                 "deviceConnectionChargeUpTo": True,
                                 "autopayDiscountPerLine": 10.0,
                                 "regulatoryTelcoFeePerLine": 3.99,
                                 "source": "T-Mobile plan/PDP pages (public)"}
                                if carrier == "T-Mobile" else
                                {"activationUpgradeFee": 35.0,
                                 "adminRegulatoryMonthly": 4.99,
                                 "source": "AT&T legal fee schedule (public)"}
                                if carrier == "AT&T" else None),
                       "picksRequired": (int(m.group(1)) if (m := _PICKS_RE.search(
                           " ".join(str(promo.get(k) or "") for k in
                                    ("rawText", "detailText")))) else None)},
        })
    records.extend(snapshot.get("etcRecords") or [])
    return records


# ------------------------------------------------------------- validation

def validate_envelope(envelope: dict) -> list[str]:
    """Structural validation against schema/promotion-schema.json rules.

    Stdlib-only (the workflow installs no jsonschema); checks the required
    fields and enums the schema declares. Full JSON-Schema validation is
    run locally / in tests when jsonschema is available.
    """
    errors = []
    meta = envelope.get("meta") or {}
    for field in ("carrier", "snapshotDate", "sourceLabel"):
        if not meta.get(field):
            errors.append(f"meta.{field} missing")
    seen = set()
    for rec in envelope.get("promotions") or []:
        rid = rec.get("id")
        if rid in seen:
            errors.append(f"duplicate id {rid}")
        seen.add(rid)
        for field in ("id", "carrier", "brand", "headlineModel", "category",
                      "lineActions", "source", "observedDate", "confidence"):
            if rec.get(field) in (None, "", []):
                errors.append(f"{rid}: {field} missing")
        if rec.get("category") not in CATEGORIES:
            errors.append(f"{rid}: bad category {rec.get('category')}")
        for action in rec.get("lineActions") or []:
            if action not in LINE_ACTIONS:
                errors.append(f"{rid}: bad lineAction {action}")
        if (rec.get("source") or {}).get("type") not in (
                "public_pdp", "public_grid", "public_terms",
                "third_party_aggregator", "internal_calendar",
                "manual", "unknown"):
            errors.append(f"{rid}: bad source.type "
                          f"{(rec.get('source') or {}).get('type')}")
        for tier in rec.get("planTiers") or []:
            if tier.get("tier") not in (1, 2, 3, 4, 5):
                errors.append(f"{rid}: bad tier {tier.get('tier')}")
        # Invariant: every legacy.planId accounted for exactly once in
        # matchedPlans (catalog/off-ladder/unmapped) -- never dropped.
        plan_ids = [str(x) for x in
                    (rec.get("legacy") or {}).get("planIds") or []]
        matched_ids = [str(x) for m in rec.get("matchedPlans") or []
                       for x in m.get("planIds") or []]
        if sorted(plan_ids) != sorted(matched_ids):
            errors.append(f"{rid}: planIds {plan_ids} != matchedPlans "
                          f"planIds {matched_ids}")
    return errors


def envelope(carrier: str, date: str, source_label: str,
             records: list[dict], **meta_extra) -> dict:
    meta = {"carrier": carrier, "snapshotDate": date,
            "sourceLabel": source_label, "market": "US",
            "verification": "public sources only; no login / no personal info; "
                            "unknown fields are null + unknownFields (미확인)"}
    meta.update(meta_extra)
    attach_matched_plans(records)
    return {"meta": meta, "promotions": records}


def summarize(records: list[dict]) -> dict:
    return {"records": len(records),
            "byCategory": dict(Counter(r["category"] for r in records)),
            "byBrand": dict(Counter(r["brand"] for r in records))}


# ------------------------------------------------------- observed period
# Sites do not state promotion periods, so the period is derived from our
# own daily runs: first seen = observed start, absent from a successful
# collection = observed end (last seen date), present = ongoing. This is
# kept strictly separate from site-stated startDate/endDate;
# endDateUndetermined is only for a stated-as-undecided end date.

def entity_key(record: dict) -> str:
    legacy = record.get("legacy") or {}
    promo_id = legacy.get("promotionId") or legacy.get("offerId") or record["id"]
    return f"{record['carrier']}:{promo_id}"


def empty_history() -> dict:
    return {"meta": {"description": "Observed promotion periods from daily "
                     "collection runs. firstSeenDate is the first day we "
                     "observed the promotion (seeded entries may have "
                     "started earlier); ended_observed means absent from two "
                     "successful collection days.",
                     "seeding": "Aggregate history files carry no per-promotion "
                     "keys, so tracking starts at the first deep run; entries "
                     "present then are seeded=true."},
            "entities": {}}


def _offer_signature(records: list[dict]) -> dict:
    """Stable identity of an offer, independent of its promotion id.

    Carriers occasionally reissue the same offer under a new promo id
    (observed 2026-12-29: seven Verizon offers swapped ids with model,
    category, credit and line actions unchanged), which used to reset
    the observed period. The signature deliberately excludes plan-tier
    amounts (enrichment fills Mid/Low inconsistently between runs) and
    retail price, and aggregates models/credits across the by-model
    records sharing one promotion id so bundle attachment order cannot
    change it.
    """
    return {
        "brand": records[0].get("brand"),
        "category": records[0].get("category"),
        "benefitType": records[0].get("benefitType"),
        "benefitModel": records[0].get("benefitModel"),
        "models": sorted({m for r in records
                          for m in (r.get("queryModels") or [])}),
        "lineActions": sorted({a for r in records
                               for a in (r.get("lineActions") or [])}),
        "headlineCredits": sorted({r.get("headlineCredit") for r in records},
                                  key=lambda v: (v is None, v)),
        "termMonths": sorted({r.get("termMonths") for r in records},
                             key=lambda v: (v is None, v)),
    }


def _days_between(earlier: str, later: str) -> int | None:
    try:
        return (date.fromisoformat(later) - date.fromisoformat(earlier)).days
    except (TypeError, ValueError):
        return None


# An id swap is only inferred when the old id was seen in a very recent
# run and the match is unique on both sides; a genuinely new offer that
# merely resembles one ended weeks ago must stay new.
_ID_SWAP_MAX_GAP_DAYS = 4


def _inherit_id_swaps(entities: dict, carrier: str, seen: dict,
                      signatures: dict, run_date: str) -> None:
    """Move history entries onto new promo ids for identical offers."""
    # Apple Store ids are fixed per model and line; a new one is a new source,
    # not a carrier promotion that changed its id.
    new_keys = [k for k in seen if k not in entities and ":apple-store-" not in k]
    if not new_keys:
        return
    by_signature: dict[str, list[str]] = defaultdict(list)
    for key in new_keys:
        by_signature[json.dumps(signatures[key], sort_keys=True)].append(key)
    candidates: dict[str, list[str]] = defaultdict(list)
    for key, entry in entities.items():
        if entry.get("carrier") != carrier or key in seen:
            continue
        if entry.get("status") not in ("ongoing", "missing", "ended_observed"):
            continue
        gap = _days_between(entry.get("lastSeenDate", ""), run_date)
        if gap is None or not 0 < gap <= _ID_SWAP_MAX_GAP_DAYS:
            continue
        sig = entry.get("signature")
        if sig:
            candidates[json.dumps(sig, sort_keys=True)].append(key)
    for sig_json, keys in by_signature.items():
        old_keys = candidates.get(sig_json) or []
        if len(keys) != 1 or len(old_keys) != 1:
            continue  # ambiguous: never guess, period starts fresh
        old_key, new_key = old_keys[0], keys[0]
        entry = entities.pop(old_key)
        entry.setdefault("previousIds", []).append(
            old_key.split(":", 1)[-1])
        entry["promotionId"] = (seen[new_key].get("legacy") or {}).get(
            "promotionId")
        entry["status"] = "ongoing"
        entities[new_key] = entry


def _repair_reset_periods(entities: dict, carrier: str) -> None:
    """Restore periods already reset by an id swap before this fix.

    An ongoing entry whose firstSeenDate falls within a few days after
    an ended entry's lastSeenDate, matching uniquely on the stored
    signature (or, for pre-fix entries without one, on the recorded
    category/headline/benefit models), is the same offer under a new
    id: merge the ended entry's period back in and drop it, so weekly
    diffs do not count the swap as one ended + one new offer. The
    adjacency window means signature-less legacy entries can only ever
    match a swap that already happened, never a future offer.
    """
    ended = {k: e for k, e in entities.items()
             if e.get("carrier") == carrier
             and e.get("status") == "ended_observed"}
    if not ended:
        return

    def match_key(entry: dict, use_signature: bool):
        if use_signature:
            sig = entry.get("signature")
            return json.dumps(sig, sort_keys=True) if sig else None
        return json.dumps([entry.get("category"),
                           entry.get("headlineModel"),
                           entry.get("benefitModel")])

    for use_signature in (True, False):
        ended_by: dict[str, list[str]] = defaultdict(list)
        for key, entry in ended.items():
            mk = match_key(entry, use_signature)
            if mk:
                ended_by[mk].append(key)
        ongoing_by: dict[str, list[str]] = defaultdict(list)
        for key, entry in entities.items():
            if (entry.get("carrier") != carrier
                    or entry.get("status") != "ongoing"
                    or entry.get("seeded") or ":apple-store-" in key):
                continue
            mk = match_key(entry, use_signature)
            if mk:
                ongoing_by[mk].append(key)
        for mk, new_keys in ongoing_by.items():
            old_keys = ended_by.get(mk) or []
            if len(new_keys) != 1 or len(old_keys) != 1:
                continue
            new_key, old_key = new_keys[0], old_keys[0]
            if old_key not in entities or new_key not in entities:
                continue
            new_entry, old_entry = entities[new_key], entities[old_key]
            if not use_signature and new_entry.get("signature") \
                    and old_entry.get("signature"):
                # Both signatures known and unequal (first pass): a
                # changed offer, not an id swap. The legacy fallback
                # only bridges pre-fix entries that lack a signature.
                continue
            gap = _days_between(old_entry.get("lastSeenDate", ""),
                                new_entry.get("firstSeenDate", ""))
            # Two runs a day can read the old and the new id on the same day.
            if gap is None or not (0 if use_signature else 1) <= gap <= _ID_SWAP_MAX_GAP_DAYS:
                continue
            periods = list(old_entry.get("periods") or [])
            for period in new_entry.get("periods") or []:
                if periods and _days_between(
                        periods[-1]["lastSeenDate"],
                        period["firstSeenDate"]) is not None and \
                        0 <= _days_between(periods[-1]["lastSeenDate"],
                                          period["firstSeenDate"]) \
                        <= _ID_SWAP_MAX_GAP_DAYS:
                    periods[-1]["lastSeenDate"] = period["lastSeenDate"]
                else:
                    periods.append(period)
            new_entry["periods"] = periods
            new_entry["firstSeenDate"] = old_entry["firstSeenDate"]
            new_entry["seeded"] = bool(old_entry.get("seeded"))
            new_entry.setdefault("previousIds", []).append(
                old_key.split(":", 1)[-1])
            del entities[old_key]
            del ended[old_key]


def update_observed_history(history: dict, carrier: str, records: list[dict],
                            run_date: str, collection_ok: bool = True,
                            stale_source: bool = False) -> dict:
    """Fold one carrier run into the persistent observed-period history.

    A failed/preserved collection (collection_ok=False) and a stale source
    (e.g. AT&T's preserved snapshot) never end anything: absence is only
    evidence when that carrier was actually collected that day.
    """
    entities = history.setdefault("entities", {})
    seen: dict[str, dict] = {}
    grouped: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        key = entity_key(rec)
        seen.setdefault(key, rec)
        grouped[key].append(rec)
    signatures = {key: _offer_signature(recs)
                  for key, recs in grouped.items()}
    if collection_ok and not stale_source:
        _inherit_id_swaps(entities, carrier, seen, signatures, run_date)
    first_run_for_carrier = not any(
        e.get("carrier") == carrier for e in entities.values())
    # The snapshot of a day that was collected normally: working it over again
    # can bring out an offer, and that offer ran that day like the others.
    counted = not stale_source or any(
        e.get("carrier") == carrier and e.get("status") == "ongoing"
        and e.get("lastSeenDate") == run_date for e in entities.values())
    for key, rec in seen.items():
        entry = entities.get(key)
        if rec.get("missingSince"):
            # Not on the page today: neither extended nor ended yet.
            if entry and entry.get("status") == "ongoing":
                entry["missingSince"] = rec["missingSince"]
            continue
        if entry is None:
            entities[key] = {
                "carrier": carrier,
                "promotionId": (rec.get("legacy") or {}).get("promotionId"),
                "category": rec.get("category"),
                "benefitModel": rec.get("benefitModel"),
                "headlineModel": rec.get("headlineModel"),
                "signature": signatures[key],
                "firstSeenDate": run_date, "lastSeenDate": run_date,
                "status": "ongoing" if counted else "stale_source",
                "seeded": first_run_for_carrier,
                "periods": [{"firstSeenDate": run_date, "lastSeenDate": run_date}],
            }
            continue
        if stale_source:
            continue  # preserved snapshot is not a fresh observation
        was = (entry.get("signature") or {}).get("headlineCredits")
        now = signatures[key]["headlineCredits"]
        # Offers across many phones carry one credit per phone: no single change.
        if was and was != now and len(was) == len(now) == 1 and None not in was + now:
            entry.setdefault("changes", []).append(
                {"date": run_date, "from": was, "to": now})
        entry["signature"] = signatures[key]
        entry["category"] = rec.get("category")
        entry["benefitModel"] = rec.get("benefitModel")
        entry["headlineModel"] = rec.get("headlineModel")
        entry.pop("missingSince", None)
        if entry.get("status") in ENDED:
            # Reappearance starts a new observed period; history is kept.
            for stale in ("replacedBy", "sameKindLive"):
                entry.pop(stale, None)
            entry.setdefault("periods", []).append(
                {"firstSeenDate": run_date, "lastSeenDate": run_date})
            entry["firstSeenDate"] = run_date
        entry["lastSeenDate"] = run_date
        entry["status"] = "ongoing"
        if entry.get("periods"):
            entry["periods"][-1]["lastSeenDate"] = run_date
    if collection_ok and not stale_source:
        for key, entry in entities.items():
            if (entry.get("carrier") == carrier and key not in seen
                    and entry.get("status") not in ENDED
                    and entry.get("lastSeenDate", "") < run_date):
                # One empty day is often our reading, not the carrier's page.
                since = entry.setdefault("missingSince", run_date)
                entry["status"] = "ended_observed" if since < run_date else "missing"
        _repair_reset_periods(entities, carrier)
    _settle_ended(entities, carrier)
    return history


# ended_observed: gone on two collection days. replaced: the same phone's offer
# of the same kind came back within days on other terms. unconfirmed: read on a
# single day only, so neither its run nor its end is known.
ENDED = ("ended_observed", "replaced", "unconfirmed")


def _settle_ended(entities: dict, carrier: str) -> None:
    def phone(entry):
        return (re.sub(r"^(Apple|Google|Samsung) ", "", str(entry.get("headlineModel"))).lower(),
                entry.get("category"))

    def lines(entry):
        return set((entry.get("signature") or {}).get("lineActions") or [])

    own = [(k, e) for k, e in entities.items() if e.get("carrier") == carrier]
    for key, entry in own:
        if entry.get("status") not in ENDED:
            continue
        rivals = [(k, e) for k, e in own if k != key and phone(e) == phone(entry)
                  and e.get("status") != "unconfirmed"
                  and (not lines(e) or not lines(entry) or lines(e) & lines(entry))]
        entry["sameKindLive"] = any(e.get("status") == "ongoing" for _, e in rivals)
        if all(p["firstSeenDate"] == p["lastSeenDate"] for p in entry.get("periods") or []):
            entry["status"] = "unconfirmed"
            continue
        if entry["status"] == "replaced":
            continue
        # Offers read from Apple's own page began when we began reading it.
        after = [(k, e) for k, e in rivals if ":apple-store-" not in k and 0 <= _days_between(
            entry["lastSeenDate"], e["firstSeenDate"]) <= _ID_SWAP_MAX_GAP_DAYS]
        entry["status"] = "ended_observed"
        if len(after) == 1:
            new_key, new = after[0]
            entry["status"] = "replaced"
            entry["replacedBy"] = {
                "key": new_key, "date": new["firstSeenDate"],
                "credits": (new.get("signature") or {}).get("headlineCredits")}


def attach_observed_period(records: list[dict], history: dict) -> list[dict]:
    entities = history.get("entities") or {}
    for rec in records:
        entry = entities.get(entity_key(rec))
        if entry:
            rec["observedPeriod"] = {
                "firstSeenDate": entry["firstSeenDate"],
                "lastSeenDate": entry["lastSeenDate"],
                "status": entry["status"],
                "periods": entry.get("periods") or [],
                "seeded": bool(entry.get("seeded")),
                "source": "observed_daily_runs",
            }
    return records


# ----------------------------------------------------------------- report

SECTION_TITLES = {"T/I": "□ T/I (Trade-in)", "EIP": "□ EIP (월 할부)",
                  "CRM": "□ CRM", "ETC": "□ ETC"}
LINE_ACTION_LABELS = {
    "NEW_PORT": "NEW Port", "NEW_NON_PORT": "NEW Non-Port", "NEW": "NEW",
    "UPG": "UPG", "UPG_NON_HPU": "UPG Non-HPU", "AAL_PORT": "AAL Port",
    "AAL_NON_PORT": "AAL Non-Port", "AAL": "AAL", "BYOD_PLUS": "BYOD+",
    "PORT_IN": "Port-in", "UNKNOWN": "라인액션 미확인",
}


def _fmt_amount(value) -> str:
    if value is None:
        return "미확인"
    return f"${int(value):,}" if float(value) == int(value) else f"${value:,.2f}"


def _tier_amounts(tiers: list[dict], field: str) -> str | None:
    vals = [t.get(field) for t in sorted(tiers, key=lambda t: t["tier"])]
    if not vals or all(v is None for v in vals):
        return None
    return "/".join(_fmt_amount(v).lstrip("$") if v is not None else "미확인"
                    for v in vals)


def _short_date(iso: str) -> str:
    _, month, day = iso.split("-")
    return f"{int(month)}/{int(day)}"


def _offer_line(p: dict) -> str:
    actions = "·".join(LINE_ACTION_LABELS.get(a, a) for a in p.get("lineActions", []))
    head = ": ".join(x for x in [p.get("title"), actions] if x) or actions
    benefit = p.get("benefitModel")
    if benefit and benefit != p.get("headlineModel"):
        head = f"{head}: {benefit}" if head else benefit
    parts = [head]
    credit3 = _tier_amounts(p.get("planTiers") or [], "credit")
    monthly3 = _tier_amounts(p.get("planTiers") or [], "monthly")
    if credit3:
        parts.append(f"${credit3}")
    elif p.get("headlineCredit") is not None or p.get("headlineMonthly") is not None:
        seg = []
        if p.get("headlineMonthly") is not None:
            seg.append(f"${p['headlineMonthly']:,.2f}/mo")
        if p.get("headlineCredit") is not None:
            seg.append(f"({_fmt_amount(p['headlineCredit'])} Off)")
        parts.append(" ".join(seg) + " (요금제 티어 미확인)")
    elif monthly3:
        parts.append(f"${monthly3}/mo")
    if p.get("termMonths"):
        parts.append(f"{p['termMonths']}개월")
    if p.get("lineCharge") is not None:
        parts.append(f"(Line Charge {_fmt_amount(p['lineCharge'])})")
    if p.get("startDate") or p.get("endDate"):
        # Site-stated period (rare); distinct from observed period below.
        parts.append(f"{p.get('startDate') or '미확인'}~{p.get('endDate') or '미정'}")
    elif p.get("observedPeriod"):
        obs = p["observedPeriod"]
        first = _short_date(obs["firstSeenDate"])
        if obs["status"] == "ongoing":
            parts.append(f"{first}~진행중")
        elif obs["status"] == "ended_observed":
            parts.append(f"{first}~{_short_date(obs['lastSeenDate'])} 종료")
        else:
            parts.append(f"{first}~{_short_date(obs['lastSeenDate'])} (이전 수집본)")
        if len(obs.get("periods") or []) > 1:
            parts[-1] += " · 재등장"
    else:
        parts.append("기간 미확인")
    return "- " + ", ".join(x for x in parts if x)


def render_report(records: list[dict], carrier: str, model: str,
                  report_date: str, source_label: str) -> str:
    """NAx-style per-model report from by-model records (exact model match)."""
    sel = [r for r in records
           if r.get("carrier") == carrier and model in (r.get("queryModels") or [])]
    counts = Counter(r["category"] for r in sel)
    ongoing = sum(1 for r in sel
                  if (r.get("observedPeriod") or {}).get("status") == "ongoing")
    _, month, day = report_date.split("-")
    lines = [f"미국 {carrier} {model} 프로모션은 {int(month)}/{int(day)} 기준 "
             f"{len(sel)}건, T/I {counts['T/I']}건, EIP {counts['EIP']}건, "
             f"CRM {counts['CRM']}건, ETC {counts['ETC']}건 "
             f"(진행중 {ongoing}건)", ""]
    for category in CATEGORIES:
        lines.append(SECTION_TITLES[category])
        offers = [r for r in sel if r["category"] == category]
        lines.extend(_offer_line(r) for r in offers) if offers else \
            lines.append("- 없음 (미수집/미확인)")
        lines.append("")
    lines.append("* 공개 소스 기준, 금액 표기는 High/Mid/Low 3단계 값 그대로. "
                 "미확인 항목은 추정하지 않음 (CRM·후속 계획은 비공개라 미수집)")
    lines.append("")
    lines.append(f"출처: {source_label}")
    return "\n".join(lines) + "\n"


# ------------------------------------------------- Verizon prospect enrich

def _monthly_from_credit(retail, credit, term):
    if retail is None or credit is None or not term:
        return None
    # Verizon floors the monthly to the cent ($199.99/36 -> $5.55).
    import math
    return math.floor(max(0.0, float(retail) - float(credit))
                      / int(term) * 100) / 100


REREAD_DAYS = 7
LOOKUPS_PER_DAY = 25


def verizon_due(by_model: dict[str, list[dict]], lookups: dict, today: str) -> list[str]:
    """Phones whose per-plan amounts to look up now, most needed first.

    Verizon answered all 102 lookups a day until we repeated them several
    times a day, then refused after the first few. An offer that keeps its id
    and top credit keeps its lower-plan amounts, so only new or changed offers
    are read at once; the rest are reread in turn, a few a day. A phone read
    today is never asked again, so a later run carries on where one stopped.
    """
    models = lookups.setdefault("models", {})
    rank = {"Apple": 0, "Google": 1, "Motorola": 2, "Samsung": 3}
    changed, aged = [], []
    for name, group in by_model.items():
        seen = models.get(name) or {}
        order = ("Pre-Owned" in name, rank.get(group[0]["brand"], 4), name)
        if not _lookup_offers(group) or seen.get("date") == today \
                and seen["offers"] == _lookup_offers(group):
            continue
        if seen and seen["offers"] != _lookup_offers(group):
            changed.append((order, name))
        elif not seen or (date.fromisoformat(today)
                          - date.fromisoformat(seen["date"])).days >= REREAD_DAYS:
            aged.append((seen.get("date", ""), order, name))
    left = LOOKUPS_PER_DAY - sum(m["date"] == today for m in models.values())
    return [name for *_, name in sorted(changed)] \
        + [name for *_, name in sorted(aged)[:max(0, left)]]


def _lookup_offers(group: list[dict]) -> list[list]:
    return sorted([r["legacy"].get("promotionId") or "", r.get("headlineCredit") or 0]
                  for r in group if (r.get("legacy") or {}).get("promoType")
                  in ("BIC", "TRADEIN_PROMO"))


def enrich_verizon(records: list[dict], session=None, lookups: dict | None = None,
                   today: str | None = None) -> dict:
    """Fill Mid/Low tiers, generation tiers, UPG Mid via prospect APIs.

    Failure-isolated per model: any endpoint failure leaves that model's
    Grid-only record as-is. Returns enrichment stats for the status file.
    """
    from . import verizon_prospect as vp

    stats = {"modelsEnriched": 0, "ladders": 0, "laddersFailed": 0,
             "generationTierRecords": 0, "upgMidFilled": 0,
             "upgRotationFilled": {"mid": 0, "low": 0}, "failures": 0}
    if session is None:
        session = vp.ProspectSession()
    if not session.seeded:
        stats["failures"] += 1
        return stats
    by_model: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        by_model[rec["headlineModel"]].append(rec)
    device_map_cache: dict[str, dict | None] = {}

    def work(group):
        local = {"ladders": 0, "laddersFailed": 0,
                 "generationTierRecords": 0, "upgMidFilled": 0,
                 "upgRotationFilled": {"mid": 0, "low": 0}}
        try:
            _enrich_model(group, session, vp, local, device_map_cache)
            stats["modelsEnriched"] += 1
            for key in local:
                if isinstance(local[key], dict):
                    for sub in local[key]:
                        stats[key][sub] += local[key][sub]
                else:
                    stats[key] += local[key]
        except Exception:
            stats["failures"] += 1

    lookups = {} if lookups is None else lookups
    today = today or records[0]["observedDate"]
    due = verizon_due(by_model, lookups, today)
    stats["due"] = len(due)
    found: dict = defaultdict(list)
    for name in due:
        work(by_model[name])
        read_upg_offers(by_model[name], vp, session, found)
        if session.refused:
            break
        lookups["models"][name] = {"date": today, "offers": _lookup_offers(by_model[name])}
    stats["left"] = len(verizon_due(by_model, lookups, today))
    try:
        stats["upgPlanFilled"] = fill_upg_plans(records, found)
    except Exception:
        stats["failures"] += 1
    return stats


def _upg_targets(records: list[dict]) -> list[dict]:
    return [r for r in records if r["lineActions"] == ["UPG"]
            and (r.get("legacy") or {}).get("promoType")
            in ("BIC", "TRADEIN_PROMO") and r.get("planTiers")]


def read_upg_offers(records: list[dict], vp, session, found: dict) -> None:
    for rec in {(r["headlineModel"], r["legacy"]["promoType"]): r
                for r in _upg_targets(records)}.values():
        found[rec["headlineModel"], rec["legacy"]["promoType"]] = vp.upg_entities(
            session, brand=rec["brand"], model_name=rec["headlineModel"],
            legacy=rec["legacy"])


def fill_upg_plans(records: list[dict], found: dict) -> int:
    """Lower-plan credits of upgrade offers, no-trade first, then trade-in.

    No-trade: Verizon lists one offer per plan, so the amount is direct.
    Trade-in: several campaigns are listed side by side, so an amount is used
    when Verizon tags it with this record's campaign and the campaign has one
    amount for that plan. Untagged ones are used only when they equal the
    no-trade upgrade ladder whose top credit the offer shares, which is how
    Apple's published Verizon terms read. Anything else stays blank.
    """
    targets = _upg_targets(records)
    # Some phones list a campaign's offers without the campaign id.
    campaign_of = {o["promotionId"]: str(o["marketingId"])
                   for offers in found.values() for o in offers
                   if o.get("marketingId")}

    def campaign(rec):
        return str((rec["legacy"].get("campaignIds") or [""])[0])

    def fill(rec, tier, credit):
        tier["credit"] = credit
        tier["monthly"] = _monthly_from_credit(
            rec.get("retail"), credit, rec.get("termMonths"))
        label = tier["label"].lower()
        rec["unknownFields"] = [u for u in rec["unknownFields"]
                                if not u.startswith(f"planTiers.{label}")]
        rec["legacy"].setdefault("tierStatus", {})[label] = "filled"

    filled = 0
    no_trade: dict[str, dict] = {}
    uncapped: dict[str, dict] = defaultdict(dict)  # campaign -> plan -> credit
    for rec in targets:
        if rec["legacy"]["promoType"] != "BIC":
            continue
        for tier in rec["planTiers"]:
            hits = {o["credit"] for o in found[rec["headlineModel"], "BIC"]
                    if o["tier"] == tier["tier"]}
            if tier.get("credit") is None and len(hits) == 1:
                fill(rec, tier, hits.pop())
                filled += 1
            if tier.get("credit") is not None:
                credit = float(tier["credit"])
                no_trade.setdefault(rec["headlineModel"], {})[tier["tier"]] = credit
    trades = [r for r in targets if r["legacy"]["promoType"] == "TRADEIN_PROMO"]
    for rec in trades:
        ladder = no_trade.get(rec["headlineModel"]) or {}
        if rec["headlineCredit"] != ladder.get(1):
            ladder = {}
        listed = {(o["tier"], o["credit"]) for o
                  in found[rec["headlineModel"], "TRADEIN_PROMO"]
                  if campaign_of.get(o["promotionId"], campaign(rec))
                  == campaign(rec)}
        gens = rec["tradeIn"].get("generationTiers") or []
        for tier in rec["planTiers"]:
            credit = ladder.get(tier["tier"])
            tagged = {o["credit"] for o
                      in found[rec["headlineModel"], "TRADEIN_PROMO"]
                      if o["tier"] == tier["tier"] and campaign(rec)
                      and campaign_of.get(o["promotionId"]) == campaign(rec)}
            if len(tagged) == 1:
                credit = tagged.pop()
            if tier.get("credit") is None and (tier["tier"], credit) in listed:
                fill(rec, tier, credit)
                for gen in gens[:1]:
                    gen["amountsByPlanTier"][tier["tier"] - 1] = credit
                filled += 1
            if tier.get("credit") is not None:
                best = uncapped[campaign(rec)]
                best[tier["tier"]] = max(best.get(tier["tier"], 0),
                                         float(tier["credit"]))
    for rec in trades:
        gens = rec["tradeIn"].get("generationTiers") or []
        # Older phones earn half, listed as offers of their own. Apple's older
        # group follows its own table (apple_carrier_terms), not the half.
        if (rec["brand"] == "Apple" or len(gens) != 1
                or any(t.get("credit") is None for t in rec["planTiers"])):
            continue
        offered = {(o["tier"], o["credit"]) for o
                   in found[rec["headlineModel"], "TRADEIN_PROMO"]}
        older = [uncapped[campaign(rec)].get(n, 0) / 2 for n in (1, 2, 3)]
        if not all((n, older[n - 1]) in offered for n in (1, 2, 3)):
            continue
        gens.append({"label": "Tier2",
                     "generationRule": "older generation (reduced credit)",
                     "eligibleDevices": [], "amountsByPlanTier": older,
                     "amountUnit": "credit_total"})
        rec["unknownFields"] = [u for u in rec["unknownFields"]
                                if not u.startswith("tradeIn.generationTiers")]
        rec["eligibilityNotes"] = [n for n in rec["eligibilityNotes"]
                                   if not n.startswith("UPG trade-in: public")]
    # The older phones' amount came from a sibling offer: so do its lower plans.
    for rec in trades:
        gens = rec["tradeIn"].get("generationTiers") or []
        if rec["brand"] == "Apple" or len(gens) != 2 or not gens[1]["eligibleDevices"]:
            continue
        siblings = {tuple(t.get("credit") for t in o["planTiers"]) for o in trades
                    if o is not rec and o["headlineModel"] == rec["headlineModel"]
                    and [g["eligibleDevices"] for g in
                         (o["tradeIn"].get("generationTiers") or [])[:1]]
                    == [gens[1]["eligibleDevices"]]}
        if len(siblings) == 1:
            gens[1]["amountsByPlanTier"] = [
                b if a is None else a for a, b in
                zip(gens[1]["amountsByPlanTier"], siblings.pop())]
    return filled


CARRY_DAYS = 60


def carry_verizon(records: list[dict], previous: dict) -> int:
    """Keep the last confirmed amounts of an offer whose lookup failed today.

    Only for the same offer on the same phone at the same headline credit
    (both read today, so a changed offer never keeps old amounts), marked with
    the day the amounts were read, for at most CARRY_DAYS.
    """
    def key(rec):
        return (rec["headlineModel"], (rec.get("legacy") or {}).get("promotionId"),
                rec["category"], tuple(rec["lineActions"]), rec.get("headlineCredit"))

    def ladder_read(rec):
        return any(n.startswith("plan-tier ladder via")
                   for n in rec["eligibilityNotes"])

    before = {key(r): r for r in previous.get("promotions") or []
              if (r.get("legacy") or {}).get("promotionId")}
    carried = 0
    for rec in records:
        old = before.get(key(rec))
        if not old:
            continue
        read = old.get("carriedFrom") or old["observedDate"]
        if (date.fromisoformat(rec["observedDate"])
                - date.fromisoformat(read)).days > CARRY_DAYS:
            continue
        # Without the ladder the Grid default puts the top credit on every plan.
        redo = ladder_read(old) and not ladder_read(rec)
        changed = False
        for tier, was in zip(rec["planTiers"], old["planTiers"]):
            if was.get("credit") is None or tier.get("credit") == was["credit"] \
                    or not (redo or tier.get("credit") is None):
                continue
            # The phone's price is today's; only the credit is carried.
            monthly = _monthly_from_credit(
                rec.get("retail"), was["credit"], rec.get("termMonths"))
            tier.update(credit=was["credit"],
                        monthly=was["monthly"] if monthly is None else monthly)
            label = tier["label"].lower()
            rec["unknownFields"] = [u for u in rec["unknownFields"]
                                    if not u.startswith(f"planTiers.{label}")]
            rec["legacy"].setdefault("tierStatus", {})[label] = "filled"
            changed = True
            # Amounts taken from published terms are read again after this.
            if tier["label"] in (old["legacy"].get("termsTiers") or []):
                rec["legacy"].setdefault("termsTiers", []).append(tier["label"])
        gens = (old.get("tradeIn") or {}).get("generationTiers")
        if gens and rec["tradeIn"].get("required") \
                and not rec["tradeIn"].get("generationTiers"):
            rec["tradeIn"]["generationTiers"] = deepcopy(gens)
            rec["unknownFields"] = [u for u in rec["unknownFields"]
                                    if not u.startswith("tradeIn.generationTiers")]
            changed = True
        if redo:
            rec["eligibilityNotes"] += [n for n in old["eligibilityNotes"]
                                        if n.startswith("plan-tier ladder via")]
        if changed:
            rec["carriedFrom"] = read
            carried += 1
    return carried


PAGE_NOTE = "plan-tier ladder via product page (BIC NEW/AAL)"


def read_page_ladders(records: list[dict], fetch=None, spacing: float = 3) -> dict:
    """Mid/Low credits of new-line offers from the public product pages, for
    the offers whose lookup failed today. Stops at the first refusal."""
    from . import verizon_prospect as vp
    fetch = fetch or vp.fetch_product_page
    stats = {"read": 0, "filled": 0, "refused": None}
    for rec in records:
        legacy = rec.get("legacy") or {}
        today = any(n.startswith("plan-tier ladder via prospect")
                    for n in rec["eligibilityNotes"]) and not rec.get("carriedFrom")
        if rec["category"] != "EIP" or "NEW_PORT" not in rec["lineActions"] \
                or legacy.get("promoType") != "BIC" or today \
                or not legacy.get("canonicalUrl") or len(rec["planTiers"]) != 3 \
                or "Pre-Owned" in rec["headlineModel"]:
            continue
        time.sleep(spacing)
        status, page = fetch(legacy["canonicalUrl"])
        if status in (403, 418, 429):
            stats["refused"] = status
            break
        found = vp.page_plan_credits(page) if status == 200 else {}
        stats["read"] += bool(found)
        high, mid, low = (found.get(t, (None, None)) for t in (1, 2, 3))
        upgrades = [[t["credit"] for t in r["planTiers"]][1:] for r in records
                    if r["headlineModel"] == rec["headlineModel"]
                    and r["category"] == "EIP" and r["lineActions"] == ["UPG"]]
        if mid[1] is None or low[1] is None \
                or not low[1] <= mid[1] <= (rec.get("headlineCredit") or 0) \
                or (high[0] and high[0] != legacy.get("promotionId")) \
                or ([mid[1], low[1]] in upgrades and [mid[1], low[1]]
                    != [t["credit"] for t in rec["planTiers"]][1:]):
            continue
        for tier, credit in zip(rec["planTiers"][1:], (mid[1], low[1])):
            tier.update(credit=credit, monthly=_monthly_from_credit(
                rec.get("retail"), credit, rec.get("termMonths")))
            label = tier["label"].lower()
            rec["unknownFields"] = [u for u in rec["unknownFields"]
                                    if not u.startswith(f"planTiers.{label}")]
            legacy.setdefault("tierStatus", {})[label] = "filled"
        rec.pop("carriedFrom", None)
        rec["eligibilityNotes"] = [n for n in rec["eligibilityNotes"] if not
                                   n.startswith("plan-tier ladder via")] + [PAGE_NOTE]
        stats["filled"] += 1
    return stats


def _device_map_key(rec: dict, marketing: str, flow: str) -> str:
    """The campaign's amounts are capped per phone, so the credit is part of
    the key: sharing one map per campaign gave the Fold the FE's $700 or not,
    depending on which model was read first. Older phones earn a different
    amount per brand too ($600 on a Galaxy, $550 on a razr at the same $1,100)."""
    return f"{marketing}:{flow}:{rec.get('brand')}:{rec.get('headlineCredit')}"


def _older_upg_sibling(group, rec, device_map, session, vp, cache):
    """(older_device_map, amount) from a complementary UPG T/I entity."""
    for other in group:
        if other is rec or other["category"] != "T/I" \
                or other["lineActions"] != ["UPG"]:
            continue
        legacy = other.get("legacy") or {}
        marketing = str((legacy.get("campaignIds") or [""])[0])
        key = _device_map_key(other, marketing, "EUP")
        if key not in cache:
            cache[key] = vp.tradein_device_map(
                session, marketing_id=marketing,
                promotion_id=legacy.get("promotionId") or "",
                sku_id=legacy.get("defaultSkuId") or "", flow="EUP")
        other_map = cache[key]
        if not other_map:
            continue
        # Complementary split: disjoint device sets, sibling is the
        # large older set while this entity is the small newer set.
        if len(other_map) > len(device_map) * 2 and not (
                set(other_map) & set(device_map)):
            amounts = set(other_map.values())
            if len(amounts) == 1:
                return other_map, amounts.pop()
    return None


def _enrich_model(group, session, vp, stats, device_map_cache) -> None:
    ladders: dict[str, dict] = {}
    for promo_type, category in (("BIC", "EIP"), ("TRADEIN_PROMO", "T/I")):
        seed = next((r for r in group if r["category"] == category
                     and (r.get("legacy") or {}).get("promoType") == promo_type
                     and "NEW_PORT" in r["lineActions"]), None)
        if seed is None:
            continue
        legacy = seed["legacy"]
        ladder = vp.plan_ladder(
            session, model_name=group[0]["headlineModel"],
            brand=group[0]["brand"], sor_id=legacy.get("sorId") or "",
            promo_type=promo_type, promotion_id=legacy.get("promotionId") or "",
            sed_offer_id=legacy.get("sedOfferId") or "")
        if ladder:
            ladders[promo_type] = ladder
            stats["ladders"] += 1
        else:
            stats["laddersFailed"] += 1
    canonical = (group[0].get("legacy") or {}).get("canonicalUrl") or ""
    seo_cache: list[dict] | None = None
    for rec in group:
        legacy = rec.get("legacy") or {}
        promo_type = legacy.get("promoType")
        ladder = ladders.get(promo_type)
        if ladder and "NEW_PORT" in rec["lineActions"]:
            for tier in rec["planTiers"]:
                hit = ladder.get(tier["tier"])
                if hit:
                    tier["credit"] = hit["credit"]
                    tier["monthly"] = _monthly_from_credit(
                        rec.get("retail"), hit["credit"], rec.get("termMonths"))
                    rec["unknownFields"] = [
                        u for u in rec["unknownFields"]
                        if u != f"planTiers.{tier['label'].lower()}"]
            rec["eligibilityNotes"].append(
                "plan-tier ladder via prospect getEligiblePlanPricePromotions "
                f"({promo_type} NEW/AAL)")
        if rec["category"] == "T/I":
            marketing = str((legacy.get("campaignIds") or [""])[0])
            flow = "EUP" if rec["lineActions"] == ["UPG"] else "NSE"
            cache_key = _device_map_key(rec, marketing, flow)
            if cache_key not in device_map_cache:
                device_map_cache[cache_key] = vp.tradein_device_map(
                    session, marketing_id=marketing,
                    promotion_id=legacy.get("promotionId") or "",
                    sku_id=legacy.get("defaultSkuId") or "", flow=flow)
            device_map = device_map_cache[cache_key]
            if device_map:
                older = None
                if flow == "NSE" and canonical:
                    if seo_cache is None:
                        seo_cache = vp.seo_promos(session, canonical)
                    newer = ladders.get("TRADEIN_PROMO") or {}
                    older = vp.older_tier_amounts(
                        seo_cache, device_map,
                        {n: (newer.get(n) or {}).get("credit")
                         for n in (2, 3)}) or None
                tiers = vp.generation_tiers(
                    device_map, ladders.get("TRADEIN_PROMO")
                    if flow == "NSE" else None, older)
                if tiers:
                    rec["tradeIn"]["generationTiers"] = tiers
                    rec["unknownFields"] = [
                        u for u in rec["unknownFields"]
                        if u != "tradeIn.generationTiers"]
                    stats["generationTierRecords"] += 1
                    if flow == "EUP" and len(tiers) == 1:
                        # Complementary-entity check: a sibling UPG T/I
                        # entity whose device map is the large older set
                        # (e.g. 73 newer + 373 older, disjoint) means
                        # older-gen IS eligible at that entity's amount.
                        sibling = _older_upg_sibling(group, rec, device_map,
                                                     session, vp,
                                                     device_map_cache)
                        if sibling:
                            older_map, older_amount = sibling
                            tiers.append({
                                "label": "Tier2",
                                "generationRule": "older generation "
                                "(complementary UPG entity device map)",
                                "eligibleDevices": sorted(older_map),
                                "amountsByPlanTier": [older_amount, None, None],
                                "amountUnit": "credit_total"})
                            rec["eligibilityNotes"].append(
                                "older-gen UPG amount from complementary "
                                "373-device-class UPG T/I entity")
                        else:
                            # Only newer phones are in the public map. That
                            # is not proof older ones earn nothing: leave the
                            # amount unknown instead of calling it ineligible.
                            rec["eligibilityNotes"].append(
                                "UPG trade-in: public device map lists only "
                                "newer-generation devices; older-generation "
                                "amount not published")
                            rec["unknownFields"].append(
                                "tradeIn.generationTiers.olderUpg(not-published)")
        if (promo_type == "BIC" and rec["lineActions"] == ["UPG"]
                and canonical):
            # One rotation call yields the sibling one tier below this
            # entity's minimum (Ultimate-only -> Mid; Plus+Ultimate ->
            # Low). Fill only empty tiers it actually evidences.
            siblings = vp.upg_bic_rotation(session, canonical,
                                           legacy.get("sedOfferId") or "")
            for tier in rec["planTiers"]:
                credit = siblings.get(tier["tier"])
                if credit is None or tier.get("credit") is not None:
                    continue
                tier["credit"] = credit
                tier["monthly"] = _monthly_from_credit(
                    rec.get("retail"), credit, rec.get("termMonths"))
                label = tier["label"].lower()
                rec["unknownFields"] = [
                    u for u in rec["unknownFields"]
                    if not u.startswith(f"planTiers.{label}")]
                rec.setdefault("legacy", {}).setdefault(
                    "tierStatus", {})[label] = "filled"
                stats["upgRotationFilled"][label] = \
                    stats["upgRotationFilled"].get(label, 0) + 1
                if label == "mid":
                    stats["upgMidFilled"] += 1
                rec["eligibilityNotes"].append(
                    f"UPG {tier['label']} via getSeoDetails EUP preselect "
                    "rotation sibling")


def coverage(records: list[dict]) -> dict:
    """Gap coverage counts for status/PR reporting.

    Denominator excludes not_applicable records (Verizon SIMPLE,
    T-Mobile wearable/accessory, ETC): they are outside the ladder,
    not unfilled. planTierStatus splits filled / ineligible /
    not_applicable / unknown per tier.
    """
    def filled_tier(tier_no):
        return sum(1 for r in records for t in r.get("planTiers") or []
                   if t["tier"] == tier_no and t.get("credit") is not None)
    status_counts = {label: dict(Counter(
        tier_status_of(r)[label] for r in records))
        for label in ("high", "mid", "low")}
    return {
        "records": len(records),
        "planTierDenominator": {
            label: len(records) - status_counts[label].get("not_applicable", 0)
            for label in status_counts},
        "planTierStatus": status_counts,
        "planTierCreditFilled": {label: filled_tier(n) for n, label in
                                 ((1, "high"), (2, "mid"), (3, "low"))},
        "generationTiersFilled": sum(
            1 for r in records if (r.get("tradeIn") or {}).get("generationTiers")),
        "lineActionKnown": sum(
            1 for r in records if r.get("lineActions") != ["UNKNOWN"]),
        "portSplitKnown": sum(
            1 for r in records if any(a.endswith(("_PORT", "_NON_PORT"))
                                      for a in r.get("lineActions") or [])),
        "crmFilled": sum(1 for r in records if r.get("crm")),
        "followUpFilled": sum(1 for r in records if r.get("followUp")),
        "lineChargeFilled": sum(
            1 for r in records if r.get("lineCharge") is not None),
        "unmappedPlanIds": sum(
            1 for r in records for m in r.get("matchedPlans") or []
            if m.get("status") == "unmapped"),
        "matchedPlansEmpty": sum(
            1 for r in records if not r.get("matchedPlans")),
    }
