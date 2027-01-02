"""Collect full-depth (NAx-schema) promotion records for all carriers.

Outputs (public/data/):
  verizon-deep-promotions.json          entity view (bundles grouped as 1)
  verizon-deep-promotions-by-model.json by-model view (model x promotion)
  tmobile-deep-promotions.json          from tmobile-snapshot.json
  att-deep-promotions.json              from att-snapshot.json (stale-dated
                                        while AT&T live collection is
                                        403-blocked; never shown as current)
  deep-promotions-status.json           counts / source status per carrier
  deep-promotions-history.json          observed periods (first/last seen
                                        per promotion entity, across runs;
                                        sites do not state periods)
Reports: public/reports/deep/<carrier>-<model>.md for flagship models.

Failure isolation (same pattern as the other collectors): a blocked or
failed source logs the failure, preserves the previous deep file instead
of overwriting it with empty data, and never kills the workflow job.
"""
import json
import os
import re
import shutil
import sys
from datetime import date as day
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from vzw_promo_tracker.deep_promotions import (  # noqa: E402
    VERIZON_GRID_URL, attach_observed_period, coverage, empty_history,
    attach_matched_plans, carry_verizon, enrich_verizon, envelope, fetch_json,
    add_tmobile_flip8, fill_tmobile_devices, fill_tmobile_picks,
    group_entities, legacy_records, normalize_trade_tiers, read_page_ladders,
    render_report, summarize, update_observed_history, utc_today,
    validate_envelope, verizon_records,
)
from vzw_promo_tracker import (  # noqa: E402
    apple_carrier_terms, internal_calendar, verizon_prospect,
)
from vzw_promo_tracker.plan_economics import attach_plan_economics  # noqa: E402

DATA = ROOT / "public" / "data"
REPORTS = ROOT / "public" / "reports" / "deep"
# The scheduled workflow's commit step already adds public/downloads/
# wholesale, but its explicit public/data list predates the deep files
# and the GitHub App cannot edit .github/workflows/* (403). Mirroring
# outputs here lets the existing workflow commit them (and lets the
# observed-period history persist across runs) with no workflow edit.
# Remove the mirror once the workflow diff in PR #3 is applied.
MIRROR = ROOT / "public" / "downloads" / "deep-promotions"
DEEP_FILES = [
    "verizon-deep-promotions.json",
    "verizon-deep-promotions-by-model.json",
    "tmobile-deep-promotions.json",
    "att-deep-promotions.json",
    "deep-promotions-status.json",
    "deep-promotions-history.json",
    "plan-catalog.json",
    "forward-programs.json",
]
FLAGSHIP_MODELS = {
    "Verizon": ["Galaxy S26 Ultra", "Galaxy S26+", "Galaxy S26",
                "Galaxy Z Fold8", "Galaxy Z Flip7",
                "Apple iPhone 18 Pro Max", "Apple iPhone 18 Pro"],
    "T-Mobile": ["Galaxy S26 Ultra", "Galaxy Z Fold8", "iPhone 18 Pro"],
}


def grade(records: list[dict]) -> None:
    """High: read that day. Medium: part of it is older or estimated. Low: the
    offer was not on the page that day."""
    for rec in records:
        legacy = rec.get("legacy") or {}
        older = rec.get("carriedFrom") and rec["carriedFrom"] != rec.get("observedDate")
        rec["confidence"] = ("Low" if rec.get("missingSince") else
                             "Medium" if older or legacy.get("estimatedFrom") else "High")


def write_envelope(path: Path, env: dict) -> bool:
    grade(env["promotions"])
    errors = validate_envelope(env)
    if errors:
        print(f"deep promotions validation FAILED for {path.name}: {errors[:5]}; "
              "keeping the previous file instead of overwriting it.")
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(env, ensure_ascii=False, indent=1), encoding="utf-8")
    return True


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower().replace("+", "-plus")).strip("-")


def write_reports(carrier: str, records: list[dict], date: str, label: str) -> list[str]:
    written = []
    for model in FLAGSHIP_MODELS.get(carrier, []):
        if not any(model in (r.get("queryModels") or []) for r in records):
            continue
        path = REPORTS / f"{slug(carrier)}-{slug(model)}.md"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(render_report(records, carrier, model, date, label),
                        encoding="utf-8")
        written.append(str(path.relative_to(ROOT)))
    return written


