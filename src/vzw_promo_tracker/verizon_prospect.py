"""Verizon public prospect (``nse``) endpoints: plan-tier ladders,
trade-in generation tiers, UPG Mid amounts, port/BYOD plan offers.

Discovered 2026-12-19 in Verizon's own public JS bundles; these are the
site's prospect (not-logged-in) endpoints. No login, no personal info,
no block bypass: one plain GET of a public PDP seeds a cookie jar (the
endpoints hang without session cookies), then POSTs carry the site's
own ``channelId: VZW-DOTCOM`` header. Every call is failure-isolated --
a blocked/failed endpoint leaves the Grid-only record untouched.

What this fills (evidence: workspace research 2026-12-19):
  * NEW/AAL High/Mid/Low credits per model x promoType via
    getEligiblePlanPricePromotions (S26 Ultra BIC 1200/1020/840,
    T/I 1200/1200/840). The tier ladder is separate promo entities
    with nested plan eligibility, which is why Grid allPromotions
    (prioritized variant only) missed Mid/Low.
  * Trade-in generation tiers via getTradeinDiscountDetails: exact
    per-device amounts (446 devices for S26 Ultra NEW: 73 @ $1,200,
    373 @ $600). Older-generation per-plan amounts come from the
    getSeoDetails promo entities (Welcome older = $420 etc.).
  * UPG BIC Mid via getSeoDetails flow=EUP preselect rotation
    (S26 Ultra Mid $720). Every UPG plan tier, trade-in included, comes
    from the plan endpoint asked with flow=EUP (see upg_entities).
  * Port vs Non-Port: every Grid promo carries
    ``isPortInRestricted=false`` -- there is no device-credit port
    split to collect; NEW = NEW Port = NEW Non-Port at the same
    amount. Port value is plan-level: $15/mo switch discount
    (port-in required), parsed from the public BYOD page fine print
    and emitted as a BYOD_PLUS plan offer record.
"""
from __future__ import annotations

import http.cookiejar
import json
import re
import time
import urllib.request
from urllib.error import HTTPError

BASE = "https://www.verizon.com"
PROSPECT = f"{BASE}/soe/digital/prospect"
UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/126.0 Safari/537.36")
# Deep-schema tier numbering (1=High Ultimate, 2=Mid Plus, 3=Low
# Welcome), evidenced by Grid planReqmt x planIds: Ultimate-only
# entities carry {69185,74500}, Plus+Ultimate adds 63217, Welcome+
# adds 63215 (exhaust evidence grid_classification.json).
PLAN_ID_TIER = {74500: 1, 69185: 1, 63217: 2, 63215: 3}
TIER_PLAN_ID = {1: 74500, 2: 63217, 3: 63215}


class ProspectSession:
    """Cookie-jar session seeded from one public page GET."""

    # Lookups Verizon refused in this run, shared by all workers: a refusal is
    # answered by stopping, never by asking again.
    refused: set[str] = set()
    # Seconds before each lookup. Eight parallel workers got every lookup
    # refused after the first few phones.
    spacing = 1.5

    def __init__(self, seed_url: str = f"{BASE}/smartphones/"):
        self.jar = http.cookiejar.CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.jar))
        self.seeded = False
        try:
            req = urllib.request.Request(seed_url, headers={"User-Agent": UA})
            with self.opener.open(req, timeout=60) as resp:
                resp.read(4096)
            self.seeded = True
        except Exception:
            self.seeded = False

    def post(self, path: str, payload: dict, referer: str = BASE + "/"):
        """Return parsed JSON or None (failure-isolated, never bypass)."""
        if not self.seeded or path in self.refused:
            return None
        req = urllib.request.Request(
            PROSPECT + path, data=json.dumps(payload).encode(),
            headers={"User-Agent": UA, "Content-Type": "application/json",
                     "Accept": "application/json", "channelId": "VZW-DOTCOM",
                     "Referer": referer})
        # A dropped connection or a server error is asked again after a pause.
        for pause in (self.spacing, 10 * self.spacing, 40 * self.spacing):
            time.sleep(pause)
            try:
                with self.opener.open(req, timeout=60) as resp:
                    return json.loads(resp.read().decode("utf-8"))
            except HTTPError as exc:
                if exc.code in (403, 418, 429):
                    self.refused.add(path)
                    print(f"Verizon refused {path}: HTTP {exc.code}; not asking again")
                    return None
                if exc.code < 500:
                    return None
            except Exception:
                pass
        self.refused.add(path)  # down for now: the next run continues from here
        print(f"Verizon {path} failed three times; left for the next run")
        return None

    def get_text(self, url: str) -> str | None:
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA})
            with self.opener.open(req, timeout=60) as resp:
                return resp.read().decode("utf-8", "replace")
        except Exception:
            return None


