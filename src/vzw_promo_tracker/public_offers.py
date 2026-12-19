"""Public ETC / fee / plan-offer records for all three carriers.

Exhaust investigations (2026-12-19) found these categories on public
terms/offers pages. Amounts are parsed fresh every run -- never
hardcoded, and a parse/fetch failure omits that record (failure
isolation) instead of reusing a stale value. ``lineCharge`` stays an
internal-calendar field except where a carrier publishes a per-line
charge with that meaning (T-Mobile device connection charge, handled
in deep_promotions); one-time fees live in ``legacy``.
"""
from __future__ import annotations

import re


def _plain(html_text: str | None) -> str:
    if not html_text:
        return ""
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", html_text))


def _record(*, rid, carrier, title, url, observed, credit=None, monthly=None,
            term=None, actions=("UNKNOWN",), notes=(), legacy=None,
            benefit=None, confidence="High"):
    return {
        "id": rid, "carrier": carrier, "brand": carrier,
        "queryModels": [benefit or title], "headlineModel": benefit or title,
        "benefitModel": benefit or title, "benefitType": "discount",
        "category": "ETC", "title": title, "lineActions": list(actions),
        "lineActionRaw": title, "planTiers": [],
        "headlineCredit": credit, "headlineMonthly": monthly,
        "retail": None, "termMonths": term,
        "tradeIn": {"required": False, "anyCondition": None,
                    "generationTiers": []},
        "startDate": None, "endDate": None, "endDateUndetermined": False,
        "followUp": None, "crm": None, "lineCharge": None,
        "eligibilityNotes": list(notes),
        "source": {"type": "public_terms", "url": url,
                   "label": f"{carrier} public terms/offers page"},
        "observedDate": observed, "confidence": confidence,
        "rawText": None, "evidence": None,
        "unknownFields": ["followUp", "crm", "lineCharge",
                          "planTiers(not_applicable-etc)"],
        "legacy": {"promotionId": rid, "etcKind": (legacy or {}).get("etcKind"),
                   "tierStatus": {t: "not_applicable"
                                  for t in ("high", "mid", "low")},
                   **(legacy or {})},
    }


def _fetch(get_text, url):
    try:
        return _plain(get_text(url))
    except Exception:
        return ""


# ---------------------------------------------------------------- Verizon

_VERIZON_PAGES = [
    # (kind, url, [(regex, field)], title, actions)
    ("activation_fee", "https://www.verizon.com/support/important-plan-information/",
     [(r"Activation/Upgrade Fee: \$(\d+(?:\.\d+)?) per line", "fee")],
     "Activation/Upgrade fee (one-time, per line)", ("NEW", "AAL", "UPG")),
    ("switch_save", "https://www.verizon.com/support/switcher-discount-faqs/",
     [(r"Save \$(\d+(?:\.\d+)?)/month for every line", "monthly")],
     "Switch & Save discount", ("NEW_PORT",)),
    ("bring_a_number", "https://www.verizon.com/support/bring-a-number-discount-faqs/",
     [(r"Save \$(\d+(?:\.\d+)?)/month for every line", "monthly")],
     "Bring a Number discount", ("NEW_PORT",)),
    ("autopay", "https://www.verizon.com/support/auto-pay-faqs/",
     [(r"Up to \$(\d+(?:\.\d+)?) monthly per-line discount", "monthly")],
     "AutoPay discount (per line)", ("UNKNOWN",)),
    ("mobile_home", "https://www.verizon.com/support/mobile-home-discount-legal/",
     [(r"\$(\d+(?:\.\d+)?)/month off the qualifying Internet plan", "monthly"),
      (r"Perk Credit \(up to \$(\d+(?:\.\d+)?)/month\)", "perk")],
     "Mobile + Home discount", ("UNKNOWN",)),
    ("accessory_bundle", "https://www.verizon.com/accessories/",
     [(r"Pick 3 and save (\d+)%", "pct3"),
      (r"Mix and match 5[^.]{0,40}save (\d+)%", "pct5")],
     "Accessory bundle discount", ("UNKNOWN",)),
    ("loyalty", "https://www.verizon.com/loyalty/",
     [(r"(\d+(?:\.\d+)?)% cash back", "pct")],
     "Verizon Loyalty (Verizon Dollars)", ("UNKNOWN",)),
]
_VERIZON_GROUP_PAGES = [
    ("student", "https://www.verizon.com/support/college-students-discount-faqs/"),
]