def keep_apple_offers(records: list[dict], previous: Path, date: str) -> int:
    """Apple-only offers of the last file, for up to three days without Apple's
    page: a page we could not read does not mean the offers ended."""
    old = json.loads(previous.read_text(encoding="utf-8")) if previous.exists() else {}
    kept = [r for r in old.get("promotions") or []
            if str(r.get("id")).startswith("apple-store-") and
            (day.fromisoformat(date) - day.fromisoformat(r["observedDate"])).days <= 3]
    records.extend(kept)
    return len(kept)


def apply_apple_terms(records: list[dict], carrier: str, date: str, previous: Path) -> None:
    """Failure-isolated: without Apple's page the last Apple offers stay."""
    global _apple_offers
    try:
        if _apple_offers is None:
            from collect_manufacturer import _text, fetch
            code, body = fetch(apple_carrier_terms.URL)
            _apple_offers = apple_carrier_terms.parse(_text(body))
            print(f"Apple carrier terms: HTTP {code}, {len(_apple_offers)} offers")
        print(f"Apple carrier terms {carrier}: "
              f"{apple_carrier_terms.apply(records, carrier, _apple_offers, date)}")
    except Exception as exc:
        print(f"Apple carrier terms {carrier} FAILED ({exc}); continuing.")
    if not any(o["carrier"] == carrier for o in _apple_offers or []):
        print(f"Apple carrier terms {carrier}: kept {keep_apple_offers(records, previous, date)}")


_apple_offers: list[dict] | None = None


def collect_verizon(date: str, status: dict, history: dict) -> None:
    code, payload, error = fetch_json(VERIZON_GRID_URL)
    if payload is None:
        print(f"Verizon deep collection FAILED ({error}); keeping previous "
              "verizon-deep-promotions*.json instead of overwriting it.")
        status["verizon"] = {"ok": False, "httpStatus": code, "error": error,
                             "preservedPrevious": True}
        return
    records, skipped = verizon_records(payload, date)
    # Prospect enrichment: Mid/Low ladders, generation tiers, UPG Mid,
    # BYOD+/port plan offer. Failure-isolated; Grid records stand alone.
    session = verizon_prospect.ProspectSession()
    lookups_path = DATA / "verizon-lookups.json"
    lookups = (json.loads(lookups_path.read_text(encoding="utf-8"))
               if lookups_path.exists() else {})
    # A run started by a code change only works the saved amounts over again.
    look_up = os.environ.get("VERIZON_LOOKUPS") != "0"
    enrich_stats = enrich_verizon(records, session, lookups, date) if look_up else {}
    previous_path = DATA / "verizon-deep-promotions-by-model.json"
    if previous_path.exists():
        enrich_stats["carried"] = carry_verizon(
            records, json.loads(previous_path.read_text(encoding="utf-8")))
    if look_up and lookups.get("productPages") != date:
        enrich_stats["productPages"] = read_page_ladders(records)
        if not enrich_stats["productPages"]["refused"]:
            lookups["productPages"] = date
    if look_up:
        lookups_path.write_text(json.dumps(lookups, ensure_ascii=False, indent=1),
                                encoding="utf-8")
    enrich_stats["refused"] = sorted(verizon_prospect.ProspectSession.refused)
    byod = verizon_prospect.byod_plan_offer(session, date)
    if byod:
        records.append(byod)
    # Public ETC/fee records (switch, group, autopay, Mobile+Home,
    # accessory, loyalty, activation fee): parsed live, each page
    # failure-isolated inside verizon_public_records.
    try:
        from vzw_promo_tracker.public_offers import verizon_public_records
        records.extend(verizon_public_records(session.get_text, date))
    except Exception as exc:
        print(f"Verizon public ETC records FAILED ({exc}); continuing.")
    status.setdefault("verizonEnrichment", enrich_stats)
    if not records:
        print("Verizon deep collection FAILED (0 records); keeping previous files.")
        status["verizon"] = {"ok": False, "httpStatus": code,
                             "error": "0 records", "preservedPrevious": True}
        return
    apply_apple_terms(records, "Verizon", date, previous_path)
    print(f"Verizon Z Flip8 from Best Buy terms: {apple_carrier_terms.add_flip8(records, date)}")
    # Observed period: fold today's successful run into history first,
    # then attach first/last-seen to both views and the reports.
    update_observed_history(history, "Verizon", records, date, collection_ok=True)
    merge_internal(records, date, status)
    attach_observed_period(records, history)
    attach_matched_plans(records)
    entities = group_entities(records)
    attach_matched_plans(entities)
    attach_plan_economics(records)
    attach_plan_economics(entities)
    normalize_trade_tiers(records)
    normalize_trade_tiers(entities)
    attach_observed_period(entities, history)
    label = "Verizon 공개 Grid API allPromotions 전 모델"
    by_model_env = envelope(
        "Verizon", date, label, records,
        counting="by-model: one record per model x promotion",
        productsWithPromotions=len({r['legacy'].get('productId') for r in records} - {None}),
        productsSkipped=len(skipped))
    entity_env = envelope(
        "Verizon", date, label, entities,
        counting="entity: one record per promotionId; queryModels lists every "
                 "attached model (bundles count once)",
        byModelRecords=len(records))
    ok = write_envelope(DATA / "verizon-deep-promotions-by-model.json", by_model_env)
    ok = write_envelope(DATA / "verizon-deep-promotions.json", entity_env) and ok
    reports = write_reports("Verizon", records, date, label) if ok else []
    status["verizon"] = {"ok": ok, "httpStatus": code, "date": date,
                         "byModel": summarize(records),
                         "entities": summarize(entities),
                         "coverageByModel": coverage(records),
                         "coverageEntities": coverage(entities),
                         "productsSkipped": len(skipped), "reports": reports}
    print(f"Verizon deep: {len(records)} by-model records, "
          f"{len(entities)} entities, {len(skipped)} products skipped")


