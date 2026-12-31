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


def _fill(record: dict, offer: dict) -> None:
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
        changed = changed or None in old
    if changed:
        record["eligibilityNotes"] = [n for n in record.get("eligibilityNotes") or []
                                      if "older-generation amount not published" not in n] + [
            f"일부 요금제·반납 금액 출처: {LABEL}"]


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
        "endDate": None, "eligibilityNotes": ["Apple 스토어 구매 기준"],
        "source": {"type": "public_terms", "url": URL, "label": LABEL},
        "observedDate": date, "rawText": None, "evidence": None, "unknownFields": [],
        "legacy": {"offerId": rid, "promotionId": rid, "tierStatus": {}},
    })
    for derived in ("observedPeriod", "matchedPlans", "planEconomics"):
        record.pop(derived, None)
    _set_tiers(record, rows[0], retail)
    return record


def apply(records: list[dict], carrier: str, offers: list[dict], date: str) -> dict:
    """Fill or append in place; returns counts for the log."""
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
        if agreeing:
            stats["same"] += 1
        elif family:
            if carrier == "AT&T":
                offer = {**offer, "retail": full_price.get(offer["model"])}
            records.append(_separate((same_kind or family)[0], offer, date))
            stats["separate"] += 1
    return stats
