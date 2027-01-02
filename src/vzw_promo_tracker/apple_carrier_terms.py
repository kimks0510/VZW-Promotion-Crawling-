"""Verizon and AT&T iPhone credits printed in full on Apple's carrier page.

https://www.apple.com/shop/buy-iphone/carrier-offers states, per plan and per
line type, amounts the carrier sites leave out (upgrade Mid/Low credits,
port-in deals, AT&T deals without a trade-in). Where Apple agrees with the
carrier's own record the blanks are filled; where it differs it stays a
separate record labelled as an Apple Store offer. Nothing is inferred.
"""
from __future__ import annotations

import re
from copy import deepcopy

URL = "https://www.apple.com/shop/buy-iphone/carrier-offers"
LABEL = "Apple 스토어 통신사 할인 약관"
# Best Buy's Verizon trade-in pages (iPhone 17, 18 Pro, Duo) print every plan
# and tier. Apple prints one Welcome upgrade amount, $300; Best Buy splits it
# into $300 and, for older phones, $150. Best Buy answers browsers only, so
# this was read by hand and is used only while Apple still prints $300.
RETAILER_LABEL = "Best Buy 버라이즌 반납 약관 (2027-01-01 확인)"
OLDER_WELCOME = {300.0: 150.0}
# Verizon's own list leaves out the Z Flip8. Best Buy's Verizon Z Series page
# gives it exactly the Z Fold8's trade-in amounts, plan by plan, so it is shown
# only while Verizon still lists the Fold8 at these amounts.
FLIP8_URL = ("https://www.bestbuy.com/site/clp-cell-phones/verizon-samsung-galaxy-z-series/"
             "pcmcat1784738050913.c?id=pcmcat1784738050913")
FLIP8_LABEL = "Best Buy 버라이즌 반납 약관 (2027-01-02 확인)"
FLIP8_RETAIL = 1199.99
FLIP8_ROWS = {"new": [[1200.0, 1200.0, 840.0], [600.0, 600.0, 420.0]],
              "upg": [[1020.0, 720.0, 420.0], [510.0, 360.0, 210.0]]}
PLANS = ("Ultimate", "Plus", "Welcome")
_ONE = r"iPhone (?:\d+\w*|Air|Duo)(?: Pro)?(?: Max)?"
_MODELS = rf"({_ONE}(?: or {_ONE})*)"
_HEAD = re.compile(r"(Verizon|AT&T|T-Mobile) iPhone[^:.]{0,110}?"
                   r"(Special Deal|No Trade-in Required Deal):")
_TRADE = re.compile(r"\$([\d,]+)(?: or \$([\d,]+))? credit \([^)]*\) with purchase of an "
                    + _MODELS)
_RESPECTIVE = re.compile(r"((?:\$[\d,]+(?:,? or |, )?)+) ?(?:\(respective(?:ly)?\) )?credit "
                         r"(?:\(respectively\) )?with purchase of an " + _MODELS)
_ATT = re.compile(rf"\(i\) ({_ONE}) \d+ ?[GT]B will get \$([\d,.]*\d) in bill credits")
_PORT = ["AAL_PORT", "NEW_PORT"]
_NEW = ["AAL_PORT", "AAL_NON_PORT", "NEW_PORT", "NEW_NON_PORT"]


def _num(text: str) -> float:
    return float(text.replace(",", ""))