def verizon_public_records(get_text, observed: str) -> list[dict]:
    records = []
    for kind, url, patterns, title, actions in _VERIZON_PAGES:
        text = _fetch(get_text, url)
        if not text:
            continue
        values = {}
        for pattern, field in patterns:
            match = re.search(pattern, text, re.I)
            if match:
                values[field] = float(match.group(1))
        if not values:
            continue  # parse failure: omit, never reuse a stale amount
        notes = [f"parsed live from {url}: {values}"]
        if kind == "activation_fee":
            notes.append("one-time fee, not monthly lineCharge; waived for "
                         "Verizon Loyalty members per support page")
        if kind in ("switch_save", "bring_a_number"):
            notes.append("Simplicity; only one switch-type discount per line")
        if kind == "accessory_bundle":
            notes.append("seasonal; tracked via observedPeriod")
        records.append(_record(
            rid=f"verizon-etc-{kind}", carrier="Verizon", title=title,
            url=url, observed=observed,
            monthly=values.get("monthly"), actions=actions, notes=notes,
            legacy={"etcKind": kind, **values,
                    **({"activationFee": values["fee"]}
                       if kind == "activation_fee" else {})}))
    for segment, url in _VERIZON_GROUP_PAGES:
        text = _fetch(get_text, url)
        simplicity = re.search(r"(\d+(?:\.\d+)?)%", text)
        unlimited = re.search(
            r"\$(\d+(?:\.\d+)?) off \(for 1 line\) or \$(\d+(?:\.\d+)?)", text)
        if not text or not (simplicity or unlimited):
            continue
        legacy = {"etcKind": "group_discount", "segment": segment}
        if simplicity:
            legacy["simplicityPct"] = float(simplicity.group(1))
        if unlimited:
            legacy["unlimitedOneLine"] = float(unlimited.group(1))
            legacy["unlimitedMultiLine"] = float(unlimited.group(2))
        records.append(_record(
            rid=f"verizon-etc-group-{segment}", carrier="Verizon",
            title=f"Group discount ({segment})", url=url, observed=observed,
            notes=["public program; ID.me verification; one per account"],
            legacy=legacy))
    return records


# --------------------------------------------------------------- T-Mobile

_TMOBILE_OFFERS_URL = "https://www.t-mobile.com/offers"
_SEGMENT_PLAN_RE = re.compile(
    r"(T-Mix (?:Loaded|More|Standard|Saver)(?: w/ [A-Za-z0-9+& ]+?Savings)?)\s+"
    r"~*original price \$([\d,]+) /month~* sale price\s+\$([\d,]+) /mo\."
    r"(?:\s+for (\d+) phone lines?)?", re.I)


def parse_segment_plans(text: str) -> list[dict]:
    """Segment plan cards; only emitted when prices are actually present
    (JS-blank text fetch yields nothing -- never guess a price)."""
    out, seen = [], set()
    for name, orig, sale, lines in _SEGMENT_PLAN_RE.findall(text or ""):
        name = re.sub(r"\s+", " ", name).strip()
        key = (name.lower(), lines, sale)
        if key in seen:
            continue
        seen.add(key)
        out.append({"plan": name, "lines": int(lines) if lines else None,
                    "originalMonthly": float(orig.replace(",", "")),
                    "saleMonthly": float(sale.replace(",", ""))})
    return out


def tmobile_etc_records(text: str, observed: str,
                        url: str = _TMOBILE_OFFERS_URL) -> list[dict]:
    """ETC records parsed from /offers card text (amounts live-parsed).

    Internet-bundle amount is whatever the page currently states
    ($15/mo verified 2026-12-19; an older $20 newsroom variant is
    superseded) -- the parser takes the page value, not a constant.
    """
    text = _plain(text)
    if not text:
        return []
    specs = [
        ("bogo_watch", r"\$([\d,]+) off any (?:Apple )?Watch[^.]{0,80}picking up another",
         "BOGO watch credit", ("AAL",), "credit"),
        ("switch_payoff", r"up to \$([\d,]+)/line to pay off",
         "Switch payoff (per line)", ("NEW_PORT",), "credit"),
        ("byod_saver", r"\$([\d,]+) back over (\d+) months",
         "BYOD Saver plan credit", ("NEW_PORT",), "credit_term"),
        ("internet_bundle",
         r"save \$(\d+(?:\.\d+)?)/month (?:when you bundle|bundled)[^.]{0,60}(?:home internet|phone plan)",
         "Home Internet bundle discount", ("AAL",), "monthly"),
        ("multiline_bogo",
         r"(?:add|activate) 4 (?:new )?lines[^.]{0,120}bring at least one number",
         "Multi-line BOGO (4 lines)", ("NEW_PORT",), "presence"),
        ("accessory", r"buy (\d+) or more [^.]{0,40}accessories and save (\d+)%",
         "Accessory bundle discount", ("UNKNOWN",), "pct"),
    ]
    records = []
    for kind, pattern, title, actions, mode in specs:
        match = re.search(pattern, text, re.I)
        if not match:
            continue
        credit = monthly = term = None
        legacy = {"etcKind": kind}
        if mode == "credit":
            credit = float(match.group(1).replace(",", ""))
        elif mode == "credit_term":
            credit = float(match.group(1).replace(",", ""))
            term = int(match.group(2))
        elif mode == "monthly":
            monthly = float(match.group(1))
        elif mode == "pct":
            legacy["minItems"] = int(match.group(1))
            legacy["pct"] = float(match.group(2))
        records.append(_record(
            rid=f"tmobile-etc-{kind}", carrier="T-Mobile", title=title,
            url=url, observed=observed, credit=credit, monthly=monthly,
            term=term, actions=actions,
            notes=[f"parsed live from {url} card text; full terms in modal"],
            legacy=legacy))
    for plan in parse_segment_plans(text):
        records.append(_record(
            rid="tmobile-etc-segment-" + re.sub(
                r"[^a-z0-9]+", "-", plan["plan"].lower()).strip("-")
            + (f"-{plan['lines']}line" if plan["lines"] else ""),
            carrier="T-Mobile", title=f"Segment plan: {plan['plan']}",
            url=url, observed=observed, monthly=plan["saleMonthly"],
            notes=["segment plan price as rendered on page"],
            legacy={"etcKind": "segment_plan", **plan}))
    return records


