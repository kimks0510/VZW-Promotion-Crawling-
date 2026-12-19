# Full-depth promotion records (deep promotions)

`scripts/collect_deep_promotions.py` writes schema-conforming records
(`schema/promotion-schema.json`) at internal-reporting depth: one record
per promotion split by category (**T/I / EIP / CRM / ETC**) and **line
action** (NEW / AAL / UPG / …), with **High/Mid/Low plan tiers** (each
carrier's actual plan names recorded inside the tier), retail, term,
benefit model, promoId/campaignIds, and eligibility notes.

## Outputs

| File | Contents |
|---|---|
| `public/data/verizon-deep-promotions.json` | Verizon **entity view** |
| `public/data/verizon-deep-promotions-by-model.json` | Verizon **by-model view** |
| `public/data/tmobile-deep-promotions.json` | T-Mobile, converted from `tmobile-snapshot.json` |
| `public/data/att-deep-promotions.json` | AT&T, converted from `att-snapshot.json` (stale-dated, see below) |
| `public/data/deep-promotions-status.json` | Per-carrier counts / source status |
| `public/data/deep-promotions-history.json` | Observed periods per promotion entity (first/last seen across runs) |
| `public/reports/deep/*.md` | NAx-style per-flagship-model reports |
| `public/downloads/deep-promotions/` | Mirror of all of the above (see Scheduling) |

## Scheduling (no workflow edit needed)

The scheduled workflow (`.github/workflows/collect-verizon.yml`) runs
daily and already invokes `scripts/update_history.py` after all three
collectors; that script now also runs the deep collector
(failure-isolated). The workflow's commit step predates the deep files
and the GitHub App cannot edit workflow files (403), so deep outputs
are mirrored into `public/downloads/deep-promotions/`, which the
existing commit step already adds wholesale — that is also how the
observed-period history persists across runs. If the workflow diff
from PR #3 is ever applied manually, remove the hook in
`update_history.py` and the mirror in `collect_deep_promotions.py`.

## Counting rule (read this before quoting a total)

The same promotion attaches to many models (a watch/tablet bundle can
appear on 70+ models), so there are two legitimate totals:

- **By-model view** — one record per (model × promotion). This is what a
  per-model query shows ("Galaxy S26 Ultra: 11 offers") and what the
  per-model reports count.
- **Entity view** — one record per `promotionId`; `queryModels` lists
  every model the promotion attaches to, so a bundle counts **once**
  (internal-reporting style). When a promotion's credit/monthly/retail
  varies by model, the entity headline amounts are `null` and the
  per-model amounts live in `legacy.modelVariants` — one model's numbers
  are never presented as the entity's.

Quote the view with the number. The two views differ by roughly an order
of magnitude because most by-model records are repeated ETC bundles.

## Sources

- **Verizon**: Grid API `GET https://www.verizon.com/us/json/smartphones`,
  DPP `allPromotions` for **every** product. The old snapshot collapsed
  each model to its best 1 offer; the payload already carried every
  promotion. Plan tiers are filled only where `planIds`/`planReqmt`
  evidence them (Ultimate=High, Plus=Mid, Welcome=Low; "Any plan" fills
  all three; Simplicity sits outside the ladder and stays unfilled).
  Note bundle semantics: for `BICBMSM` records `headlineMonthly` is the
  headline phone's DPP monthly from the API while `headlineCredit`
  applies to `benefitModel` — flagged in `eligibilityNotes`.
- **T-Mobile**: existing public snapshot converted to the same schema.
  Tier ladder High=Experience Beyond / Mid=Experience More /
  Low=Essentials, filled only for tiers the offer terms name; line
  action parsed from the public terms (port-in / new line / upgrade);
  trade-in device amounts kept in `eligibilityNotes`/`legacy.tiv`.
- **AT&T**: live collection remains **403-blocked** from datacenter IPs
  (GitHub runner included). The deep file is converted from the preserved
  `att-snapshot.json`, carries that snapshot's own date plus
  `meta.stale=true`, and must never be reported as current. Tier plan
  names are not evidenced in the public snapshot and stay empty.

Failure isolation matches the other collectors: a blocked/failed source
logs, preserves the previous deep file, and never kills the workflow job;
an empty result never overwrites good data.

## What remains 미확인 (unknown) — and why

Unknown values are `null` + listed in `unknownFields`; reports render
them as 미확인. Nothing is estimated to fill the format.

| Field | Status |
|---|---|
| CRM offers, segment, target size | Non-public. Needs an internal promotion calendar merged in; no amount of public crawling fills this. |
| Follow-up plans (successor offers/amounts) | Non-public, same as CRM. |
| Promotion period | **Derived from our daily runs, not the site** (sites state no period): `observedPeriod` records first-seen (observed start), last-seen, and `ended_observed` when a promotion disappears from a successful collection; reappearance starts a new period. Reports show e.g. `12/18~진행중 (관측)`. Site-stated `startDate`/`endDate` stay separate and are filled only when terms state an explicit date; `endDateUndetermined` is only for stated-as-undecided. Seeding limit: existing aggregate history files carry no per-promotion keys, so tracking starts at the first deep run and entries present then are `seeded=true` (their first-seen may postdate the real start). A failed or stale-source run never ends anything. |
| Port vs Non-Port split | Grid `eligibleFlows` gives NEW/AAL/UPG only. Needs PDP purchase-flow interaction. |
| Trade-in generation tiers (N-4↑ / N-5↓ amounts) | Headline credit is "up to"; per-generation amounts need the trade-in flow. T-Mobile device amounts from terms are kept as notes, not generation tiers. |
| Mid/Low tier amounts (Verizon) | Filled only where evidenced; many offers evidence High only. Per-tier PDP pricing needs an authorized purchase session. |
| Line Charge | Not in public payloads. |
| BYOD+ amounts | Not in the Grid promotion payload. |

## Validation

Records are structurally validated on every run
(`validate_envelope`); a validation failure preserves the previous file.
`tests/test_deep_promotions.py` covers parsing, tier evidence, entity
grouping (including varying-amount entities), legacy conversion, report
rendering, and — when `jsonschema` is available — full validation against
`schema/promotion-schema.json`.
