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
import re
from collections import Counter, defaultdict
from copy import deepcopy
from datetime import datetime, timezone
from urllib.error import HTTPError
from urllib.request import Request, urlopen

VERIZON_BASE = "https://www.verizon.com"
VERIZON_GRID_URL = f"{VERIZON_BASE}/us/json/smartphones"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")

CATEGORIES = ("T/I", "EIP", "CRM", "ETC")
LINE_ACTIONS = ("NEW_PORT", "NEW_NON_PORT", "NEW", "UPG", "UPG_NON_HPU",
                "AAL_PORT", "AAL_NON_PORT", "AAL", "BYOD_PLUS", "PORT_IN",
                "UNKNOWN")

# Verizon planId -> tier; verified from the promotion-detail shell mapping.
VERIZON_PLAN_ID_TIER = {"69185": 1, "74500": 1, "63217": 2, "63215": 3}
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
    # AT&T tier plan names are not evidenced in the public snapshot.
    "AT&T": {1: ("High", []), 2: ("Mid", []), 3: ("Low", [])},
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

def _verizon_plan_tiers(promo: dict, credit, monthly):
    """Fill only tiers evidenced by planIds / planReqmt; others null."""
    req = promo.get("planReqmt") or ""
    if "Any plan" in req:
        evidenced = {1, 2, 3}
    elif "Simplicity" in req:
        # Simplicity sits outside the High/Mid/Low ladder.
        return [], ["planTiers(simplicity-outside-high-mid-low)"]
    else:
        evidenced = {VERIZON_PLAN_ID_TIER[p] for p in promo.get("planIds") or []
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
            tiers, unknown = _verizon_plan_tiers(promo, credit, monthly)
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
                "legacy": {"promotionId": promo.get("promotionId"),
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
    if re.search(r"eligible upgrade|upgrade (?:required|an existing|your existing)", text) \
            or field == "upgrade":
        actions.append("UPG")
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
    r"Save:?\s*\$([\d,]+(?:\.\d{2})?):\s*([A-Za-z0-9][A-Za-z0-9 ]*?)"
    r"(?:\s*/|\)|$)", re.I)


def _tmobile_tiers(promo: dict, unknown: list[str]) -> list[dict]:
    """T-Mix ladder from the plan-price threshold in the terms.

    $95+ = Loaded only, $75+ = More+Loaded, $55+ = all three, same
    advertised amount for every qualifying tier. A tier below the
    threshold is ineligible for that offer (자격없음), not 미확인 --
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
                            "credit": float(amount.replace(",", ""))})
    return anchors[:6]


def legacy_records(snapshot: dict, carrier: str) -> list[dict]:
    """Convert an existing public snapshot (T-Mobile/AT&T) to schema records."""
    meta = snapshot.get("meta") or {}
    observed = meta.get("snapshotDate") or utc_today()
    records = []
    for promo in snapshot.get("promotions") or []:
        category = {"Trade-in": "T/I", "EIP": "EIP"}.get(promo.get("mechanic"), "ETC")
        actions, unknown = _legacy_line_actions(promo, carrier)
        if carrier == "T-Mobile":
            tiers = _tmobile_tiers(promo, unknown)
        else:
            ladder = promo.get("tierLadder") or {}
            tiers = []
            for tier, key in ((1, "high"), (2, "mid"), (3, "low")):
                label, names = CARRIER_TIER_PLANS[carrier][tier]
                monthly = ladder.get(key)
                tiers.append({"tier": tier, "label": label, "planNames": names,
                              "credit": promo.get("credit") if monthly is not None else None,
                              "monthly": monthly})
                if monthly is None:
                    unknown.append(f"planTiers.{label.lower()}")
        if carrier == "AT&T":
            unknown.append("planTiers.planNames")
        end_date = None
        match = _DATE_RE.search(str(promo.get("rawText") or "")
                                + " " + str(promo.get("detailText") or ""))
        if match:
            end_date = f"{match.group(3)}-{int(match.group(1)):02d}-{int(match.group(2)):02d}"
        unknown += ALWAYS_UNKNOWN
        anchors = _trade_anchors(promo) if category == "T/I" else []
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
            "headlineCredit": promo.get("credit"),
            "headlineMonthly": promo.get("monthly"),
            "retail": promo.get("retail"),
            "termMonths": promo.get("term"),
            "tradeIn": {"required": bool(promo.get("tradeIn")),
                        "anyCondition": promo.get("anyCondition"),
                        "generationTiers": generation_tiers},
            "startDate": None, "endDate": end_date, "endDateUndetermined": False,
            "followUp": None, "crm": None, "lineCharge": None,
            "eligibilityNotes": notes,
            "source": {"type": "public_grid", "url": promo.get("source"),
                       "label": promo.get("sourceLabel")},
            "observedDate": promo.get("observed") or observed,
            "confidence": promo.get("confidence")
            if promo.get("confidence") in ("High", "Medium", "Low", "Unknown")
            else "Unknown",
            "rawText": promo.get("rawText"),
            "evidence": None,
            "unknownFields": sorted(set(unknown)),
            "legacy": {**{k: promo.get(k) for k in
                          ("offerId", "mechanic", "plan", "lineAction", "headline",
                           "tiv", "eligibleGenerations", "portIn", "status")},
                       "tradeInAnchors": anchors,
                       "picksRequired": (int(m.group(1)) if (m := _PICKS_RE.search(
                           " ".join(str(promo.get(k) or "") for k in
                                    ("rawText", "detailText")))) else None)},
        })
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
        for tier in rec.get("planTiers") or []:
            if tier.get("tier") not in (1, 2, 3, 4, 5):
                errors.append(f"{rid}: bad tier {tier.get('tier')}")
    return errors


def envelope(carrier: str, date: str, source_label: str,
             records: list[dict], **meta_extra) -> dict:
    meta = {"carrier": carrier, "snapshotDate": date,
            "sourceLabel": source_label, "market": "US",
            "verification": "public sources only; no login / no personal info; "
                            "unknown fields are null + unknownFields (미확인)"}
    meta.update(meta_extra)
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
                     "started earlier); ended_observed means absent from a "
                     "later successful collection.",
                     "seeding": "Aggregate history files carry no per-promotion "
                     "keys, so tracking starts at the first deep run; entries "
                     "present then are seeded=true."},
            "entities": {}}


def update_observed_history(history: dict, carrier: str, records: list[dict],
                            run_date: str, collection_ok: bool = True,
                            stale_source: bool = False) -> dict:
    """Fold one carrier run into the persistent observed-period history.

    A failed/preserved collection (collection_ok=False) and a stale source
    (e.g. AT&T's preserved snapshot) never end anything: absence is only
    evidence when that carrier was actually collected that day.
    """
    entities = history.setdefault("entities", {})
    seen = {}
    for rec in records:
        seen.setdefault(entity_key(rec), rec)
    first_run_for_carrier = not any(
        e.get("carrier") == carrier for e in entities.values())
    for key, rec in seen.items():
        entry = entities.get(key)
        if entry is None:
            entities[key] = {
                "carrier": carrier,
                "promotionId": (rec.get("legacy") or {}).get("promotionId"),
                "category": rec.get("category"),
                "benefitModel": rec.get("benefitModel"),
                "headlineModel": rec.get("headlineModel"),
                "firstSeenDate": run_date, "lastSeenDate": run_date,
                "status": "stale_source" if stale_source else "ongoing",
                "seeded": first_run_for_carrier,
                "periods": [{"firstSeenDate": run_date, "lastSeenDate": run_date}],
            }
            continue
        if stale_source:
            continue  # preserved snapshot is not a fresh observation
        if entry.get("status") == "ended_observed":
            # Reappearance starts a new observed period; history is kept.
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
                    and entry.get("status") == "ongoing"
                    and entry.get("lastSeenDate", "") < run_date):
                entry["status"] = "ended_observed"
    return history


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
            parts.append(f"{first}~진행중 (관측)")
        elif obs["status"] == "ended_observed":
            parts.append(f"{first}~{_short_date(obs['lastSeenDate'])} 종료 (관측)")
        else:
            parts.append(f"{first}~{_short_date(obs['lastSeenDate'])} (관측, 소스 stale)")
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
             f"(관측 진행중 {ongoing}건)", ""]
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


def enrich_verizon(records: list[dict], session=None) -> dict:
    """Fill Mid/Low tiers, generation tiers, UPG Mid via prospect APIs.

    Failure-isolated per model: any endpoint failure leaves that model's
    Grid-only record as-is. Returns enrichment stats for the status file.
    """
    from . import verizon_prospect as vp

    stats = {"modelsEnriched": 0, "ladders": 0, "generationTierRecords": 0,
             "upgMidFilled": 0, "failures": 0}
    if session is None:
        session = vp.ProspectSession()
    if not session.seeded:
        stats["failures"] += 1
        return stats
    by_model: dict[str, list[dict]] = defaultdict(list)
    for rec in records:
        by_model[rec["headlineModel"]].append(rec)
    # Parallel per model (own cookie-jar session per worker); sequential
    # prospect calls for ~109 models would take several minutes.
    from concurrent.futures import ThreadPoolExecutor
    import threading
    lock = threading.Lock()
    device_map_cache: dict[str, dict | None] = {}

    def work(group):
        worker_session = vp.ProspectSession()
        if not worker_session.seeded:
            with lock:
                stats["failures"] += 1
            return
        local = {"ladders": 0, "generationTierRecords": 0, "upgMidFilled": 0}
        try:
            _enrich_model(group, worker_session, vp, local, device_map_cache)
            with lock:
                stats["modelsEnriched"] += 1
                for key in local:
                    stats[key] += local[key]
        except Exception:
            with lock:
                stats["failures"] += 1

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(work, by_model.values()))
    return stats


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
            cache_key = f"{marketing}:{flow}"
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
                    older = vp.older_tier_amounts(
                        seo_cache, max(device_map.values())) or None
                tiers = vp.generation_tiers(
                    device_map, ladders.get("TRADEIN_PROMO")
                    if flow == "NSE" else None, older)
                if tiers:
                    rec["tradeIn"]["generationTiers"] = tiers
                    rec["unknownFields"] = [
                        u for u in rec["unknownFields"]
                        if u != "tradeIn.generationTiers"]
                    stats["generationTierRecords"] += 1
                    if flow == "EUP":
                        rec["eligibilityNotes"].append(
                            "UPG trade-in: only newer-generation devices are "
                            "eligible in the public device map; older-gen "
                            "UPG amount is not published (미확인)")
                        if "tradeIn.generationTiers.olderUpgAmount" not in rec["unknownFields"]:
                            rec["unknownFields"].append(
                                "tradeIn.generationTiers.olderUpgAmount")
        if (promo_type == "BIC" and rec["lineActions"] == ["UPG"]
                and canonical):
            mid = vp.upg_bic_mid(session, canonical,
                                 legacy.get("sedOfferId") or "")
            if mid is not None:
                for tier in rec["planTiers"]:
                    if tier["tier"] == 2:
                        tier["credit"] = mid
                        tier["monthly"] = _monthly_from_credit(
                            rec.get("retail"), mid, rec.get("termMonths"))
                rec["unknownFields"] = [
                    u for u in rec["unknownFields"] if u != "planTiers.mid"]
                rec["eligibilityNotes"].append(
                    "UPG Mid via getSeoDetails EUP preselect rotation; "
                    "UPG Low not on any public route (미확인)")
                stats["upgMidFilled"] += 1


def coverage(records: list[dict]) -> dict:
    """Gap coverage counts for status/PR reporting."""
    def filled_tier(tier_no):
        return sum(1 for r in records for t in r.get("planTiers") or []
                   if t["tier"] == tier_no and t.get("credit") is not None)
    return {
        "records": len(records),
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
    }