def collect_legacy(carrier: str, snapshot_name: str, out_name: str,
                   status: dict, history: dict) -> None:
    key = carrier.lower().replace("-", "")
    snapshot_path = DATA / snapshot_name
    if not snapshot_path.exists():
        print(f"{carrier} deep: {snapshot_name} missing; skipping (previous "
              f"{out_name} preserved).")
        status[key] = {"ok": False, "error": f"{snapshot_name} missing",
                       "preservedPrevious": True}
        return
    snapshot = json.loads(snapshot_path.read_text(encoding="utf-8"))
    snap_date = (snapshot.get("meta") or {}).get("snapshotDate") or utc_today()
    records = legacy_records(snapshot, carrier)
    if not records:
        print(f"{carrier} deep: 0 records in {snapshot_name}; keeping previous {out_name}.")
        status[key] = {"ok": False, "error": "0 records", "preservedPrevious": True,
                       "snapshotDate": snap_date}
        return
    stale = snap_date != utc_today()
    amounts_path = DATA / "tmobile-plan-amounts.json"
    if carrier == "T-Mobile" and amounts_path.exists():
        page = json.loads(amounts_path.read_text(encoding="utf-8"))
        filled = fill_tmobile_picks(records, page)
        print(f"T-Mobile Z Flip8 from its phone page: {add_tmobile_flip8(records, page)}")
        print(f"T-Mobile deep: {filled} lower-plan amounts from phone pages")
        # Phones whose offer moved since the page was read: read them again.
        status["tmobilePlanAmounts"] = {"filled": filled, "needsReading": sorted({
            f"{r['headlineModel']} {r['category']}" for r in records
            if r["legacy"].get("picksRequired") and r.get("headlineCredit")
            and r["brand"] in ("Samsung", "Apple", "Google")
            and not r["legacy"].get("pickAmountsObserved")})}
    credits_path = DATA / "apple-trade-credits.json"
    if carrier == "T-Mobile" and credits_path.exists():
        named = fill_tmobile_devices(
            records, json.loads(credits_path.read_text(encoding="utf-8")))
        print(f"T-Mobile deep: trade-in phones named on {named} offers")
    # Also on yesterday's snapshot: skipping it dropped Apple's own offers.
    apply_apple_terms(records, carrier, snap_date, DATA / out_name)
    # A stale snapshot (AT&T 403-preserved) is not a fresh observation and
    # must not end or extend anything; fresh snapshots update normally.
    update_observed_history(history, carrier, records, snap_date,
                            collection_ok=not stale, stale_source=stale)
    attach_observed_period(records, history)
    merge_internal(records, snap_date, status)
    attach_matched_plans(records)
    attach_plan_economics(records)
    normalize_trade_tiers(records)
    label = f"{carrier} 공개 스냅샷 ({snapshot_name}, {snap_date} 기준)"
    env = envelope(carrier, snap_date, label, records,
                   counting="by-model: one record per model x promotion",
                   stale=stale,
                   disclaimer=("AT&T live collection is blocked (HTTP 403 from "
                               "datacenter IPs); this is the preserved "
                               f"{snap_date} snapshot, not current data."
                               if carrier == "AT&T" and stale else None))
    ok = write_envelope(DATA / out_name, env)
    reports = write_reports(carrier, records, snap_date, label) if ok else []
    status[key] = {"ok": ok, "date": snap_date, "stale": stale,
                   "missingToday": sorted({r["headlineModel"] for r in records
                                           if r.get("missingSince")}),
                   **summarize(records), "coverage": coverage(records),
                   "reports": reports}
    print(f"{carrier} deep: {len(records)} records from {snapshot_name} "
          f"({snap_date}{' stale' if stale else ''})")


