"""Internal promotion-calendar import: CRM / follow-up / Line Charge.

CRM targeted offers, segment sizes, follow-up plans and Line Charge are
not public data -- no public page/API states them (verified 2026-12-19:
Verizon/T-Mobile public routes expose device/plan promos only; CRM is
account-targeted). Instead of leaving them permanently 미확인, drop an
internal calendar file at ``public/data/internal-calendar.csv`` (or
``.json``) and the deep collector merges it into the records.

Template: docs/internal-calendar-template.csv (synthetic example rows
only -- never commit real internal figures to a shared branch; the file
is read at collection time and merged output stays in the data files).

CSV columns (header row required, blank = leave unknown):
  carrier,model,category,lineAction,segmentLabel,targetSizeMillions,
  targetSizeRaw,lineCharge,followUpStartDate,followUpEndDate,
  followUpHigh,followUpMid,followUpLow,followUpNote,title,creditHigh,
  creditMid,creditLow,termMonths,note

Matching: carrier + model (headlineModel or any queryModel) +
category (+ lineAction when given). A row with category=CRM and no
matching public record creates a new CRM record (CRM offers have no
public counterpart). Other rows enrich the matching public records:
crm / followUp / lineCharge fill in and leave unknownFields.
JSON form: list of objects with the same keys.
"""
from __future__ import annotations

import csv
import io
import json
from pathlib import Path

COLUMNS = ["carrier", "model", "category", "lineAction", "segmentLabel",
           "targetSizeMillions", "targetSizeRaw", "lineCharge",
           "followUpStartDate", "followUpEndDate", "followUpHigh",
           "followUpMid", "followUpLow", "followUpNote", "title",
           "creditHigh", "creditMid", "creditLow", "termMonths", "note"]


def _num(value):
    if value in (None, ""):
        return None
    try:
        return float(str(value).replace(",", "").replace("$", ""))
    except ValueError:
        return None


def load_calendar(path: Path) -> list[dict]:
    text = path.read_text(encoding="utf-8-sig")
    if path.suffix.lower() == ".json":
        rows = json.loads(text)
        return rows if isinstance(rows, list) else rows.get("rows", [])
    return [dict(row) for row in csv.DictReader(io.StringIO(text))
            if any((v or "").strip() for v in row.values())]


def _crm_block(row: dict) -> dict | None:
    if not (row.get("segmentLabel") or row.get("targetSizeRaw")
            or _num(row.get("targetSizeMillions")) is not None):
        return None
    return {"segmentLabel": row.get("segmentLabel") or None,
            "targetSizeMillions": _num(row.get("targetSizeMillions")),
            "targetSizeRaw": row.get("targetSizeRaw") or None}


def _follow_up(row: dict) -> dict | None:
    amounts = [_num(row.get(k)) for k in
               ("followUpHigh", "followUpMid", "followUpLow")]
    if not (row.get("followUpStartDate") or row.get("followUpNote")
            or any(a is not None for a in amounts)):
        return None
    tiers = []
    for tier, (label, amount) in enumerate(
            zip(("High", "Mid", "Low"), amounts), start=1):
        tiers.append({"tier": tier, "label": label, "planNames": [],
                      "credit": amount, "monthly": None})
    return {"startDate": row.get("followUpStartDate") or None,
            "endDate": row.get("followUpEndDate") or None,
            "planTiers": tiers, "lineCharge": _num(row.get("lineCharge")),
            "description": row.get("followUpNote") or None,
            "note": row.get("note") or None}


def _apply(row: dict, record: dict) -> None:
    crm, follow = _crm_block(row), _follow_up(row)
    if crm:
        record["crm"] = crm
    if follow:
        record["followUp"] = follow
    if _num(row.get("lineCharge")) is not None:
        record["lineCharge"] = _num(row.get("lineCharge"))
    filled = {k for k, v in (("crm", crm), ("followUp", follow),
                             ("lineCharge", record.get("lineCharge")))
              if v is not None}
    record["unknownFields"] = [u for u in record.get("unknownFields") or []
                               if u not in filled]
    record.setdefault("eligibilityNotes", []).append(
        "CRM/follow-up/Line Charge merged from internal calendar import")


def _new_crm_record(row: dict, observed: str) -> dict:
    amounts = [_num(row.get(k)) for k in ("creditHigh", "creditMid", "creditLow")]
    tiers = [{"tier": i, "label": label, "planNames": [],
              "credit": amount, "monthly": None}
             for i, (label, amount) in enumerate(
                 zip(("High", "Mid", "Low"), amounts), start=1)]
    record = {
        "id": f"internal-{row.get('carrier', '').lower()}-"
              f"{(row.get('model') or 'crm').lower().replace(' ', '-')}-"
              f"{(row.get('segmentLabel') or 'crm').lower().replace(' ', '-')}",
        "carrier": row.get("carrier"), "brand": "미확인",
        "queryModels": [row["model"]] if row.get("model") else [],
        "headlineModel": row.get("model") or "미확인",
        "benefitModel": row.get("model"), "benefitType": "bill_credits",
        "category": row.get("category") or "CRM",
        "title": row.get("title") or None,
        "lineActions": [row["lineAction"]] if row.get("lineAction") else ["UNKNOWN"],
        "lineActionRaw": row.get("lineAction"),
        "planTiers": tiers,
        "headlineCredit": amounts[0], "headlineMonthly": None,
        "retail": None,
        "termMonths": int(_num(row.get("termMonths"))) if _num(row.get("termMonths")) else None,
        "tradeIn": {"required": False, "anyCondition": None,
                    "generationTiers": []},
        "startDate": None, "endDate": None, "endDateUndetermined": False,
        "followUp": None, "crm": None, "lineCharge": None,
        "eligibilityNotes": [row["note"]] if row.get("note") else [],
        "source": {"type": "internal_calendar", "url": None,
                   "label": "내부 프로모션 캘린더 import"},
        "observedDate": observed, "confidence": "High",
        "rawText": None, "evidence": None,
        "unknownFields": ["lineCharge", "followUp", "crm"],
        "legacy": {"promotionId": None, "internalCalendar": True},
    }
    _apply(row, record)
    return record


def merge_calendar(records: list[dict], rows: list[dict],
                   observed: str) -> dict:
    """Merge internal rows into public records; create CRM-only records."""
    stats = {"rows": len(rows), "enriched": 0, "created": 0, "unmatched": 0}
    for row in rows:
        carrier, model = row.get("carrier"), row.get("model")
        category, action = row.get("category"), row.get("lineAction")
        matches = [r for r in records
                   if r.get("carrier") == carrier
                   and (model in (r.get("queryModels") or [])
                        or r.get("headlineModel") == model)
                   and (not category or r.get("category") == category)
                   and (not action or action in (r.get("lineActions") or []))]
        if matches:
            for record in matches:
                _apply(row, record)
            stats["enriched"] += len(matches)
        elif category == "CRM":
            records.append(_new_crm_record(row, observed))
            stats["created"] += 1
        else:
            stats["unmatched"] += 1
    return stats