PAGE_BASE = "https://espanol.verizon.com/"
PAGE_UA = "Mozilla/5.0 (compatible; promotion-calendar/1.0)"


def fetch_product_page(canonical: str) -> tuple[int | None, str]:
    """(status, html) of a phone's public Spanish-language product page."""
    req = urllib.request.Request(PAGE_BASE + canonical.lstrip("/"),
                                 headers={"User-Agent": PAGE_UA})
    try:
        with urllib.request.urlopen(req, timeout=60) as resp:
            return resp.status, resp.read().decode("utf-8", "replace")
    except HTTPError as exc:
        return exc.code, ""
    except Exception:
        return None, ""


def page_plan_credits(page: str) -> dict[int, tuple[str, float]]:
    """{tier: (promotionId, credit)} the page lists per plan, no trade-in.

    The list is the new-line offer. Ultimate can carry the upgrade offer
    instead, without an amount; that entry is left out."""
    text = "".join(json.loads(f'"{part}"') for part in re.findall(
        r'self\.__next_f\.push\(\[1,"((?:[^"\\]|\\.)*)"\]\)', page))
    credits = {}
    for match in re.finditer(r'"plansData":', text):
        try:
            data, _ = json.JSONDecoder().raw_decode(text, match.end())
        except ValueError:
            continue
        for plan in (data.get("plans") or []) if isinstance(data, dict) else []:
            tier = PLAN_ID_TIER.get(plan.get("planId"))
            found = {(pid, float(m.group(1).replace(",", "")))
                     for pid, promo in (plan.get("promos") or {}).items()
                     if promo.get("promoType") == "BIC" and (m := re.match(
                         r"Save \$([\d,]+(?:\.\d+)?) on your new device",
                         promo.get("badgeText") or ""))}
            if tier and len(found) == 1:
                credits[tier] = found.pop()
    return credits


def plan_ladder(session: ProspectSession, *, model_name: str, brand: str,
                sor_id: str, promo_type: str, promotion_id: str,
                sed_offer_id: str) -> dict[int, dict] | None:
    """NEW/AAL High/Mid/Low credits for one model x promoType (BIC/TRADEIN).

    Returns {tier: {credit, promotionId}} or None on failure.
    """
    payload = {
        "planPromotionRequest": {
            "pageId": "Plan", "isNgdFlow": True, "modelName": model_name,
            "brandName": brand,
            "devicePromotion": [{
                "preselectOfferId": None, "sorId": sor_id,
                "deviceName": f"{brand} {model_name}",
                "promotionType": promo_type,
                "promoIntent": [{"promotionId": promotion_id,
                                 "offerId": str(sed_offer_id),
                                 "choiceOffer": False,
                                 "strategicOffer": False}],
                "flowType": "NSE", "promotionId": promotion_id}]},
        "planPriceRequestData": {"selectedMtnPlanId": "", "lines": [{
            "mtn": "newLine1",
            "plansInfo": [{"planId": pid, "spoList": []}
                          for pid in (74500, 63217, 63215)]}]},
        "isCheckPlanRecommendation": True, "flowName": "NSE"}
    data = session.post(
        "/plansservice/nse/getEligiblePlanPricePromotions", payload)
    eligible = (data or {}).get("eligiblePlanPromotions") or {}
    ladder = {}
    for plan_id, promo in eligible.items():
        tier = PLAN_ID_TIER.get(int(plan_id))
        if tier and promo.get("discountAmount") is not None:
            ladder[tier] = {"credit": float(promo["discountAmount"]),
                            "promotionId": promo.get("promotionId")}
    return ladder or None


