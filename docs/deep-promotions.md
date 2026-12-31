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
  Tier ladder High=T-Mix Loaded $95 / Mid=T-Mix More $75 /
  Low=T-Mix Standard $55 (Saver $45 off-ladder; segment variants and
  legacy Experience/Go5G/Essentials names in terms recorded literally
  with status, never relabeled as T-Mix), filled only for tiers the
  offer terms evidence; line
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

## Gap-fill (2026-12-19)

- **Verizon Mid/Low**: prospect `getEligiblePlanPricePromotions`로 모델×promoType
  NEW/AAL 사다리 수집 (예: S26 Ultra BIC 1200/1020/840, T/I 1200/1200/840).
  UPG Mid/Low와 구세대 UPG T/I는 같은 주소를 flow `EUP`,
  promotionType `BIC_EXACT`/`TRADEIN`으로 물어 수집 (2026-12-31,
  `upg_entities`). 캠페인이 섞여 확정 못 하는 칸은 비워 둠.
- **Trade-in 세대 티어**: `getTradeinDiscountDetails` 기기별 정확한 금액
  (S26 Ultra NEW 446종: 73종 $1,200 / 373종 $600), 구세대 요금제별 금액은
  getSeoDetails 엔티티에서 (Welcome 구세대 $420).
- **Port/Non-Port**: 전 프로모션 `isPortInRestricted=false` — 기기 크레딧
  Port 분리는 존재하지 않음. NEW Port = NEW Non-Port 동일 금액으로 표기.
  Port 가치는 요금제 레벨 $15/mo switch discount (BYOD+ 레코드로 수집).
- **T-Mobile**: 현행 요금제는 T-Mix (Loaded $95/More $75/Standard $55).
  약관 임계값으로 Mid/Low 적용 여부 판정 (미적용 ≠ 미확인), Picks 별도 기록,
  라인액션 약관 파싱, trade-in 앵커 구조화 (세대 컷 날조 안 함).
- **CRM/후속/Line Charge**: 비공개라 공개 수집 불가. 대신 내부 캘린더
  import: `public/data/internal-calendar.csv|json`에 파일을 넣으면 병합됨
  (템플릿 `docs/internal-calendar-template.csv`, 합성 예시만 포함).
  실제 내부 수치는 공유 브랜치에 커밋하지 말 것.

- **T-Mobile 하위 요금제 (2026-12-31)**: 3/2/1 Pick별 금액은 기기 페이지의
  "See promotions"에 있으나 자동 브라우저는 막힘. 직접 읽어
  `public/data/tmobile-plan-amounts.json`에 기록하고, 그날 수집된 대표 금액이
  그때와 같을 때만 사용 (`fill_tmobile_picks`). 오퍼가 바뀌면 다시 읽을 것.
- **제조사 직판 (2026-12-31)**: `manufacturer-direct.json`의 `priceHistory`
  (용량별 정가·판매가)와 `tradeInValueHistory` (아이폰 기종 x 상태별 반납가)는
  값이 바뀔 때마다 새 줄이 생김. 애플 `/shop/browse/overlay/`는 robots.txt
  금지 경로라 쓰지 않고 견적 화면(`/shop/tradein-module`)만 사용.

- **구글·모토로라 직판 (2026-12-31)**: 같은 `priceHistory`에 기록. 구글은
  `/us/config/<기종>`의 용량 버튼 가격(`/prices`는 robots.txt 금지라 미사용),
  반납은 공개된 예시 1건뿐이며 나머지는 로그인 필요. 모토로라는 상품 페이지
  meta의 `productprice`(정가)와 `productpromotionprice`(판매가), 품절은 제외.
- **삼성 옛 기종 반납가 (2026-12-31)**: samsung.com `/us/api/`는 robots 금지라
  미사용. 삼성 반납 페이지가 연결하는 공식 대행 Likewize의 공개 목록
  (`popular-devices.json`, robots 전면 허용)에서 12개 기종 현금 반납가를 기록.
  `/us/consumer/shop/tradeInJson.json`은 허용 경로지만 2026-06-01 이후 갱신이
  없어 쓰지 않는다.
- `deep-promotions-status.json`의 `tmobilePlanAmounts.needsReading`에 이름이
  있으면 그 기종은 오퍼가 바뀐 것이니 T-Mobile 기기 페이지를 다시 읽을 것.

## Exhaust integration (2026-12-19 investigations)

- **Tier status** is explicit per record (`legacy.tierStatus` +
  `unknownFields` suffixes): `filled` / `ineligible` (미적용: 약관 임계값 미충족 또는 해당 엔티티 미적용, 사유는 unknownFields 접미사로 구분) /
  `not_applicable` (해당 없음: Verizon SIMPLE, T-Mobile
  wearable/accessory, ETC) / `unknown` (미확인). Coverage denominators
  exclude not_applicable; status counts ride in
  `deep-promotions-status.json`.
