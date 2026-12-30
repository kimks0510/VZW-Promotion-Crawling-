"""Canada collection: Bell offers + Telus/Rogers/Samsung CA/Apple CA probe.

Prototype (2026-12-30) findings: Bell device listing is SSR and
parseable; Telus/Rogers are JS shells from text fetch; Samsung CA and
Apple CA open via text fetch but runner egress is unverified. This
collector therefore (1) collects Bell cards (CAD, 24-month, Flex
return-program monthly and buyout kept separate from any keep/own
monthly), (2) probes Telus/Rogers/Samsung CA/Apple CA routes recording
status, byte size and embedded-JSON markers only, and (3) parses the
Apple CA Trade In table when present (HTML table confirmed locally
2026-12-30) into the manufacturer section. Samsung CA reuses the US
parser shape once its probe returns 200 on the runner; until then it
stays probe-only, never fabricated.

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
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data" / "ca"
MIRROR = ROOT / "public" / "downloads" / "ca"
DATASET = DATA / "canada.json"
UA = "VZW-Promotion-Crawling canada check (public pages only)"
SPACING_SECONDS = 2.0

BELL_URL = "https://www.bell.ca/Accessibility_services/Mobile_handsets"
PROBE_ROUTES = {
    "Telus": "https://www.telus.com/en/mobility/phones",
    "Rogers": "https://www.rogers.com/phones",
    "SamsungCA": "https://www.samsung.com/ca/smartphones/galaxy-s26-ultra/buy/",
    "AppleCA": "https://www.apple.com/ca/shop/trade-in",
}


def fetch(url, timeout=30):
    req = urllib.request.Request(
        url, headers={"User-Agent": UA, "Accept-Language": "en-CA"})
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
        monthly = re.search(
            r"\$\s*([0-9]+(?:\s*\.[0-9]{2})?)\s+(\d{2})\s+monthly payments",
            text)
        if not monthly:
            continue
        buyout = re.search(r"pay \$([0-9,]+(?:\.[0-9]{2})?) \(0% APR\)", text)
        plan = re.search(r"rate plan starting at \$([0-9]+(?:\.[0-9]{2})?)/mo",
                         text)
        down = re.search(r"\$\s*([0-9]+(?:\.[0-9]{2})?)\s+down", text)
        cards.append({
            "country": "CA", "currency": "CAD", "carrier": "Bell",
            "model": re.sub(r"\s+", " ", title.group(1)).strip(),
            "downPayment": float(down.group(1)) if down else None,
            "returnProgram": {
                "name": "Flex Option",
                "monthly": float(monthly.group(1).replace(" ", "")),
                "termMonths": int(monthly.group(2)),
                "buyout": (float(buyout.group(1).replace(",", ""))
                           if buyout else None),
            },
            "planMonthlyFrom": float(plan.group(1)) if plan else None,
        })
    # Dedupe by model, keep first.
    seen, out = set(), []
    for card in cards:
        if card["model"] not in seen:
            seen.add(card["model"])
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


def collect_canada(date, fetcher=fetch, sleep=time.sleep):
    probes, bodies = [], {}
    for name, url in PROBE_ROUTES.items():
        probe, body = probe_route(name, url, fetcher)
        probes.append(probe)
        bodies[name] = body if probe["status"] == 200 else ""
        sleep(SPACING_SECONDS)
    status, bell_html = fetcher(BELL_URL)
    print(f"Canada Bell: HTTP {status} bytes {len(bell_html)}")
    sleep(SPACING_SECONDS)
    bell_cards = parse_bell_cards(bell_html) if status == 200 else []
    apple_rows = (parse_apple_ca_trade_in(bodies["AppleCA"])
                  if bodies.get("AppleCA") else [])
    return {
        "country": "CA", "currency": "CAD", "observedDate": date,
        "bell": {"stale": not bell_cards, "cards": bell_cards,
                 "source": {"type": "public_page", "url": BELL_URL}},
        "probes": probes,
        "manufacturers": {
            "AppleCA": {"channel": "manufacturer", "country": "CA",
                        "currency": "CAD", "stale": not apple_rows,
                        "tradeIn": {"perModelTable": apple_rows}},
            "SamsungCA": {"channel": "manufacturer", "country": "CA",
                          "currency": "CAD", "probeOnly": True,
                          "stale": True, "tradeIn": {"perModelTable": []}},
        },
    }


def update_dataset(previous, fresh, date):
    if fresh["bell"]["cards"] or not previous:
        dataset = fresh
        if previous and not fresh["manufacturers"]["AppleCA"]["tradeIn"]["perModelTable"]:
            old = previous.get("manufacturers", {}).get("AppleCA")
            if old and old.get("tradeIn", {}).get("perModelTable"):
                old["stale"] = True
                dataset["manufacturers"]["AppleCA"] = old
        return dataset
    previous["bell"]["stale"] = True
    previous["probes"] = fresh["probes"]
    previous["lastCheckedDate"] = date
    return previous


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
                 "bell": {"stale": True, "cards": []}, "probes": [],
                 "manufacturers": {}}
    dataset = update_dataset(previous, fresh, date)
    DATA.mkdir(parents=True, exist_ok=True)
    DATASET.write_text(json.dumps(dataset, ensure_ascii=False, indent=1),
                       encoding="utf-8")
    MIRROR.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(DATASET, MIRROR / "canada.json")
    stage_for_workflow_commit()
    print(f"canada checked {date}; Bell cards="
          f"{len(dataset['bell']['cards'])} stale={dataset['bell']['stale']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