def upg_entities(session: ProspectSession, *, model_name: str, brand: str,
                 legacy: dict) -> list[dict]:
    """Upgrade offers of one phone on every myPlan tier.

    The plan endpoint answers flow=EUP only under these promotionType names
    ("BIC" itself errors there), and lists the offers under
    planPromotionResponse instead of eligiblePlanPromotions.
    Returns [{promotionId, tier, credit, marketingId}], tier being the lowest
    plan the offer accepts; offers for older plan families are left out.
    """
    kind = {"BIC": "BIC_EXACT", "TRADEIN_PROMO": "TRADEIN"}.get(
        legacy.get("promoType"))
    if not kind:
        return []
    promotion_id = legacy.get("promotionId") or ""
    data = session.post("/plansservice/nse/getEligiblePlanPricePromotions", {
        "planPromotionRequest": {
            "pageId": "Plan", "isNgdFlow": True, "modelName": model_name,
            "brandName": brand,
            "devicePromotion": [{
                "preselectOfferId": None, "sorId": legacy.get("sorId") or "",
                "deviceName": f"{brand} {model_name}", "promotionType": kind,
                "promoIntent": [{"promotionId": promotion_id,
                                 "offerId": str(legacy.get("sedOfferId") or ""),
                                 "choiceOffer": False,
                                 "strategicOffer": False}],
                "flowType": "EUP", "promotionId": promotion_id}]},
        "planPriceRequestData": {"selectedMtnPlanId": "", "lines": [{
            "mtn": "newLine1",
            "plansInfo": [{"planId": pid, "spoList": []}
                          for pid in (74500, 63217, 63215)]}]},
        "isCheckPlanRecommendation": True, "flowName": "EUP"})
    offers = (((data or {}).get("planPromotionResponse") or {}).get("data")
              or {}).get("eligiblePromotionPlan") or []
    out = []
    for offer in offers:
        plans = [int(x) for x in offer.get("eligiblePlanIDs") or []]
        if (offer.get("promoType") != legacy["promoType"] or not plans
                or not offer.get("discountAmount")
                or any(x not in PLAN_ID_TIER for x in plans)):
            continue
        out.append({"promotionId": offer.get("promotionId"),
                    "tier": max(PLAN_ID_TIER[x] for x in plans),
                    "credit": float(offer["discountAmount"]),
                    "marketingId": offer.get("tradeinMarketingId")})
    return out


def tradein_device_map(session: ProspectSession, *, marketing_id: str,
                       promotion_id: str, sku_id: str,
                       flow: str = "NSE") -> dict[str, float] | None:
    """Exact per-device trade-in credit for one marketingId."""
    data = session.post(
        "/tradeinservice/tradein/nse/getTradeinDiscountDetails",
        {"pageId": "PDP", "flow": flow, "tradeinMarketingId": str(marketing_id),
         "promotionId": promotion_id, "skuId": sku_id})
    devices = ((data or {}).get("data") or {}).get("allTradeinDiscountDevices")
    if not devices:
        return None
    field = "eupDiscountPrice" if flow == "EUP" else "aalDiscountPrice"
    return {name: float(amounts.get(field) or 0)
            for name, amounts in devices.items()
            if float(amounts.get(field) or 0) > 0} or None


def generation_tiers(device_map: dict[str, float],
                     ladder: dict[int, dict] | None,
                     older_by_tier: dict[int, float] | None = None) -> list[dict]:
    """Device map -> generation tiers with per-plan-tier amounts.

    Newer tier amount per plan = the plan ladder; older tier amount per
    plan comes from getSeoDetails entities when available, else the
    device-map amount at High with other tiers null (never scaled by
    guesswork).
    """
    amounts = sorted(set(device_map.values()), reverse=True)
    if not amounts:
        return []
    tiers = []
    for idx, amount in enumerate(amounts):
        devices = sorted(n for n, a in device_map.items() if a == amount)
        if idx == 0 and ladder:
            by_plan = [ladder.get(t, {}).get("credit") for t in (1, 2, 3)]
        elif older_by_tier and idx == 1:
            # The map states the High amount; SEO entities only add Mid/Low.
            by_plan = [amount, older_by_tier.get(2), older_by_tier.get(3)]
        else:
            by_plan = [amount, None, None]
        tiers.append({
            "label": f"Tier{idx + 1}",
            "generationRule": ("newer generation (full credit)" if idx == 0
                               else "older generation (reduced credit)"),
            "eligibleDevices": devices,
            "amountsByPlanTier": by_plan,
            "amountUnit": "credit_total"})
    return tiers


