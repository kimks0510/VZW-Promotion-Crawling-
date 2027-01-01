import hashlib
import html
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urljoin, urlparse


GRID_URL = "https://www.verizon.com/smartphones/"
OTHER_DEVICE = re.compile(r"\bon an? .*?(?:tablet|watch|\btab\b|ipad|buds)", re.I)
SUPPORTED_BRANDS = ("Apple", "Samsung", "Google", "Motorola")


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def clean_text(value: str | None) -> str:
    return re.sub(r"\s+", " ", value or "").strip()


def money(pattern: str, text: str) -> float | None:
    match = re.search(pattern, text, re.I)
    return float(match.group(1).replace(",", "")) if match else None


def infer_brand(text: str) -> str | None:
    lowered = text.lower()
    aliases = {
        "Apple": ("apple", "iphone"),
        "Samsung": ("samsung", "galaxy"),
        "Google": ("google", "pixel"),
        "Motorola": ("motorola", "moto ", "razr"),
    }
    return next((brand for brand, words in aliases.items() if any(word in lowered for word in words)), None)


def parse_detail_url(url: str | None) -> dict:
    if not url:
        return {}
    query = parse_qs(urlparse(url).query)
    return {
        key: query.get(key, [None])[0]
        for key in ("promoId", "deviceId", "skuId", "flow", "loanTerm")
        if query.get(key)
    }


@dataclass
class GridOffer:
    offer_id: str
    brand: str
    model: str
    advertised_monthly: float | None
    regular_monthly: float | None
    retail_price: float | None
    saving: float | None
    term_months: int | None
    card_text: str
    product_url: str | None
    detail_url: str | None
    detail_params: dict
    detail_text: str | None
    evidence_level: str
    detail_error: str | None


def parse_card(card_text: str, product_url: str | None = None, detail_url: str | None = None) -> GridOffer | None:
    text = clean_text(card_text)
    brand = infer_brand(text)
    model_match = re.search(
        r"(?:Apple\s+)?iPhone\s+[A-Za-z0-9 +.-]+|(?:Samsung\s+)?Galaxy\s+[A-Za-z0-9 +.-]+|"
        r"(?:Google\s+)?Pixel\s+[A-Za-z0-9 +.-]+|(?:Motorola\s+)?(?:moto|razr)\s+[A-Za-z0-9 +.-]+",
        text,
        re.I,
    )
    if not brand or not model_match:
        return None
    model = clean_text(model_match.group(0))
    model = re.split(r"\s+(?:Starts|starting|was|Retail|Save|Details)\b", model, flags=re.I)[0]
    advertised = money(r"Starts?\s+at\s+\$([0-9,.]+)\s*/?mo", text)
    regular = money(r"was\s+\$([0-9,.]+)\s*/?mo", text)
    if regular is None:
        monthly_values = [float(value.replace(",", "")) for value in re.findall(r"\$([0-9,.]+)\s*/?mo", text, re.I)]
        regular = monthly_values[1] if len(monthly_values) > 1 else None
    retail = money(r"Retail\s+price\s*:?\s*\$([0-9,.]+)", text)
    saving = money(r"Save\s+\$([0-9,.]+)", text)
    term_match = re.search(r"(?:for\s+)?(24|30|36)\s+months?", text, re.I)
    identity = f"{brand}|{model}|{advertised}|{retail}|{detail_url or ''}"
    return GridOffer(
        offer_id=hashlib.sha256(identity.encode()).hexdigest()[:16],
        brand=brand, model=model, advertised_monthly=advertised, regular_monthly=regular,
        retail_price=retail, saving=saving,
        term_months=int(term_match.group(1)) if term_match else None,
        card_text=text[:2000], product_url=product_url, detail_url=detail_url,
        detail_params=parse_detail_url(detail_url), detail_text=None,
        evidence_level="card_confirmed", detail_error=None,
    )


