import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

BRAND_URLS = {
    "Apple": "https://www.t-mobile.com/offers/apple-iphone-deals",
    "Samsung": "https://www.t-mobile.com/offers/samsung-phone-deals",
    "Google": "https://www.t-mobile.com/offers/google-phone-deals",
}
# T-Mobile's list of every current offer; each offer's terms sit in a hidden
# modal on the one page, with the promo code and start date the cards leave out.
OFFICIAL_URL = "https://www.t-mobile.com/offers/promotional-offer-details"
MODEL_PATTERN = re.compile(
    r"(iPhone\s+[A-Za-z0-9 +.-]+|Galaxy\s+[A-Za-z0-9 +.-]+|Pixel\s+[A-Za-z0-9 +.-]+)",
    re.I,
)
# T-Mobile's offer-detail modal states the exact device price as
# "$X <dash> <Brand Model Storage>)" inside a parenthetical, e.g.
# "(e.g., $1,899.99 - Samsung Galaxy Z Fold8 256GB)". The dash glyph varies
# (en dash / em dash), so match any single separator character.
# Separator is a dash variant only: a loose "." also matched the
# trade-in anchor "$550: Galaxy A14)" and (with "+" models failing the
# old character class) labeled Galaxy S26+ On Us as "Galaxy A14".
PRICE_MODEL_PATTERN = re.compile(
    r"\$([\d,]+(?:\.\d{2})?)\s*[-–—]\s*([A-Za-z][A-Za-z0-9 +]{2,50}?)\)")
# Offer terms state the credit either as "Up to $X via bill credits" or
# plainly as "$X via bill credits"; both forms appear in the same snapshot,
# so "Up to" must be optional or plain-form offers parse as zero credit.
CREDIT_PATTERN = re.compile(r"(?:Up to )?\$([\d,]+(?:\.\d{2})?) via bill credits", re.I)
PLAN_PATTERN = re.compile(r"\$(\d+)\+/mo\.? plan", re.I)
TRADE_IN_SAVE_PATTERN = re.compile(
    r"(?:Save:?\s*|/\s*)\$([\d,]+(?:\.\d{2})?):\s*([A-Za-z0-9 +]+?)(?=\s*/|\)|;|$)", re.I)
# The credit term is stated on the offer card ("With 36 monthly bill
# credits", sometimes "With up to 36 monthly bill credits"), not in the
# detail modal. Parse it from the card/headline text; fall back to the
# historical 24 months only when no term is stated.
TERM_PATTERN = re.compile(r"(?:up to )?(\d+)\s+monthly bill credits", re.I)
TERM_MONTHS = 24
# The current qualifying-plan list sits before the "Better Value" alt-line-count
# clause and the legacy "(Existing members only)" Go5G carve-out, e.g. "Most
# voice plans, e.g., Essentials, Experience More, Experience Beyond: At least
# 1 new line." When this section names a tier explicitly, that tier shares the
# same advertised price as every named tier above it; unnamed tiers stay
# unverified rather than assumed.
QUALIFYING_SECTION_PATTERN = re.compile(r"^(.*?)Better Value", re.I | re.S)
TIER_NAME_PATTERN = {
    "low": re.compile(r"T-Mix Standard|\bEssentials\b|\bGo5G\b(?!\s*Next)", re.I),
    "mid": re.compile(r"T-Mix More|Experience More", re.I),
    "high": re.compile(r"T-Mix Loaded|Experience Beyond", re.I),
}
# Current ladder is T-Mix: Loaded $95+/3 Picks, More $75+/2, Standard
# $55+/1 (Saver $45 outside). Terms state a minimum plan price; every
# tier at/above it qualifies at the same advertised amount, tiers below
# are ineligible (no reduced amount is published).
TIER_THRESHOLD = {"high": 95, "mid": 75, "low": 55}