def seo_promos(session: ProspectSession, canonical_url: str,
               flow: str = "NSE", preselect_sed: str = "") -> list[dict]:
    """allPromotions incl. hidden tier/generation variants (getSeoDetails)."""
    data = session.post(
        "/browseservice/nse/getSeoDetails",
        {"data": {"seoUrlName": "/" + canonical_url.strip("/") + "/",
                  "lightweightApi": False, "flow": flow,
                  "isPromoPreSelectFlow": bool(preselect_sed),
                  "selectedOfferId": str(preselect_sed or ""),
                  "iconicFlags": {"retrieveWishList": True}}},
        referer=f"{BASE}/{canonical_url.strip('/')}/")
    if not data:
        return []
    found: list[dict] = []

    def walk(node):
        if isinstance(node, dict):
            if node.get("promotionId") and node.get("promoType"):
                found.append(node)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(data)
    best: dict[str, dict] = {}
    for promo in found:
        current = best.get(promo["promotionId"])
        # Badge stubs share the promotionId; keep the richest object.
        if current is None or (current.get("discAmount") is None
                               and promo.get("discAmount") is not None):
            best[promo["promotionId"]] = promo
    return list(best.values())


def older_tier_amounts(seo: list[dict], device_map: dict[str, float],
                       newer: dict[int, float | None]) -> dict[int, float]:
    """Older-phone trade-in credit for Mid and Low from the page's offers.

    Offers for newer and older phones sit side by side, each open to its
    lowest plan and every plan above it. An older phone never earns more on
    Mid/Low than on High (the device map's second amount), and a newer phone's
    own amount for that plan is not the older one: the best offer left is what
    an older phone gets.
    """
    amounts = sorted(set(device_map.values()), reverse=True)
    if len(amounts) < 2:
        return {}
    older: dict[int, float] = {}
    for plan in (3, 2):
        found = {float(p["discAmount"]) for p in seo
                 if p.get("promoType") == "TRADEIN_PROMO"
                 and p.get("discAmount") is not None
                 and max((PLAN_ID_TIER[int(x)] for x in p.get("planIds") or []
                          if int(x) in PLAN_ID_TIER), default=0) == plan
                 and float(p["discAmount"]) <= amounts[1]
                 and float(p["discAmount"]) != newer.get(plan)}
        # A Welcome offer is open to Plus as well.
        best = max(found | ({older[3]} if plan == 2 and 3 in older else set()),
                   default=None)
        if best is not None and (plan == 3 or found):
            older[plan] = best
    return older


def upg_bic_rotation(session: ProspectSession, canonical_url: str,
                     upg_sed_offer_id: str) -> dict[int, float]:
    """UPG BIC sibling credits via EUP preselect rotation.

    Rotation returns the sibling one tier below the preselected
    entity's minimum tier: Ultimate-only -> Mid sibling; Plus+Ultimate
    -> Low (Welcome+) sibling (verified 2026-12-19: iPhone 17e Low
    $300, Galaxy S26 FE / A37 Low $420). Ultimate-only Low is on no
    public route (rotation only toggles Ultimate<->Mid) and stays
    entity-ineligible/sibling-unknown -- never estimated. Returns
    {tier: credit} keyed by the sibling's minimum eligible tier;
    empty on failure (no retry; next daily run retries naturally).
    Tier numbering is deep-schema (1=High, 2=Mid, 3=Low).
    """
    siblings: dict[int, float] = {}
    for promo in seo_promos(session, canonical_url, flow="EUP",
                            preselect_sed=upg_sed_offer_id):
        if promo.get("promoType") != "BIC":
            continue
        tiers = {PLAN_ID_TIER[int(p)] for p in promo.get("planIds") or []
                 if int(p) in PLAN_ID_TIER}
        flows = promo.get("eligibleFlows") or []
        upgrade = "EUP" in flows or "Upgrade" in str(promo.get("lineRequired") or "")
        if tiers and upgrade and promo.get("discAmount"):
            # Sibling tier = its lowest eligible plan (Welcome+ -> Low).
            siblings.setdefault(max(tiers), float(promo["discAmount"]))
    return siblings


