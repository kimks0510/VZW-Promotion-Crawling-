"""Single plan taxonomy: current / legacy / segment / off-ladder.

Canonical principle: internal Verizon depth/consistency is the reference;
the same consistency extends to T-Mobile/AT&T without collapsing each
carrier's complex plan taxonomy. Literal plan names from terms are kept;
High/Mid/Low is a derived ladder, never a replacement for the name.
Verified live 2026-12-20 (see docs/deep-promotions.md sources).
"""
import re

# Verizon planId -> catalog entry. Names only where verified; variant
# distinction is preserved by planId even when the variant name is not
# publicly resolvable (never lump, never drop).
VERIZON_PLAN_CATALOG = {
    "74500": {"name": "Unlimited Ultimate", "tier": "High", "status": "current"},
    "69185": {"name": "Unlimited Ultimate (planId 69185, 변형 미확인)",
              "tier": "High", "status": "unresolved-variant"},
    "63217": {"name": "Unlimited Plus", "tier": "Mid", "status": "current"},
    "63215": {"name": "Unlimited Welcome", "tier": "Low", "status": "current"},
    **{pid: {"name": f"Simplicity Plan (planId {pid}, 변형 미확인)",
             "tier": None, "status": "off-ladder"}
       for pid in ("73293", "75730", "75731", "75769")},
}
VERIZON_PLAN_ID_TIER = {"69185": 1, "74500": 1, "63217": 2, "63215": 3}

# T-Mobile literal plan names in terms -> (tier, status). Legacy names
# stay legacy; they are never relabeled as current T-Mix.
TMOBILE_PLAN_NAMES = [
    (r"T-Mix Loaded w/ [A-Za-z0-9+& ]+?Savings", "High", "segment"),
    (r"T-Mix More w/ [A-Za-z0-9+& ]+?Savings", "Mid", "segment"),
    (r"T-Mix Standard w/ [A-Za-z0-9+& ]+?Savings", "Low", "segment"),
    (r"T-Mix Saver w/ [A-Za-z0-9+& ]+?Savings", None, "segment-off-ladder"),
    (r"T-Mix Loaded", "High", "current"),
    (r"T-Mix More", "Mid", "current"),
    (r"T-Mix Standard", "Low", "current"),
    (r"T-Mix Saver", None, "off-ladder"),
    (r"Experience Beyond", "High", "legacy"),
    (r"Experience More", "Mid", "legacy"),
    (r"Go5G Next", "High", "legacy"),
    (r"Go5G Plus", "Mid", "legacy"),
    (r"\bEssentials\b", "Low", "legacy"),
    (r"\bGo5G\b", "Low", "legacy"),
    (r"Watch Plan Plus 3\.0", None, "wearable"),
    (r"Watch Plan 3\.0", None, "wearable"),
    (r"Tablet Unlimited Plus 3\.0", None, "tablet"),
    (r"Tablet Unlimited 3\.0", None, "tablet"),
    (r"Tablet Essentials 3\.0", None, "tablet"),
]
_TMOBILE_RES = [(re.compile(p, re.I), tier, status)
                for p, tier, status in TMOBILE_PLAN_NAMES]


def tmobile_plans_in_text(text: str) -> list[dict]:
    """Literal T-Mobile plan names stated in terms, taxonomy-tagged."""
    out, seen, spans = [], set(), []
    for pattern, tier, status in _TMOBILE_RES:
        for m in pattern.finditer(text or ""):
            if any(m.start() < e and s < m.end() for s, e in spans):
                continue
            spans.append(m.span())
            name = re.sub(r"\s+", " ", m.group(0)).strip()
            if name.lower() in seen:
                continue
            seen.add(name.lower())
            out.append({"name": name, "tier": tier, "status": status,
                        "requirement": None, "planIds": []})
    return out


def verizon_plan_entry(plan_id: str) -> dict:
    entry = VERIZON_PLAN_CATALOG.get(str(plan_id))
    if entry:
        return {**entry, "requirement": None, "planIds": [str(plan_id)]}
    return {"name": f"미확인 요금제 (planId {plan_id}, 레거시 추정)",
            "tier": None, "status": "unmapped",
            "requirement": None, "planIds": [str(plan_id)]}