def qualifying_tiers(detail_text: str) -> set[str]:
    # Literal named plans take precedence (legacy names stay legacy in
    # matchedPlans); threshold is the floor evidence otherwise.
    match = QUALIFYING_SECTION_PATTERN.search(detail_text)
    section = match.group(1) if match else detail_text
    named = {tier for tier, pattern in TIER_NAME_PATTERN.items()
             if pattern.search(section)}
    if named:
        return named
    plan_match = PLAN_PATTERN.search(detail_text)
    if plan_match:
        threshold = int(plan_match.group(1))
        return {tier for tier, price in TIER_THRESHOLD.items()
                if threshold <= price}
    return set()


def clean(value: str) -> str:
    return re.sub(r"\s+", " ", value).strip()


def strip_storage(model_text: str) -> str:
    return re.sub(r"\s*\d+\s*GB$", "", model_text, flags=re.I).strip()


def canonical_model(text: str) -> str | None:
    # Model comes from the price parenthetical ONLY -- never from
    # trade-in anchor text (that mislabeled Galaxy S26+ On Us as
    # "Galaxy A14", its reduced-anchor device).
    matches = list(MODEL_PATTERN.finditer(text))
    if not matches:
        return None
    return clean(strip_storage(clean(matches[-1].group(1))))


def detect_trade(detail_text: str) -> bool:
    """Trade detection across all wording variants in the terms.

    The old regex required "trade-in (e.g., Save $..." and missed
    "Save: $X:" (Samsung), "eligible trade-in in any condition
    (e.g., Save..." and "trade-in (e.g., Save:..." -- 7 of 28 records
    were misclassified EIP and lost their anchors.
    """
    if re.search(r"no trade-?in needed", detail_text, re.I):
        return False
    return bool(TRADE_IN_SAVE_PATTERN.search(detail_text)) or bool(re.search(
        r"eligible trade-in|trade in an eligible|with trade\b|trade-in \(e\.g\.",
        detail_text, re.I))


def split_dual_offer(detail_text: str) -> list[str]:
    """Split "New Line Offer: ... Trade Offer: ..." modals into variants."""
    parts = re.split(r"(?:New Line Offer|Trade Offer)\s*:", detail_text,
                     flags=re.I)
    variants = [part.strip() for part in parts[1:] if part.strip()]
    return variants if len(variants) >= 2 else [detail_text]




def _line_action(detail_text: str, trade_in: bool) -> str:
    text = detail_text.lower()
    if "port-in" in text and "new" in text and "line" in text:
        return "New line / port-in"
    if "eligible upgrade" in text:
        return "Upgrade"
    if "new voice line" in text or "new line" in text:
        return "New line"
    if trade_in:
        return "Upgrade (trade-in, existing line)"
    return "Offer-dependent"