def parse(text: str) -> list[dict]:
    """[{carrier, model, category, lines, rows}]; rows = [High, Mid, Low] per
    trade-in group, best group first."""
    text = re.sub(r"\s+", " ", text)
    heads = list(_HEAD.finditer(text))
    offers: dict[tuple, list] = {}
    for head, following in zip(heads, heads[1:] + [None]):
        body = text[head.end():following.start() if following else len(text)]
        carrier, kind = head.groups()
        if carrier == "AT&T":
            for chunk, lines in ((r"Customers upgrading(.*?)(?=Customers activating|$)", ["UPG"]),
                                 (r"Customers activating a new line(.*)", ["NEW_NON_PORT"])):
                found = re.search(chunk, body)
                deal = found and _ATT.search(found.group(1))
                if deal:
                    offers[("AT&T", deal.group(1), "EIP", tuple(lines))] = [
                        [_num(deal.group(2))] * 3]
        elif carrier == "Verizon" and kind == "Special Deal":
            existing, _, new = body.partition("New or Add-a-Line customers:")
            for part, lines in ((existing, ["UPG"]), (new, _NEW)):
                pieces = re.split(r"Customers on an Unlimited (\w+) plan", part)
                for plan, chunk in zip(pieces[1::2], pieces[2::2]):
                    if plan not in PLANS:
                        continue
                    for best, other, models in _TRADE.findall(chunk):
                        for model in models.split(" or "):
                            rows = offers.setdefault(
                                ("Verizon", model, "T/I", tuple(lines)),
                                [[None] * 3, [None] * 3])
                            rows[0][PLANS.index(plan)] = _num(best)
                            if other:
                                rows[1][PLANS.index(plan)] = _num(other)
        elif carrier == "Verizon":
            named = [p for p in PLANS if f"Unlimited {p} plan" in body]
            lines = _PORT if "porting in a phone number" in body else _NEW
            for amounts, models in _RESPECTIVE.findall(body):
                values = [_num(v) for v in re.findall(r"\$([\d,]*\d)", amounts)]
                if named != list(PLANS) or len(values) not in (1, 3):
                    continue
                for model in models.split(" or "):
                    offers[("Verizon", model, "EIP", tuple(lines))] = [
                        values * 3 if len(values) == 1 else values]
    return [{"carrier": c, "model": m, "category": cat, "lines": list(lines),
             "rows": [r for r in rows if any(v is not None for v in r)]}
            for (c, m, cat, lines), rows in offers.items()]


def _credits(record: dict) -> list:
    by_label = {t["label"]: t.get("credit") for t in record.get("planTiers") or []}
    return [by_label.get(label) for label in ("High", "Mid", "Low")]


def _set_tiers(record: dict, credits: list, retail: float | None) -> None:
    status = record.setdefault("legacy", {}).setdefault("tierStatus", {})
    for tier in record["planTiers"]:
        i = ("High", "Mid", "Low").index(tier["label"])
        if credits[i] is None:
            continue
        tier["credit"] = credits[i]
        tier["monthly"] = (None if retail is None else
                           round(max(0, retail - credits[i]) / record["termMonths"], 2))
        status[tier["label"].lower()] = "filled"
        record["unknownFields"] = [f for f in record.get("unknownFields") or []
                                   if not f.startswith(f"planTiers.{tier['label'].lower()}")]


def _forget(record: dict) -> None:
    """Blank what an earlier run took from these terms (it comes back with the
    carried amounts), so that today's page is read afresh."""
    legacy = record.get("legacy") or {}
    groups = (record.get("tradeIn") or {}).get("generationTiers") or []
    for i, label in enumerate(("High", "Mid", "Low")):
        if label in (legacy.get("termsTiers") or []):
            record["planTiers"][i].update(credit=None, monthly=None)
            if groups:
                groups[0]["amountsByPlanTier"][i] = None
    legacy.pop("termsTiers", None)
    legacy.pop("estimatedFrom", None)


def _mark(record: dict, credits: list, note: str) -> None:
    labels = [x for x, v in zip(("High", "Mid", "Low"), credits) if v is not None]
    if labels:
        record.setdefault("legacy", {})["termsTiers"] = labels
    record["eligibilityNotes"] = [n for n in record.get("eligibilityNotes") or []
                                  if n != note] + [note]


def _fill_plans(record: dict, credits: list, note: str) -> bool:
    """Lower-plan amounts for the plans this record leaves blank."""
    blanks = [new if old is None else None
              for old, new in zip(_credits(record), credits)]
    if all(v is None for v in blanks):
        return False
    _set_tiers(record, blanks, record.get("retail"))
    groups = (record.get("tradeIn") or {}).get("generationTiers") or []
    if groups:
        groups[0]["amountsByPlanTier"] = _credits(record)
    _mark(record, blanks, note)
    return True