# ------------------------------------------------------------------- AT&T

_ATT_PAGES = [
    ("switch", "https://www.att.com/wireless/switch-and-save/",
     [(r"up to \$([\d,]+)(?:/line| per line)?", "credit")],
     "Switch/port-in reward card", ("NEW_PORT",)),
    ("online_new_line", "https://www.att.com/deals/",
     [(r"\$([\d,]+) off[^.]{0,60}(?:online|new line)", "credit")],
     "Online/call new-line credit", ("NEW",)),
    ("appreciation", "https://www.att.com/offers/discount-program/appreciation/",
     [(r"(\d+)% off[^.]{0,40}Premium", "premiumPct"),
      (r"(\d+)% off[^.]{0,40}Extra", "extraPct"),
      (r"(\d+)% off[^.]{0,40}Value", "valuePct")],
     "Appreciation discount (military/teachers/responders)", ("UNKNOWN",)),
    ("bundle", "https://www.att.com/bundles/",
     [(r"save up to \$([\d,]+)(?:/yr| per year| a year)", "annualCredit"),
      (r"\$(\d+(?:\.\d+)?)/mo[^.]{0,40}(?:fiber|internet|bundle)", "monthly")],
     "Wireless + fiber bundle", ("UNKNOWN",)),
    ("byod", "https://www.att.com/wireless/byod/",
     [(r"\$(\d+(?:\.\d+)?)/mo\.?[^.]{0,30}(?:credit|off)[^.]{0,30}\b(\d+) (?:months|mos)", "byod")],
     "BYOD credit", ("BYOD_PLUS",)),
    ("fees", "https://www.att.com/legal/terms.otherWirelessFeeSchedule.html",
     [(r"Activation[^$]{0,40}\$(\d+(?:\.\d+)?)", "activationFee"),
      (r"Administrative[^$]{0,80}\$(\d+(?:\.\d+)?)", "adminRegulatoryMonthly")],
     "Activation/upgrade + admin/regulatory fees", ("NEW", "AAL", "UPG")),
    ("autopay", "https://www.att.com/plans/unlimited-data-plans/",
     [(r"AutoPay[^$]{0,60}\$(\d+(?:\.\d+)?)/mo", "monthly")],
     "AutoPay/paperless discount", ("UNKNOWN",)),
]


def att_etc_records(get_text, observed: str) -> list[dict]:
    """ETC records from public att.com terms pages. ``get_text`` must be
    the budget/robots-aware fetcher from att_collector; failures omit."""
    records = []
    for kind, url, patterns, title, actions in _ATT_PAGES:
        text = _fetch(get_text, url)
        if not text:
            continue
        values, credit, monthly, term = {}, None, None, None
        for pattern, field in patterns:
            match = re.search(pattern, text, re.I)
            if not match:
                continue
            if field == "byod":
                monthly, term = float(match.group(1)), int(match.group(2))
                values["monthlyCredit"] = monthly
            elif field == "credit":
                credit = float(match.group(1).replace(",", ""))
            elif field == "monthly":
                monthly = float(match.group(1))
            else:
                values[field] = float(match.group(1).replace(",", ""))
        if credit is None and monthly is None and not values:
            continue
        notes = [f"parsed live from {url}"]
        if kind == "fees":
            notes.append("activation is one-time; admin/regulatory is a "
                         "monthly fee, not plan lineCharge")
        if kind == "bundle":
            notes.append("record both wordings when page states annual and "
                         "monthly variants")
        records.append(_record(
            rid=f"att-etc-{kind}", carrier="AT&T", title=title, url=url,
            observed=observed, credit=credit, monthly=monthly, term=term,
            actions=actions, notes=notes,
            legacy={"etcKind": kind, **values}))
    return records