def parse_api_offers(payload: dict) -> list[GridOffer]:
    offers: list[GridOffer] = []
    for product in (payload.get("productListById") or {}).values():
        brand = product.get("brandName")
        if brand not in SUPPORTED_BRANDS or not product.get("isSmartPhone", True):
            continue
        model = clean_text(html.unescape(product.get("displayName") or ""))
        prices = product.get("price") or {}
        dpp = prices.get("DPP") or {}
        retail = money(r"([0-9,.]+)", str((prices.get("FRP") or {}).get("originalPrice")))
        promotions = (((dpp.get("promotion") or {}).get("price") or {}).get("allPromotions") or [])
        if not promotions and dpp.get("discountDisplay"):
            promotions = [dpp]
        for promotion in promotions:
            messages = promotion.get("promoBadgeMessages") or []
            # "Save up to $650 on a Tablet" sits on every phone, priced as if it
            # came off the phone.
            if any(OTHER_DEVICE.search(m.get("badgeText") or "") for m in messages):
                continue
            detail_path = next((item.get("badgeToolTipUrl") for item in messages if item.get("badgeToolTipUrl")), None)
            detail_url = urljoin(GRID_URL, detail_path) if detail_path else None
            advertised = promotion.get("discountedPrice")
            regular = promotion.get("originalPrice", dpp.get("originalPrice"))
            saving = promotion.get("discAmount")
            terms = clean_text(" ".join(filter(None, [
                promotion.get("lineRequired"), promotion.get("planReqmt"), promotion.get("selectPlan"),
                promotion.get("flashSale"), promotion.get("online"),
            ])))
            identity = f"{brand}|{model}|{promotion.get('promotionId')}|{detail_url or ''}"
            offers.append(GridOffer(
                offer_id=hashlib.sha256(identity.encode()).hexdigest()[:16],
                brand=brand,
                model=model,
                advertised_monthly=float(advertised) if advertised is not None else None,
                regular_monthly=float(regular) if regular is not None else None,
                retail_price=retail,
                saving=float(saving) if saving is not None else None,
                term_months=int(promotion.get("contractDuration") or dpp.get("contractTerm") or 36),
                card_text=clean_text(" ".join(dict.fromkeys(item.get("badgeText", "") for item in messages))),
                # canonicalUrl is site-relative and already starts with smartphones/
                product_url=urljoin("https://www.verizon.com/", product.get("canonicalUrl") or ""),
                detail_url=detail_url,
                detail_params=parse_detail_url(detail_url),
                detail_text=terms or None,
                evidence_level="offer_metadata_confirmed",
                detail_error=None if detail_url else "Details URL not present in API response",
            ))
    return offers


CARD_JS = r"""a => {
  let node = a;
  while (node && node !== document.body) {
    const text = (node.innerText || '').trim();
    if (/\$[\d.,]+/.test(text) && text.length < 900) return node.parentElement || node;
    node = node.parentElement;
  }
  return null;
}"""


def card_slug(href: str | None) -> str | None:
    match = re.search(r"/smartphones/([a-z0-9-]+)/?\?sku=", href or "")
    return match.group(1) if match else None


def capture_cards(page, output_dir: Path) -> int:
    """One image per phone card on the already-open grid page. Offer detail
    pages sit under /us/, which robots.txt disallows, so they are not
    crawled; the offer's own API fields are the terms evidence."""
    output_dir.mkdir(parents=True, exist_ok=True)
    for old in output_dir.glob("*.jpg"):
        old.unlink()  # never show a previous run's price as today's
    for _ in range(10):  # product photos load on scroll
        page.mouse.wheel(0, 1200)
        page.wait_for_timeout(300)
    seen = set()
    for link in page.query_selector_all("a[href*='/smartphones/']"):
        slug = card_slug(link.get_attribute("href"))
        if not slug or slug in seen:
            continue
        try:
            card = link.evaluate_handle(CARD_JS).as_element()
            if card:
                card.screenshot(path=output_dir / f"{slug}.jpg", type="jpeg", quality=80, timeout=5000)
                seen.add(slug)
        except Exception as exc:
            print(f"Verizon card capture failed for {slug}: {exc}")
    return len(seen)


def collect_grid(output_path: Path, screenshot_dir: Path) -> dict:
    """Offers from the public catalog feed, pictures from the open page.

    The page itself stopped requesting that feed in late September 2026, so
    waiting for the page to load it returned nothing; it is read directly, as
    the promotion calendar does.
    """
    from .deep_promotions import VERIZON_GRID_URL, fetch_json

    status, feed, error = fetch_json(VERIZON_GRID_URL)
    offers = parse_api_offers(feed) if feed else []
    payload = {
        "generatedAt": utc_now(),
        "sourceUrl": GRID_URL,
        "statusCode": status,
        "brands": list(SUPPORTED_BRANDS),
        "coverage": {
            brand: {"cardConfirmed": sum(o.brand == brand for o in offers),
                    "detailsConfirmed": 0,
                    "offerMetadataConfirmed": sum(o.brand == brand for o in offers)}
            for brand in SUPPORTED_BRANDS
        },
        "offers": [asdict(item) for item in offers],
        "errors": [error] if error else [],
    }
    # A failed fetch must not erase the last verified offers.
    if offers:
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    else:
        payload["runFailed"] = True
        print(f"Grid collection FAILED (HTTP {status}, {error}); "
              "keeping the previous grid-offers.json.")
    try:  # pictures are best-effort
        capture_page(screenshot_dir)
    except Exception as exc:
        print(f"Verizon page capture failed: {exc}")
    return payload


def capture_page(screenshot_dir: Path) -> None:
    from playwright.sync_api import sync_playwright

    screenshot_dir.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(headless=True)
        try:
            page = browser.new_page(locale="en-US", viewport={"width": 1440, "height": 1000})
            page.goto(GRID_URL, wait_until="domcontentloaded", timeout=90000)
            page.wait_for_timeout(8000)
            page.screenshot(path=screenshot_dir / "all-brands-grid.jpg", type="jpeg",
                            quality=70, full_page=True)
            print(f"Verizon model cards captured: {capture_cards(page, screenshot_dir / 'cards')}")
        finally:
            browser.close()