def _confirm(record: dict, rows: list[list]) -> None:
    """Amounts carried from an earlier day that Apple's page states today are
    today's amounts: drop the earlier date. Anything Apple does not state, or
    states differently, keeps it."""
    groups = (record.get("tradeIn") or {}).get("generationTiers") or []
    held = [_credits(record)[1:]] + [g.get("amountsByPlanTier") or [None] for g in groups[1:]]
    stated = [rows[0][1:], *rows[1:]] if rows else []
    if len(stated) >= len(held) and all(
            a is not None and b is not None and abs(a - b) <= 2
            for have, said in zip(held, stated) for a, b in zip(have, said)):
        record.pop("carriedFrom", None)


def _older_only(record: dict) -> bool:
    """The offer's trade-in list is the older phones, so it pays Tier2 amounts."""
    groups = (record.get("tradeIn") or {}).get("generationTiers") or []
    devices = groups[0].get("eligibleDevices") if groups else None
    return bool(devices) and "Apple iPhone 12" in devices and "Apple iPhone 16" not in devices


def _fill_siblings(records: list[dict], offers: list[dict]) -> int:
    """Upgrade trade-in offers that Verizon limits to Ultimate: what the lower
    plans get for the same phone. Apple's terms first, then a phone in the same
    promotion, then one in the same campaign (marked as an estimate)."""
    upgrades = [r for r in records if r.get("category") == "T/I"
                and r.get("lineActions") == ["UPG"] and "Pre-Owned" not in r["headlineModel"]
                and len(r.get("planTiers") or []) == 3]
    stated = {o["model"]: o["rows"][0] for o in offers
              if o["carrier"] == "Verizon" and o["category"] == "T/I" and o["lines"] == ["UPG"]}

    def legacy(record, key):
        return (record.get("legacy") or {}).get(key)

    filled = 0
    for source in ("terms", "promotionId", "campaignIds"):
        for record in upgrades:
            if None not in _credits(record)[1:] or not legacy(record, "campaignIds"):
                continue
            if source == "terms":
                row = stated.get(record["headlineModel"].removeprefix("Apple "))
                note = f"Mid·Low 크레딧 출처: {LABEL}"
            else:
                twin = next((r for r in upgrades if r is not record
                             and legacy(r, source) == legacy(record, source)
                             and None not in _credits(r)
                             # A cheap phone's lower plans are cut to its price.
                             and (source == "promotionId" or _credits(r)[1] < _credits(r)[0])
                             and not legacy(r, "estimatedFrom")
                             and _older_only(r) == _older_only(record)), None)
                row = twin and _credits(twin)
                name = twin and twin["headlineModel"].split(" ", 1)[-1]
                note = (f"Mid·Low 크레딧 출처: {LABEL} (같은 프로모션인 {name})"
                        if source == "promotionId" else
                        f"Mid·Low 크레딧은 같은 캠페인의 {name} 금액으로 추정")
            if not row or None in row[1:] or max(row[1:]) > record["headlineCredit"]:
                continue
            if _fill_plans(record, [None, *row[1:]], note):
                if source == "terms" or source == "promotionId" and not twin.get("carriedFrom"):
                    _confirm(record, [row])
                if source == "campaignIds":
                    record["legacy"]["estimatedFrom"] = name
                filled += 1
    return filled


