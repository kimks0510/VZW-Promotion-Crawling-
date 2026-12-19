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
    "T-Mobile": {1: ("High", ["Experience Beyond"]),
                 2: ("Mid", ["Experience More"]),
                 3: ("Low", ["Essentials"])},
    # AT&T tier plan names are not evidenced in the public snapshot.
    "AT&T": {1: ("High", []), 2: ("Mid", []), 3: ("Low", [])},
}
FLOW_ACTION = {"NSE": "NEW", "AAL": "AAL", "EUP": "UPG"}
PROMO_CATEGORY = {"TRADEIN_PROMO": "T/I", "BIC": "EIP", "SIMPLE": "EIP",
                  "BICBMSM": "ETC"}
# Fields no public source states; always unknown in this collector.
# startDate/endDate are site-stated dates only; the promotion period is
# derived from daily-run observation (observedPeriod), not a gap item.
ALWAYS_UNKNOWN = ["lineCharge", "followUp", "crm",
                  "lineActions.port_vs_non_port"]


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


def _legacy_line_actions(promo: dict) -> tuple[list[str], list[str]]:
    """Line action from the collector's field, else strict terms phrases.

    Detail-modal boilerplate mentions "upgrade fee" / "early upgrade may
    stop credits" on nearly every offer, so a bare "upgrade" match would
    mislabel everything UPG; only requirement phrasing counts.
    """
    field = str(promo.get("lineAction") or "").lower()
    text = " ".join(str(promo.get(k) or "") for k in
                    ("headline", "rawText", "detailText")).lower()
    actions, unknown = [], []
    if "port-in" in field or re.search(r"port-in required", text):
        actions.append("NEW_PORT")
    if "upgrade" in field or re.search(
            r"upgrade (?:required|an existing|your existing)", text):
        actions.append("UPG")
    if re.search(r"add a (?:new )?line", text):
        actions.append("AAL")
    if not actions and ("new line" in field or re.search(
            r"(?:requires?|qualifying credit,) new line|new line (?:required|req|offer)"
            r"|with new line", text)):
        actions.append("NEW")
        unknown.append("lineActions.port_vs_non_port")
    if not actions:
        actions, unknown = ["UNKNOWN"], ["lineActions"]
    return actions, unknown


def legacy_records(snapshot: dict, carrier: str) -> list[dict]:
    """Convert an existing public snapshot (T-Mobile/AT&T) to schema records."""
    meta = snapshot.get("meta") or {}
    observed = meta.get("snapshotDate") or utc_today()
    records = []
    for promo in snapshot.get("promotions") or []:
        category = {"Trade-in": "T/I", "EIP": "EIP"}.get(promo.get("mechanic"), "ETC")
        actions, unknown = _legacy_line_actions(promo)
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
        unknown += [f for f in ALWAYS_UNKNOWN
                    if not (f == "lineActions.port_vs_non_port"
                            and "NEW_PORT" in actions)]
        if category == "T/I":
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
                        "generationTiers": []},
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
            "legacy": {k: promo.get(k) for k in
                       ("offerId", "mechanic", "plan", "lineAction", "headline",
                        "tiv", "eligibleGenerations", "portIn", "status")},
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