- **Verizon UPG BIC rotation** generalizes: EUP preselect returns the
  sibling one tier below the entity's minimum (Ultimate-only -> Mid,
  Plus+Ultimate -> Low); `fill_upg_plans` then fills the rest.
  Targeted CRM is not public and stays unknown, never estimated. Older-gen UPG T/I resolves via complementary
  device-map entities, else classified ineligible (Medium).
- **Public ETC/fee records** (`public_offers.py`) are parsed live each
  run per carrier (switch, group/appreciation, autopay, bundles,
  accessory, loyalty, fees); a parse failure omits the record.
  One-time fees live in `legacy`, not monthly `lineCharge`
  (T-Mobile's up-to-$35 device connection charge is the exception).
- **T-Mobile** trade detection covers `Save: $X:` / any-condition
  variants, anchors parse unconditionally, the canonical model comes
  from the price parenthetical (never anchor text), and NEW-vs-AAL
  stays unknown for single-line offers (terms do not separate them).
- **AT&T** fetching is budget/robots/spacing-aware (<=15 GET/day,
  >=2s, identifiable UA, max one spaced 403 retry, per-brand
  preservation). Live collection works from some egress but not the
  GitHub runner; the workflow leg stays preserve-on-403 until a
  VM/residential runner is approved. `source.type` gains
  `third_party_aggregator` (enum only; no aggregator data ingested).
  AT&T Thanks/&More perks are app/account-only, not publicly
  collectable.

## Plan taxonomy audit (2026-12-20)

Canonical principle: internal Verizon depth/consistency is the
reference (정본); same consistency extends to other models/carriers
without collapsing plan taxonomy. `plan_catalog.py` is the single
taxonomy. Every Verizon `legacy.planId` is accounted for exactly once
in `matchedPlans` (validated): catalog name, Simplicity variant by
planId (73293/75730/75731/75769, variant name 미확인), Ultimate
variant 69185 distinct from 74500, or explicit unmapped legacy entry.
matchedPlans is built from eligibility evidence, not filled amounts.

Verified live 2026-12-20: T-Mix Loaded/More/Standard/Saver
$95/$75/$55/$45 (1 line AutoPay); segment T-Mix variants for
55+/Student/Military/First Responder; Go5G/Experience grandfathered.
Verizon Simplicity $45/line, $30 with $15 Switch & Save; myPlan BYOD
switcher credit up to $400 is a distinct offer; legacy BYOD+ was a
separate add-a-line promo (past tense in FAQ) -- the old UI $75/60/50
discounted-price ladder was stale and removed. T-Mobile wearable
$15+/mo = Watch Plan Plus 3.0 ($15; Watch Plan 3.0 $10); tablet
Essentials/Unlimited/Unlimited Plus 3.0 $15/$20/$25. Generic
"Eligible T-Mobile plan" text stays raw + 미확인.
Sources: t-mobile.com/news/un-carrier/t-mobile-introduces-tmix,
t-mobile.com/cell-phone-plans, verizon.com/support/verizon-simplicity-faqs,
verizon.com/plans/unlimited, verizon.com/bring-your-own-device.

## Holistic plan catalog + economics

`public/data/plan-catalog.json` is a crawled/maintained dataset, not a
static table: per carrier plan (current/segment/legacy/off-ladder) it
records 1-line AutoPay price, premium data, hotspot, streaming, perks,
international, connected-device, promo eligibility and the
differentiator vs the adjacent tier (verified live 2026-12-20).
`scripts/collect_plan_catalog.py` runs daily via `update_history.py`
(failure-isolated): it re-checks official plan pages, appends price
changes to `changes`, and preserves the previous catalog with
`stale=true` on block/layout change; a >$15 jump is treated as a parse
anomaly, never applied. Deep records carry `planEconomics` per tier
(plan monthly + device monthly after credits = total monthly burden,
monthly credit, total cost over term, and vs Low: plan delta over term
vs credit gain = net delta). Unknown stays null (미확인). The dashboard
Plans tab is the holistic comparison view; deep detail shows matched
plan price/differentiator and the same economics.

## Forward trade-in (early upgrade) programs

`public/data/forward-programs.json` (mirror in
`public/downloads/deep-promotions/`) records early-upgrade programs per
carrier + Apple: eligible brands/models (Galaxy included or not), paid
percent / minimum months, monthly fee, plan requirement, credit
forfeiture on return, and new-deal eligibility (verified on official
pages 2026-12-21). `scripts/collect_forward_programs.py` runs daily via
`update_history.py`, mirror-first, self-staging both copies, preserving
previous data with `stale=true` on failure. The MRC comparison tab
annotates each Samsung/Apple card with its primary forward program;
fees are shown separately and never folded into the MRC figure.