def _fill(record: dict, offer: dict) -> None:
    if _older_only(record) and len(offer["rows"]) > 1:
        # One list, the older phones: Apple's second amount, not its first.
        for tier in record["planTiers"][1:]:
            tier.update(credit=None, monthly=None)
        record["tradeIn"]["generationTiers"] = record["tradeIn"]["generationTiers"][:1]
        _fill_plans(record, [None, *offer["rows"][1][1:]],
                    f"일부 요금제·반납 금액 출처: {LABEL}, {RETAILER_LABEL}")
        return
    ours = _credits(record)
    blanks = [new if old is None else None for old, new in zip(ours, offer["rows"][0])]
    groups = (record.get("tradeIn") or {}).get("generationTiers") or []
    older = offer["rows"][1] if len(offer["rows"]) > 1 else None
    changed = any(v is not None for v in blanks)
    _set_tiers(record, blanks, record.get("retail"))
    if groups and changed:
        old = groups[0].get("amountsByPlanTier") or [None] * 3
        groups[0]["amountsByPlanTier"] = [b if a is None else a for a, b in zip(old, blanks)]
    if len(groups) == 1 and older:
        groups.append({"label": "Tier2", "generationRule": "older generation (lower credit)",
                       "eligibleDevices": [], "devicesText": None,
                       "amountsByPlanTier": older, "amountUnit": "credit_total"})
        record["unknownFields"] = [f for f in record.get("unknownFields") or []
                                   if "olderUpg" not in f]
        changed = True
    elif len(groups) == 2 and older:
        old = groups[1].get("amountsByPlanTier") or [None] * 3
        groups[1]["amountsByPlanTier"] = [b if a is None else a for a, b in zip(old, older)]
        record["unknownFields"] = [f for f in record.get("unknownFields") or []
                                   if "olderUpg" not in f]
        changed = changed or None in old
    if changed:
        if any(v is not None for v in blanks):
            _mark(record, blanks, f"일부 요금제·반납 금액 출처: {LABEL}")
        record["eligibilityNotes"] = [n for n in record.get("eligibilityNotes") or []
                                      if "older-generation amount not published" not in n
                                      and not n.startswith("일부 요금제·반납 금액 출처")] + [
            f"일부 요금제·반납 금액 출처: {LABEL}"
            + (f", {RETAILER_LABEL}" if offer.get("retailer") else "")]


def _separate(template: dict, offer: dict, date: str) -> dict:
    rows, best = offer["rows"], max(v for v in offer["rows"][0] if v is not None)
    # AT&T's new-line credit equals the phone's Apple price ("Max bill credits
    # will not exceed the cost of the device"), given by the caller as retail.
    retail = offer.get("retail") or template.get("retail")
    flow = "upg" if offer["lines"] == ["UPG"] else "port" if offer["lines"] == _PORT else "new"
    rid = re.sub(r"[^a-z0-9]+", "-", f"apple-store {offer['carrier']} {offer['model']} "
                 f"{offer['category']} {flow}".lower())
    record = deepcopy(template)
    for tier in record["planTiers"]:
        tier.update(credit=None, monthly=None)
        tier.pop("picksShort", None)
    record.update({
        "id": rid, "category": offer["category"], "title": "Apple 스토어 구매",
        "lineActions": offer["lines"], "lineActionRaw": None,
        "headlineCredit": best, "retail": retail,
        "headlineMonthly": (None if retail is None else
                            round(max(0, retail - best) / record["termMonths"], 2)),
        "tradeIn": {"required": offer["category"] == "T/I", "anyCondition": None,
                    "generationTiers": [
                        {"label": f"Tier{n}", "eligibleDevices": [], "devicesText": None,
                         "generationRule": ("newer generation (full credit)" if n == 1
                                            else "older generation (lower credit)"),
                         "amountsByPlanTier": row, "amountUnit": "credit_total"}
                        for n, row in enumerate(rows, 1)] if offer["category"] == "T/I" else []},
        "endDate": None, "eligibilityNotes": ["Apple 스토어 구매 기준"] + (
            [f"Welcome Tier2 출처: {RETAILER_LABEL}"] if offer.get("retailer") else []),
        "source": {"type": "public_terms", "url": URL, "label": LABEL},
        "observedDate": date, "rawText": None, "evidence": None, "unknownFields": [],
        "legacy": {"offerId": rid, "promotionId": rid, "tierStatus": {}},
    })
    for derived in ("observedPeriod", "matchedPlans", "planEconomics"):
        record.pop(derived, None)
    _set_tiers(record, rows[0], retail)
    return record