def upg_bic_mid(session: ProspectSession, canonical_url: str,
                upg_sed_offer_id: str) -> float | None:
    """Back-compat wrapper: Mid sibling credit only."""
    return upg_bic_rotation(session, canonical_url, upg_sed_offer_id).get(2)


_SWITCH_RE = re.compile(r"\$(\d+(?:\.\d+)?)/mo\.?\s*switch discount", re.I)
_BYOD_PRICE_RE = re.compile(r"\$(\d+(?:\.\d+)?)/month per line", re.I)
_BYOD_LINES_RE = re.compile(r"(\d+) lines for \$(\d+)/mo\b", re.I)
_BYOD_CREDIT_RE = re.compile(
    r"w/(\d+) lines, less \$(\d+) monthly promo credits applied to account "
    r"over (\d+) months", re.I)


def _byod_multi_line(plain: str) -> dict | None:
    """The new-customer price for several lines, only when the headline and
    the fine print speak of the same number of lines."""
    plain = re.sub(r"\s+", " ", plain)
    price, credit = _BYOD_LINES_RE.search(plain), _BYOD_CREDIT_RE.search(plain)
    if not price or not credit or price.group(1) != credit.group(1):
        return None
    return {"lines": int(price.group(1)), "total": int(price.group(2)),
            "monthlyCredit": int(credit.group(2)), "months": int(credit.group(3))}


def byod_plan_offer(session: ProspectSession, observed: str) -> dict | None:
    """BYOD+/port-in plan-level offer parsed from public BYOD fine print."""
    text = session.get_text(f"{BASE}/bring-your-own-device/")
    if not text:
        return None
    plain = re.sub(r"<[^>]+>", " ", text)
    switch = _SWITCH_RE.search(plain)
    if not switch:
        return None
    price = _BYOD_PRICE_RE.search(plain)
    return {
        "id": "verizon-byod-switch-discount",
        "carrier": "Verizon", "brand": "Verizon",
        "queryModels": ["BYOD (bring your own device)"],
        "headlineModel": "BYOD (bring your own device)",
        "benefitModel": "Simplicity Plan (BYOD)",
        "benefitType": "discount", "category": "ETC",
        "title": "BYOD+ switch discount",
        "lineActions": ["BYOD_PLUS", "NEW_PORT"],
        "lineActionRaw": "BYOD + port-in (switch discount requires "
                         "smartphone line port-in)",
        "planTiers": [],
        "headlineCredit": None,
        "headlineMonthly": float(price.group(1)) if price else None,
        "retail": None, "termMonths": None,
        "tradeIn": {"required": False, "anyCondition": None,
                    "generationTiers": []},
        "startDate": None, "endDate": None, "endDateUndetermined": False,
        "followUp": None, "crm": None,
        "lineCharge": float(switch.group(1)),
        "eligibilityNotes": [
            f"${switch.group(1)}/mo switch discount requires smartphone "
            "line port-in (excludes Verizon Prepaid) or eligible carrier "
            "bill within 45 days; Simplicity Plan BYOD pricing after "
            "AutoPay + switch discount (public BYOD page fine print). "
            "No separate BYOD+ device credit is published; device promos "
            "carry isPortInRestricted=false (Port = Non-Port amount)."],
        "source": {"type": "public_terms",
                   "url": f"{BASE}/bring-your-own-device/",
                   "label": "Verizon BYOD page fine print"},
        "observedDate": observed, "confidence": "High",
        "rawText": None, "evidence": None,
        "unknownFields": ["followUp", "crm"],
        "legacy": {"promotionId": "byod-switch-discount",
                   "promoType": "BYOD_PLAN",
                   "multiLine": _byod_multi_line(plain)},
    }
