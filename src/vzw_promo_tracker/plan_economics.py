"""Holistic plan economics: plan price x device credit structure.

For each offer tier: monthly plan price (1-line AutoPay basis from the
crawled plan catalog), device monthly after bill credits, total monthly
burden, total cost over the credit term, and vs the Low tier the plan
price delta paid over the term vs the extra credit gained (net delta).
Unknown plan price / device monthly / term stays null (미확인) -- never
estimated. Catalog: public/data/plan-catalog.json, maintained daily by
scripts/collect_plan_catalog.py.
"""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CATALOG_PATH = ROOT / "public" / "data" / "plan-catalog.json"
MIRROR_PATH = (ROOT / "public" / "downloads" / "deep-promotions"
               / "plan-catalog.json")


def load_catalog(path=None):
    for p in ([Path(path)] if path else [CATALOG_PATH, MIRROR_PATH]):
        if p.exists():
            try:
                return json.loads(p.read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
    return {"meta": {}, "carriers": {}, "changes": []}


def plan_by_name(catalog, carrier, name):
    plans = (catalog.get("carriers", {}).get(carrier, {}) or {}).get("plans", [])
    target = (name or "").lower().replace("at&t ", "").strip()
    for plan in plans:
        pname = plan["name"].lower().replace("at&t ", "")
        if target and (target == pname or target in pname or pname in target):
            return plan
    return None


def tier_economics(record, catalog, variant=None):
    """Per-tier economics rows for one deep record (list, H/M/L order).

    Bundle entities carry retail/credit per model in
    legacy.modelVariants (record retail is null); pass the model's
    variant so device monthly/MRC compute instead of staying null
    when every input is in fact collected.
    """
    carrier = record.get("carrier")
    term = record.get("termMonths")
    rows = []
    for tier in record.get("planTiers") or []:
        names = tier.get("planNames") or []
        plan = plan_by_name(catalog, carrier, names[0]) if names else None
        plan_price = plan.get("monthlyPrice") if plan else None
        device = tier.get("monthly")
        credit = tier.get("credit")
        tier_state = ((record.get("legacy") or {}).get("tierStatus") or {}
                      ).get((tier.get("label") or "").lower())
        if credit is None and variant is not None and tier_state not in (
                "ineligible", "not_applicable"):
            credit = variant.get("credit")
        if device is None and credit is not None and term:
            retail = (variant or {}).get("retail", record.get("retail"))
            if retail is not None:
                device = round(max(retail - credit, 0) / term, 2)
        total_monthly = (round(plan_price + device, 2)
                         if plan_price is not None and device is not None
                         else None)
        rows.append({
            "label": tier.get("label"),
            "planName": plan["name"] if plan else (names[0] if names else None),
            "planMonthly": plan_price,
            "deviceMonthly": device,
            "creditTotal": credit,
            "monthlyCredit": (round(credit / term, 2)
                              if credit is not None and term else None),
            "termMonths": term,
            "totalMonthly": total_monthly,
            "totalCostTerm": (round(total_monthly * term, 2)
                              if total_monthly is not None and term else None),
        })
    low = next((r for r in rows if r["label"] == "Low"), None)
    for row in rows:
        if low and row is not low and None not in (
                row["planMonthly"], low["planMonthly"],
                row["creditTotal"], low["creditTotal"], term):
            plan_delta_term = round((row["planMonthly"] - low["planMonthly"]) * term, 2)
            credit_gain = round(row["creditTotal"] - low["creditTotal"], 2)
            row["vsLow"] = {
                "planDeltaMonthly": round(row["planMonthly"] - low["planMonthly"], 2),
                "planDeltaTerm": plan_delta_term,
                "creditGain": credit_gain,
                # Positive = paying more over term than extra credit gained.
                "netDeltaTerm": round(plan_delta_term - credit_gain, 2),
            }
        else:
            row["vsLow"] = None
    return rows


def attach_plan_economics(records, catalog=None):
    catalog = catalog if catalog is not None else load_catalog()
    for rec in records:
        rows = tier_economics(rec, catalog)
        if rows:
            rec["planEconomics"] = rows
        variants = (rec.get("legacy") or {}).get("modelVariants") or []
        if variants and rec.get("planTiers"):
            rec["variantEconomics"] = {
                v["model"]: tier_economics(rec, catalog, variant=v)
                for v in variants if v.get("model")
            }
    return records