def add_flip8(records: list[dict], date: str) -> int:
    """Verizon Z Flip8 trade-in offers, copied from the live Z Fold8 ones."""
    if any("Flip8" in str(r.get("headlineModel")) for r in records):
        return 0
    added = 0
    for flow, rows in FLIP8_ROWS.items():
        lines = ["UPG"] if flow == "upg" else _NEW
        twin = next((r for r in records if r.get("headlineModel") == "Galaxy Z Fold8"
                     and r.get("category") == "T/I" and set(r["lineActions"]) == set(lines)
                     and [g.get("amountsByPlanTier") for g in
                          r["tradeIn"].get("generationTiers") or []] == rows), None)
        if not twin:
            continue
        record = _separate(twin, {"carrier": "Verizon", "model": "Galaxy Z Flip8",
                                  "category": "T/I", "lines": lines, "rows": rows,
                                  "retail": FLIP8_RETAIL}, date)
        rid = f"bestbuy-verizon-galaxy-z-flip8-t-i-{flow}"
        record.update({
            "id": rid, "title": "Best Buy 버라이즌 약관", "queryModels": ["Galaxy Z Flip8"],
            "headlineModel": "Galaxy Z Flip8", "benefitModel": "Galaxy Z Flip8",
            "tradeIn": deepcopy(twin["tradeIn"]),
            "eligibilityNotes": [f"금액 출처: {FLIP8_LABEL}"],
            "source": {"type": "public_terms", "url": FLIP8_URL, "label": FLIP8_LABEL},
            "legacy": {"offerId": rid, "promotionId": rid, "tierStatus": {}}})
        record.pop("carriedFrom", None)
        _set_tiers(record, rows[0], FLIP8_RETAIL)
        records.append(record)
        added += 1
    return added


def apply(records: list[dict], carrier: str, offers: list[dict], date: str) -> dict:
    """Fill or append in place; returns counts for the log."""
    if carrier == "Verizon" and any(o["carrier"] == carrier for o in offers):
        for record in records:
            _forget(record)
    for offer in offers:
        rows = offer["rows"]
        if offer["carrier"] == "Verizon" and offer["lines"] == ["UPG"] and len(rows) == 2 \
                and rows[1][2] is None and rows[0][2] in OLDER_WELCOME:
            rows[1][2] = OLDER_WELCOME[rows[0][2]]
            offer["retailer"] = True
    stats = {"same": 0, "separate": 0}
    full_price = {o["model"]: o["rows"][0][0] for o in offers
                  if o["carrier"] == "AT&T" and o["lines"] == ["NEW_NON_PORT"]}
    for offer in offers:
        if offer["carrier"] != carrier or not offer["rows"]:
            continue
        family = [r for r in records if r.get("category") in ("EIP", "T/I")
                  and str(r.get("headlineModel")).removeprefix("Apple ") == offer["model"]
                  and r.get("termMonths")
                  and [t.get("label") for t in r.get("planTiers") or []] == ["High", "Mid", "Low"]]
        same_kind = [r for r in family if r["category"] == offer["category"]
                     and set(offer["lines"]) <= set(r["lineActions"])]
        # $2: carriers round the phone price up a dollar over Apple's.
        agreeing = [r for r in same_kind if all(
            a is None or b is None or abs(a - b) <= 2
            for a, b in zip(_credits(r), offer["rows"][0]))]
        for record in agreeing:
            _fill(record, offer)
            if set(record["lineActions"]) == set(offer["lines"]):
                _confirm(record, offer["rows"][1:] if _older_only(record) else offer["rows"])
        if agreeing:
            stats["same"] += 1
        elif family:
            if carrier == "AT&T":
                offer = {**offer, "retail": full_price.get(offer["model"])}
            records.append(_separate((same_kind or family)[0], offer, date))
            stats["separate"] += 1
    if carrier == "Verizon":
        stats["siblings"] = _fill_siblings(records, offers)
    return stats