def parse_offer_detail(headline: str, detail_text: str, brand: str, source: str) -> dict | None:
    detail_text = clean(detail_text)
    price_match = PRICE_MODEL_PATTERN.search(detail_text)
    if not price_match:
        return None
    model = canonical_model(price_match.group(2))
    if not model:
        return None
    retail = round(float(price_match.group(1).replace(",", "")), 2)

    credit_match = CREDIT_PATTERN.search(detail_text)
    credit = min(round(float(credit_match.group(1).replace(",", "")), 2), retail) if credit_match else 0.0
    term_match = TERM_PATTERN.search(headline) or TERM_PATTERN.search(detail_text)
    term = int(term_match.group(1)) if term_match else TERM_MONTHS
    if not 12 <= term <= 48:
        term = TERM_MONTHS
    monthly = round(max(0.0, retail - credit) / term, 2)

    trade_in = detect_trade(detail_text)
    mechanic = "Trade-in" if trade_in else "EIP"

    plan_match = PLAN_PATTERN.search(detail_text)
    plan = f"${plan_match.group(1)}+/mo. plan w/AutoPay" if plan_match else "Eligible T-Mobile plan"

    tiv = None
    if True:  # anchors whenever present, never gated on category
        save_values = TRADE_IN_SAVE_PATTERN.findall(detail_text)
        if save_values:
            tiv = " / ".join(f"${value}: {clean(name)}" for value, name in save_values[:3])

    any_condition = bool(re.search(r"any condition", detail_text, re.I))
    offer_id = hashlib.sha256(f"T-Mobile|{brand}|{model}|{retail}|{mechanic}".encode()).hexdigest()[:16]

    tiers = qualifying_tiers(detail_text)
    # No threshold/named plan stated: tier unknown (미확인), never
    # fabricated as high-only eligibility.
    tier_ladder = {tier: (monthly if tier in tiers else None) for tier in ("low", "mid", "high")}

    def tier_text(value: float | None) -> str:
        if value is None:
            return "N/C"
        return "free" if value == 0 else f"${value:g}"

    return {
        "id": f"tmobile-{offer_id}", "offerId": offer_id, "carrier": "T-Mobile", "brand": brand,
        "model": model, "mechanic": mechanic,
        "internalShorthand": " / ".join(tier_text(tier_ladder[k]) for k in ("high", "mid", "low")),
        "anyCondition": any_condition, "tiv": tiv, "eligibleGenerations": None,
        "tierLadder": tier_ladder,
        "headline": clean(headline)[:160], "verizonDisplay": f"${monthly:g}/mo after {term}-month bill credits",
        "rawText": detail_text[:2400], "credit": credit, "monthly": monthly, "retail": retail,
        "plan": plan, "lineAction": _line_action(detail_text, trade_in),
        "tradeIn": trade_in, "portIn": None, "term": term, "confidence": "High",
        "status": "Live direct", "source": source, "sourceLabel": f"T-Mobile {brand} offers",
        "observed": datetime.now(timezone.utc).date().isoformat(),
        "note": "Direct T-Mobile offer card and full-terms modal.",
        "detailScreenshot": None, "detailText": None,
    }


def parse_offer_details(headline: str, detail_text: str, brand: str,
                        source: str) -> list[dict]:
    offers = []
    for variant in split_dual_offer(clean(detail_text)):
        offer = parse_offer_detail(headline, variant, brand, source)
        if offer:
            offers.append(offer)
    return offers


def collect_brand(page, brand: str, url: str, evidence_dir: Path) -> list[dict]:
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=90000)
        page.wait_for_timeout(7000)
        page.screenshot(path=evidence_dir / f"{brand.lower()}-grid.jpg", type="jpeg", quality=72, full_page=True)
    except Exception as exc:
        # A blocked/timed-out brand page must not kill the whole job.
        print(f"T-Mobile fetch failed for {brand} ({url}): {exc}")
        return []

    offers: list[dict] = []
    seen: set[str] = set()
    controls = page.get_by_text("Get full terms", exact=True)
    for index in range(controls.count()):
        control = controls.nth(index)
        headline = control.evaluate(r"""el => {
          let node = el;
          for (let depth = 0; depth < 8 && node; depth++) {
            const text = (node.innerText || '').replace(/\s+/g, ' ').trim();
            if (text.length > 20 && text.length < 700) return text;
            node = node.parentElement;
          }
          return '';
        }""")
        try:
            control.click(timeout=5000)
            page.wait_for_timeout(900)
            dialogs = page.locator("[role='dialog']")
            visible_dialog = next((dialog for dialog in dialogs.all() if dialog.is_visible()), None)
            if visible_dialog:
                detail_text = visible_dialog.inner_text(timeout=5000)
                parsed = parse_offer_details(headline, detail_text, brand, url)
                offer = parsed[0] if parsed else None
                for extra in parsed[1:]:
                    if extra["id"] not in seen:
                        offers.append(extra)
                        seen.add(extra["id"])
                if offer and offer["id"] not in seen:
                    filename = f"{offer['offerId']}.jpg"
                    (evidence_dir / "details").mkdir(parents=True, exist_ok=True)
                    visible_dialog.screenshot(path=evidence_dir / "details" / filename, type="jpeg", quality=82)
                    offer["detailScreenshot"] = f"./tmobile-evidence/details/{filename}"
                    offer["detailText"] = detail_text[:20000]
                    offers.append(offer)
                    seen.add(offer["id"])
            page.keyboard.press("Escape")
            page.wait_for_timeout(300)
        except Exception:
            try:
                page.keyboard.press("Escape")
            except Exception:
                pass
    return offers


