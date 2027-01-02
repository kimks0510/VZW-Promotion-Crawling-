"""What is still missing from today's collection, as GitHub step outputs.

The main run collects everything. Later runs ask only the sources that did not
deliver today, so a failed source gets more tries without repeating requests
to the ones that answered. A run started by a code change collects nothing: it
only works today's saved data over again.
"""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"
sys.path.insert(0, str(ROOT / "src"))

from vzw_promo_tracker.deep_promotions import verizon_due  # noqa: E402


def load(name: str) -> dict:
    try:
        return json.loads((DATA / name).read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def snapshot_ok(snapshot: dict, today: str) -> bool:
    return ((snapshot.get("meta") or {}).get("snapshotDate") == today
            and bool(snapshot.get("promotions")) and not snapshot.get("preservedBrands"))


def sections_ok(sections: list, today: str) -> bool:
    return bool(sections) and all(
        s.get("observedDate", today) == today and not s.get("stale") for s in sections)


def gaps(today: str) -> dict[str, bool]:
    canada = load("ca/canada.json")
    by_model: dict[str, list[dict]] = {}
    for rec in load("verizon-deep-promotions-by-model.json").get("promotions") or []:
        by_model.setdefault(rec["headlineModel"], []).append(rec)
    lookups = load("verizon-lookups.json")
    return {
        "att": not snapshot_ok(load("att-snapshot.json"), today),
        "tmobile": not snapshot_ok(load("tmobile-snapshot.json"), today),
        "manufacturer": not sections_ok(list(
            (load("manufacturer-direct.json").get("manufacturers") or {}).values()), today),
        "channels": not sections_ok(list(
            (load("channels.json").get("channels") or {}).values()), today),
        "plans": not (plans := load("plan-catalog.json").get("carriers") or {}) or any(
            entry.get("stale") or entry.get("checkedDate") != today for entry in plans.values()),
        "canada": canada.get("observedDate") != today or not sections_ok(
            [v for v in canada.values() if isinstance(v, dict) and "stale" in v], today),
        "verizon": not by_model or lookups.get("productPages") != today
        or bool(verizon_due(by_model, lookups, today)),
    }


def main() -> int:
    mode = sys.argv[1] if len(sys.argv) > 1 else "missing"  # all | missing | none
    found = gaps(datetime.now(timezone.utc).date().isoformat())
    missing = [name for name, gap in found.items() if gap]
    print("Missing today:", ", ".join(missing) or "nothing")
    todo = {name: mode == "all" or mode == "missing" and gap for name, gap in found.items()}
    stores = [n for n in ("manufacturer", "channels", "canada", "plans") if todo[n]]
    lines = [f"{name}={str(todo[name]).lower()}" for name in ("att", "tmobile", "verizon")]
    lines += [f"all={str(mode == 'all').lower()}", f"stores={' '.join(stores) or 'none'}",
              f"work={str(mode == 'none' or any(todo.values())).lower()}"]
    if os.environ.get("GITHUB_OUTPUT"):
        with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as out:
            out.write("\n".join(lines) + "\n")
    print("\n".join(lines))
    return 0


if __name__ == "__main__":
    sys.exit(main())