def merge_internal(records: list[dict], date: str, status: dict) -> None:
    """Merge internal-calendar CRM/follow-up/Line Charge if present.

    CRM/follow-up are not public data; the user drops
    public/data/internal-calendar.csv|json (template in docs/) and it
    fills those fields. Absent file = fields stay 미확인, no failure.
    """
    for name in ("internal-calendar.csv", "internal-calendar.json"):
        path = DATA / name
        if path.exists():
            try:
                rows = internal_calendar.load_calendar(path)
                stats = internal_calendar.merge_calendar(records, rows, date)
                status.setdefault("internalCalendar", {})[name] = stats
                print(f"internal calendar {name}: {stats}")
            except Exception as exc:
                print(f"internal calendar {name} FAILED ({exc}); skipped.")
            return


def main() -> int:
    date = utc_today()
    status: dict = {"generatedDate": date}
    history_path = DATA / "deep-promotions-history.json"
    if not history_path.exists() and (MIRROR / history_path.name).exists():
        # Previous run's history was committed via the downloads mirror.
        history_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(MIRROR / history_path.name, history_path)
    history = empty_history()
    if history_path.exists():
        try:
            history = json.loads(history_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            print(f"deep history unreadable ({exc}); starting fresh (seeded).")
    # Each carrier is its own failure boundary; none may kill the job.
    for name, fn in [
        ("verizon", lambda: collect_verizon(date, status, history)),
        ("tmobile", lambda: collect_legacy(
            "T-Mobile", "tmobile-snapshot.json", "tmobile-deep-promotions.json",
            status, history)),
        ("att", lambda: collect_legacy(
            "AT&T", "att-snapshot.json", "att-deep-promotions.json",
            status, history)),
    ]:
        try:
            fn()
        except Exception as exc:  # preserve previous outputs, keep job alive
            print(f"deep promotions {name} FAILED ({exc}); previous files preserved.")
            status[name] = {"ok": False, "error": str(exc), "preservedPrevious": True}
    DATA.mkdir(parents=True, exist_ok=True)
    history["meta"] = {**history.get("meta", {}), "updatedDate": date,
                       "entities": len(history.get("entities") or {})}
    history_path.write_text(json.dumps(history, ensure_ascii=False, indent=1),
                            encoding="utf-8")
    status["historyEntities"] = len(history.get("entities") or {})
    (DATA / "deep-promotions-status.json").write_text(
        json.dumps(status, ensure_ascii=False, indent=1), encoding="utf-8")
    mirror_outputs()
    return 0


def mirror_outputs() -> None:
    """Copy deep outputs into public/downloads/deep-promotions/.

    That directory is already committed by the scheduled workflow, so
    deep data + observed-period history persist across runs without a
    workflow-file edit (blocked for the GitHub App, 403). Best-effort:
    a mirror failure never kills collection.
    """
    try:
        MIRROR.mkdir(parents=True, exist_ok=True)
        for name in DEEP_FILES:
            src = DATA / name
            if src.exists():
                shutil.copyfile(src, MIRROR / name)
        if REPORTS.exists():
            dest = MIRROR / "reports"
            dest.mkdir(parents=True, exist_ok=True)
            for report in REPORTS.glob("*.md"):
                shutil.copyfile(report, dest / report.name)
    except OSError as exc:
        print(f"deep promotions mirror FAILED ({exc}); primary outputs kept.")


if __name__ == "__main__":
    raise SystemExit(main())