def parse_official_offer(text: str) -> dict | None:
    """One modal of the official offer list -> code, dates and trade-in examples."""
    text = clean(text)
    head = re.match(r"(.*?)\s*\(ID\s*(\d+)\)", text)
    code = re.search(r"Promo Code:\s*([A-Z]\d{3,4})", text)
    if not head or not code:
        return None

    def day(label: str) -> str | None:
        found = re.search(label + r" Date:\s*([A-Z][a-z]+ \d{1,2}, \d{4})", text)
        return (datetime.strptime(found.group(1), "%B %d, %Y").date().isoformat()
                if found else None)
    plan = PLAN_PATTERN.search(text)
    return {"id": head.group(2), "code": code.group(1), "title": head.group(1),
            "startDate": day("Start"), "endDate": day("End"),
            "planFloor": int(plan.group(1)) if plan else None,
            "tradeExamples": [
                {"credit": float(amount.replace(",", "")), "device": clean(device)}
                for amount, device in re.findall(
                    r"\$([\d,]+):\s*([A-Za-z][A-Za-z0-9+ ]*?)\s*(?=[/;)])", text)]}


def collect_official_offers(page) -> list[dict]:
    page.goto(OFFICIAL_URL, wait_until="domcontentloaded", timeout=90000)
    page.wait_for_timeout(5000)
    texts = page.locator(".phx-modal--disclosure").evaluate_all(
        "els => els.map(e => e.textContent)")
    offers = {o["id"]: o for o in map(parse_official_offer, texts) if o}
    return list(offers.values())


def collect_tmobile(output_path: Path, evidence_dir: Path) -> dict:
    from playwright.sync_api import sync_playwright

    evidence_dir.mkdir(parents=True, exist_ok=True)
    offers: list[dict] = []
    sources = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        context = browser.new_context(locale="en-US", viewport={"width": 1440, "height": 1000})
        page = context.new_page()
        for brand, url in BRAND_URLS.items():
            try:
                brand_offers = collect_brand(page, brand, url, evidence_dir)
            except Exception as exc:
                print(f"T-Mobile collection failed for {brand} ({url}): {exc}")
                brand_offers = []
            offers.extend(brand_offers)
            capture = f"{len(brand_offers)} direct offer cards" if brand_offers else "fetch failed (blocked/error)"
            sources.append({"label": f"T-Mobile {brand}", "url": url, "priority": "P0", "capture": capture})
        try:
            official = collect_official_offers(page)
        except Exception as exc:  # never kills device collection
            print(f"T-Mobile official offer list failed: {exc}")
            official = []
        print(f"T-Mobile official offer list: {len(official)} offers")
        browser.close()

    etc_records = []
    try:
        from .public_offers import tmobile_etc_records
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=True)
            page = browser.new_page()
            page.goto("https://www.t-mobile.com/offers",
                      wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(5000)
            etc_records = tmobile_etc_records(
                page.inner_text("body"),
                datetime.now(timezone.utc).date().isoformat())
            browser.close()
    except Exception as exc:  # ETC leg never kills device collection
        print(f"T-Mobile /offers ETC capture failed: {exc}")
    payload = {
        "meta": {"carrier": "T-Mobile", "market": "US", "snapshotDate": datetime.now(timezone.utc).date().isoformat(),
                 "zipCode": "Public national listing", "verification": "Direct T-Mobile offer cards and full-terms modal"},
        "promotions": offers, "etcRecords": etc_records, "officialOffers": official,
        "plans": [], "targets": sources,
    }
    # Same preservation pattern as grid/AT&T: never overwrite the last
    # verified snapshot with an empty (blocked/errored) run.
    if not offers:
        payload["runFailed"] = True
        print(
            "T-Mobile collection FAILED (no offers collected); "
            "keeping the previous tmobile-snapshot.json instead of overwriting it."
        )
        if output_path.exists():
            try:
                return json.loads(output_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError):
                pass
        return payload
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload
