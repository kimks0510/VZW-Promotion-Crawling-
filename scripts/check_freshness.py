"""Notice a source that stopped without failing.

Verizon's card list kept its September values for three months while every run
said "success" and the date moved on. So two things are checked per source:
the day it was last read, and the last day its contents differed.
Writes freshness.json for the dashboard and the daily report, and exits 1 when
a source has stopped, so GitHub mails the repository owner.
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date, datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "public" / "data"
OUT = ROOT / "public" / "downloads" / "deep-promotions" / "freshness.json"
UNREAD_DAYS = 2
# Carriers move weekly; small channels can rightly keep one offer for weeks.
UNCHANGED_DAYS = {"Verizon": 7, "Verizon 카드": 7, "AT&T": 7, "T-Mobile": 7}
UNCHANGED_DEFAULT = 21
NOT_CONTENT = re.compile(
    r"date|seen|period|checked|generated|carried|note|evidence|screenshot|"
    r"image|capture|hash|stale|history|status|unknown|confidence|url|source", re.I)


def content(value):
    if isinstance(value, dict):
        return {k: content(v) for k, v in sorted(value.items()) if not NOT_CONTENT.search(k)}
    if isinstance(value, list):
        return sorted((content(v) for v in value),
                      key=lambda v: json.dumps(v, sort_keys=True, ensure_ascii=False))
    return value


def fingerprint(value) -> str:
    return hashlib.sha1(json.dumps(content(value), sort_keys=True, ensure_ascii=False)
                        .encode("utf-8")).hexdigest()[:16]


def sources(data: Path) -> dict[str, tuple[str | None, object]]:
    def load(name):
        try:
            return json.loads((data / name).read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return {}

    found = {}
    for name, file in (("Verizon", "verizon-deep-promotions.json"),
                       ("Verizon 카드", "snapshot.json"),
                       ("AT&T", "att-snapshot.json"), ("T-Mobile", "tmobile-snapshot.json")):
        payload = load(file)
        found[name] = ((payload.get("meta") or {}).get("snapshotDate"), payload.get("promotions"))
    for group, file, suffix in (("channels", "channels.json", ""),
                                ("manufacturers", "manufacturer-direct.json", ".com")):
        for name, section in (load(file).get(group) or {}).items():
            found[name + suffix] = (section.get("observedDate"), section)
    for name, section in load("ca/canada.json").items():
        if isinstance(section, dict) and "stale" in section:
            found[f"캐나다 {name}"] = (section.get("observedDate"), section)
    return found


def check(found: dict, previous: dict, today: str) -> dict:
    result = {}
    for name, (read, payload) in found.items():
        mark = fingerprint(payload)
        old = previous.get(name) or {}
        changed = old["changedDate"] if old.get("fingerprint") == mark else read or today
        age = lambda d: (date.fromisoformat(today) - date.fromisoformat(d)).days
        unread = age(read) if read else None
        # Counted to the last read day: an unread source is reported as unread.
        unchanged = max(0, age(changed) - (unread or 0))
        problem = ("unread" if unread is None or unread >= UNREAD_DAYS else
                   "unchanged" if unchanged >= UNCHANGED_DAYS.get(name, UNCHANGED_DEFAULT)
                   else None)
        result[name] = {"readDate": read, "changedDate": changed, "fingerprint": mark,
                        "unchangedDays": unchanged, "problem": problem}
    return result


def main() -> int:
    today = datetime.now(timezone.utc).date().isoformat()
    try:
        previous = json.loads(OUT.read_text(encoding="utf-8")).get("sources") or {}
    except (OSError, json.JSONDecodeError):
        previous = {}
    result = check(sources(DATA), previous, today)
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps({"checkedDate": today, "sources": result},
                              ensure_ascii=False, indent=1), encoding="utf-8")
    stopped = {n: r for n, r in result.items() if r["problem"]}
    for name, row in stopped.items():
        print(f"::error::{name}: {row['problem']} (read {row['readDate']}, "
              f"last change {row['changedDate']})")
    print(f"{len(result)} sources, {len(stopped)} stopped")
    return 1 if stopped else 0


if __name__ == "__main__":
    sys.exit(main())
