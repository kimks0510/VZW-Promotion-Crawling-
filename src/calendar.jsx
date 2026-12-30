import React, { useEffect, useMemo, useRef, useState } from "react";
import { AlertTriangle, Search } from "lucide-react";
import { tierEconomics } from "./plans.jsx";
import { tierCell } from "./deep.jsx";

// North America Promotion Calendar view: dense work grid in the style of an
// internal promotion calendar. Rows are carrier x brand x model x category,
// bars are offers over their observed period (firstSeen ~ lastSeen from our
// daily runs; sites do not publish periods). Bar text carries the condition
// summary (credit / line action / H-M-L tier credits) and the High-tier MRC
// stays the biggest number in the detail strip. Unknown stays 미확인.

const DAY = 86400000;
const DAY_W = 18; // px per day in the timeline
const DEFAULT_COL_W = { act: 64, seg: 76, model: 144, cat: 76, cond: 150 };
const CATEGORIES = ["T/I", "EIP", "CRM", "ETC"]; // 제조사 Trade In은 프로모션 아님: 참고값
const US_CARRIERS = ["Verizon", "T-Mobile", "AT&T"];
const CA_CARRIERS = ["Bell", "Telus", "Rogers"];
// Company channel taxonomy: STR = Comcast/Charter/Tracfone/Dish +
// Cricket (AT&T-owned), NR = Amazon/BBY. Manufacturer-direct rows are
// the Apple닷컴/Samsung닷컴 accounts from usOffers.
const STR_ACCOUNTS = ["Comcast", "Charter", "Tracfone", "Dish", "Cricket"];
const NR_ACCOUNTS = ["Amazon", "BBY"];
const ACCOUNT_GROUPS = [
  { label: "빅3", accounts: US_CARRIERS },
  { label: "STR", accounts: STR_ACCOUNTS },
  { label: "NR", accounts: NR_ACCOUNTS },
  { label: "제조사", accounts: ["Apple닷컴", "Samsung닷컴"] },
];
const RAW_BASE = "https://raw.githubusercontent.com/kimks0510/VZW-Promotion-Crawling-/main/public/";
const LINE_SHORT = {
  NEW_PORT: "NEW Port-in", NEW_NON_PORT: "NEW Non-Port", NEW: "NEW",
  AAL_PORT: "AAL Port-in", AAL_NON_PORT: "AAL Non-Port", AAL: "AAL",
  UPG: "UPG", UPG_NON_HPU: "UPG Non-HPU", BYOD_PLUS: "BYOD+",
  PORT_IN: "Port-in", UNKNOWN: "미확인",
};

const parseDate = (s) => (s ? new Date(`${s}T00:00:00Z`).getTime() : null);
const fmtDate = (t) => new Date(t).toISOString().slice(0, 10);
const mondayOf = (t) => { const d = new Date(t); const off = (d.getUTCDay() + 6) % 7; return t - off * DAY; };
function isoWeek(t) {
  const d = new Date(t);
  const target = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const dayNr = (target.getUTCDay() + 6) % 7;
  target.setUTCDate(target.getUTCDate() - dayNr + 3);
  const firstThursday = new Date(Date.UTC(target.getUTCFullYear(), 0, 4));
  const firstDayNr = (firstThursday.getUTCDay() + 6) % 7;
  return 1 + Math.round(((target - firstThursday) / DAY - 3 + firstDayNr) / 7);
}
function money(v, digits = 0, currency = "USD") {
  if (v === null || v === undefined) return "미확인";
  return new Intl.NumberFormat("en-US", { style: "currency", currency, maximumFractionDigits: digits, minimumFractionDigits: digits }).format(v);
}
// A bundle entity spans brands (one promo attached to iPhone + Galaxy
// models); the row brand must come from the model itself, never the
// entity brand, or Galaxy rows show up under Apple.
const brandForModel = (model, fallback) => {
  const b = brandOfModel(model);
  return b === "기타" ? (fallback || b) : b;
};
// Display cleanup for polluted model names in collected data
// ("Galaxy Z Flip8 is built for easy content capture", "iPhone with AT",
// "Galaxy A57 5G for"): cut sentence tails so rows read as model names.
const cleanModel = (m = "", brand = "") => {
  let out = m.replace(new RegExp(`^${brand}\s+`, "i"), "").trim();
  out = out.split(/\s+(?:is built|is|for|with|built|easy|content)\b/i)[0].trim();
  out = out.replace(/\s+\d+\s*GB$/i, "").trim();
  return out || m;
};
// Display labels (2026-12-31): Samsung = SS, Apple = Co.A everywhere on
// screen; internal brand values stay Samsung/Apple for sorting/search.
const vendorLabel = (brand = "") => brand === "Samsung" ? "SS" : brand === "Apple" ? "Co.A" : brand;
// Model display drops the Galaxy/Apple/Samsung prefix ("Z Fold8 Ultra",
// "iPhone Duo"); internal model strings keep it for matching/sorting.
const displayModel = (m = "") => m.replace(/^(?:galaxy|apple|samsung)\s+/i, "").replace(/^(?:galaxy|apple|samsung)\s+/i, "").trim() || m;
const brandOfModel = (m = "") => /iphone|ipad|apple watch|mac/i.test(m) ? "Apple"
  : /galaxy|z fold|z flip|samsung|xcover/i.test(m) ? "Samsung"
  : /pixel/i.test(m) ? "Google" : /razr|moto|edge/i.test(m) ? "Motorola"
  : /kyocera|dura/i.test(m) ? "Kyocera" : /orbic/i.test(m) ? "Orbic" : "기타";
// Generation cohort so the newest generation sorts first inside a price
// band (iPhone 18 Pro before 17 Pro Max): cohort 3 = current line
// (iPhone 18 / Galaxy S26 / Z Fold8·Flip8 / Pixel 11), 2 = previous, etc.
function generationCohort(model = "") {
  const m = model.toLowerCase();
  let n;
  if (/iphone duo/.test(m)) return 3;
  if (/iphone air/.test(m)) return 2;
  if ((n = m.match(/iphone (\d+)/))) return +n[1] - 15;
  if ((n = m.match(/galaxy s(\d+)/))) return +n[1] - 23;
  if ((n = m.match(/z (?:fold|flip)(\d+)/))) return +n[1] - 5;
  if ((n = m.match(/pixel (\d+)/))) return +n[1] - 8;
  if (/galaxy a(57|37|17)/.test(m)) return 2;
  if (/galaxy a\d+/.test(m)) return 1;
  return 0;
}
function tierRank(model = "") {
  const m = model.toLowerCase();
  if (/ultra|pro max|duo|z fold/.test(m)) return 0;
  if (/\bpro\b|plus|z flip/.test(m)) return 1;
  if (/\bfe\b|\d+e\b|galaxy a/.test(m)) return 3;
  return 2;
}

// Price bands for section headers: Samsung and Apple models sit side by
// side inside the same price band, sorted by retail price descending, so
// same-price rivals read adjacent. The brand/model group (S vs Z vs A,
// iPhone Pro vs regular) stays on each row label.
function priceBand(retail, currency = "USD") {
  if (retail == null) return { rank: 9, label: "출고가 미확인" };
  const sym = currency === "CAD" ? "CA$" : "$";
  const bands = [[1800, `${sym}1,800 이상`], [1300, `${sym}1,300–1,799`],
    [1000, `${sym}1,000–1,299`], [700, `${sym}700–999`], [0, `${sym}700 미만`]];
  const i = bands.findIndex(([min]) => retail >= min);
  return { rank: i, label: `가격대 ${bands[i][1]}` };
}
function groupOf(brand, model = "") {
  const m = model.toLowerCase();
  if (/galaxy z (fold|flip)/.test(m)) return { rank: 1, label: "SS Flagship · Z 시리즈 (폴더블)" };
  if (/galaxy s\d/.test(m)) return { rank: 0, label: "SS Flagship · S 시리즈" };
  if (/galaxy a\d/.test(m)) return { rank: 2, label: "SS A 시리즈" };
  if (/galaxy/.test(m)) return { rank: 3, label: "SS 기타 (Tab · Watch · Ring)" };
  if (/iphone/.test(m) && /\bpro\b|duo/.test(m)) return { rank: 4, label: "Co.A iPhone Pro군" };
  if (/iphone/.test(m)) return { rank: 5, label: "Co.A iPhone 일반" };
  if (/pixel/.test(m) && /pro|fold/.test(m)) return { rank: 6, label: "Google Pixel Pro군" };
  if (/pixel/.test(m)) return { rank: 7, label: "Google Pixel 일반" };
  if (/razr/.test(m)) return { rank: 8, label: "Motorola razr (폴더블)" };
  if (/moto|edge/.test(m)) return { rank: 9, label: "Motorola edge · moto" };
  return { rank: 10, label: "기타 · 요금제/혜택" };
}


// Series order inside each brand block: Z(N) -> S(N) -> FE -> A series,
// N = current-year (2026) Z/S line. Rows sort SS block first, then the
// Co.A block in the same series order; everything else falls into 기타.
function modelOrder(brand, model = "") {
  const m = model.toLowerCase();
  const pair = (section, label, rank, side) => ({ section, label, rank, side });
  if (/z fold8/.test(m)) return pair(0, "Z(N)", 0, 0);
  if (/iphone duo/.test(m)) return pair(0, "Z(N)", 0, 1);
  if (/z flip8/.test(m)) return pair(0, "Z(N)", 1, 0);
  if (/galaxy s26 ultra/.test(m)) return pair(1, "S(N)", 0, 0);
  if (/iphone 18 pro max/.test(m)) return pair(1, "S(N)", 0, 1);
  if (/galaxy s26\+|galaxy s26 plus/.test(m)) return pair(1, "S(N)", 1, 0);
  if (/iphone 18 pro\b/.test(m)) return pair(1, "S(N)", 1, 1);
  if (/galaxy s26 fe/.test(m)) return pair(2, "FE", 0, 0);
  if (/iphone 17e/.test(m)) return pair(2, "FE", 0, 1);
  if (/galaxy s26\b/.test(m)) return pair(1, "S(N)", 2, 0);
  if (/iphone 17(?!\s*(?:pro|e\b|air))/.test(m)) return pair(1, "S(N)", 2, 1);
  const a = m.match(/galaxy a(\d+)/);
  if (a) return pair(3, "A 시리즈", -(+a[1]), 0);
  return pair(4, "기타", 0, brand === "Samsung" ? 0 : brand === "Apple" ? 1 : 2);
}

// Seg column (internal calendar structure, 2026-12-31): segment per row,
// S(N) / Z(N) / S(FE) / S(N-1) style, N = current-year line. Co.A uses
// the same form. rank orders segments inside each brand block.
function segOf(brand, model = "") {
  const m = model.toLowerCase();
  let n;
  if (brand === "Samsung") {
    if ((n = m.match(/z (?:fold|flip)(\d+)/))) {
      const d = 8 - +n[1];
      return d <= 0 ? { label: "Z(N)", rank: 0 } : { label: `Z(N-${d})`, rank: 4 + d };
    }
    if (/galaxy s\d+ fe/.test(m)) return { label: "S(FE)", rank: 2 };
    if ((n = m.match(/galaxy s(\d+)/))) {
      const d = 26 - +n[1];
      return d <= 0 ? { label: "S(N)", rank: 1 } : { label: `S(N-${d})`, rank: 5 + d };
    }
    if (/galaxy a(57|37|17)\b/.test(m)) return { label: "A(N)", rank: 3 };
    if (/galaxy a\d+/.test(m)) return { label: "A(N-1)", rank: 8 };
    return { label: "기타", rank: 9 };
  }
  if (brand === "Apple") {
    if (/iphone duo|iphone 18/.test(m)) return { label: "Co.A(N)", rank: 0 };
    if (/iphone 17e/.test(m)) return { label: "Co.A(FE)", rank: 2 };
    if ((n = m.match(/iphone (\d+)/))) {
      const d = 18 - +n[1];
      return { label: `Co.A(N-${d})`, rank: 4 + d };
    }
    if (/iphone air/.test(m)) return { label: "Co.A(N-1)", rank: 5 };
    return { label: "기타", rank: 9 };
  }
  return { label: "기타", rank: 9 };
}
// CY = current-year model, LY = last-year model (Model·Year badge).
function yearBadge(model = "") {
  const m = model.toLowerCase();
  if (/z (?:fold|flip)8|galaxy s26|galaxy a(57|37|17)\b|iphone duo|iphone 18|iphone 17e|pixel 11/.test(m)) return "CY";
  if (/z (?:fold|flip)7|galaxy s25|iphone 17|iphone air|pixel 10/.test(m)) return "LY";
  return "";
}
const categoryLabel = (c = "") => c === "T/I" ? "Trade-in" : c === "ETC" ? "기타" : c;

// ---- normalize US deep records into calendar offers (by-model expansion) ----
export function usOffers(deep, catalog, manufacturer, history) {
  const offers = [];
  const prevByPromo = {};
  for (const e of Object.values(history?.entities || {}))
    if (e.previousIds?.length) prevByPromo[`${e.carrier}:${e.promotionId}`] = e.previousIds;
  for (const carrier of US_CARRIERS) {
    const payload = deep?.[carrier];
    // Retail by model from sibling records/variants: entity records keep
    // retail per model variant, so a model whose own record has retail
    // null can still compute device monthly/MRC from its known retail.
    const retailByModel = {};
    for (const r of payload?.promotions || []) {
      if (r.retail != null && r.headlineModel) retailByModel[r.headlineModel] = r.retail;
      for (const v of r.legacy?.modelVariants || [])
        if (v.retail != null && v.model) retailByModel[v.model] = v.retail;
    }
    for (const r of payload?.promotions || []) {
      const models = r.queryModels?.length ? r.queryModels : [r.headlineModel || r.benefitModel || "미확인"];
      // Empty tier cells keep their recorded state: 미적용 (offer does not
      // reach that plan) vs 해당 없음 vs 미확인 (amount not in public
      // sources — not the same as ineligible, and not a crawl failure).
      const tierReasons = ["High", "Mid", "Low"].map((label) => {
        const t = (r.planTiers || []).find((x) => x.label === label);
        return `${label}: ${tierCell(r, t).reason}`;
      }).join("\n");
      for (const model of models) {
        const variant = (r.legacy?.modelVariants || []).find((v) =>
          v.model?.toLowerCase().replace(/[^a-z0-9]/g, "").endsWith(model.toLowerCase().replace(/[^a-z0-9]/g, "")));
        const retail = variant?.retail ?? r.retail ?? retailByModel[model] ?? null;
        const brand = brandForModel(model, r.brand);
        // Verizon ETC bundle (promoType BICBMSM, "Save up to $600 on a
        // Tablet"): the credit discounts a COMPANION device (tablet /
        // watch), not this phone. Computing phone MRC from it (retail
        // minus bundle credit) invents a phone price nobody pays, so
        // bundle offers carry no phone econ/tier credits at all.
        const isBundle = r.category === "ETC"
          && (r.legacy?.promoType === "BICBMSM" || /^save up to/i.test(r.rawText || ""));
        // BYOD is a plan offer (own device, port-in switch discount),
        // not a device promo: no device econ either.
        const isByod = (r.lineActions || []).includes("BYOD_PLUS");
        const econ = isBundle || isByod ? [] : tierEconomics(r, catalog, carrier, { ...variant, retail });
        const high = econ.find((e) => e.label === "High");
        const tierCredits = isBundle || isByod ? [null, null, null] : ["High", "Mid", "Low"].map((label) => {
          const t = (r.planTiers || []).find((x) => x.label === label);
          const tierState = r.legacy?.tierStatus?.[label.toLowerCase()];
          const credit = t?.credit
            ?? (tierState === "ineligible" || tierState === "not_applicable"
              ? null : variant?.credit ?? null);
          return credit != null ? Math.round(credit) : null;
        });
        const tierLabels = isBundle || isByod ? ["해당 없음", "해당 없음", "해당 없음"]
          : ["High", "Mid", "Low"].map((label, i) => {
          if (tierCredits[i] != null) return String(tierCredits[i]);
          const t = (r.planTiers || []).find((x) => x.label === label);
          return tierCell(r, t).text;
        });
        offers.push({
          id: `${r.id}::${model}`, carrier, brand,
          model: cleanModel(model, brand), category: r.category,
          categoryLabel: isBundle ? "ETC·번들" : isByod ? "BYOD" : r.category,
          benefitModel: r.benefitModel || null, isBundle, isByod,
          credit: variant?.credit ?? r.headlineCredit,
          // Bundle headlineMonthly is the PHONE's DPP monthly, not the
          // companion discount; showing it as 기기 월 misleads.
          monthly: isBundle ? null : variant?.monthly ?? r.headlineMonthly,
          retail,
          line: (r.lineActions || []).map((a) => LINE_SHORT[a] || a).join("·") || "미확인",
          tierCredits, tierLabels, tierReasons, mrcHigh: high?.totalMonthly ?? null, econ,
          first: parseDate(r.observedPeriod?.firstSeenDate),
          last: parseDate(r.observedPeriod?.lastSeenDate),
          status: r.observedPeriod?.status || "미확인",
          seeded: !!r.observedPeriod?.seeded,
          segments: (r.observedPeriod?.periods || []).map((p) => ({ first: parseDate(p.firstSeenDate), last: parseDate(p.lastSeenDate) })),
          previousIds: prevByPromo[`${carrier}:${(r.id || '').split('-').pop()}`] || [],
          periodText: r.observedPeriod
            ? `${r.observedPeriod.firstSeenDate} ~ ${r.observedPeriod.status === "ongoing" ? "진행중" : r.observedPeriod.lastSeenDate} (관측)${r.observedPeriod.seeded ? " · 관측 시작 전부터 진행 중" : ""}`
            : "미확인",
          title: r.title, termMonths: r.termMonths, currency: "USD", record: r,
        });
      }
    }
  }
  // Ended / stale entities live only in history: their bars stop where
  // observation stopped (단절), so the calendar fills in day by day.
  for (const e of Object.values(history?.entities || {})) {
    if (e.status === "ongoing") continue;
    const sig = e.signature || {};
    const models = sig.models?.length ? sig.models : [e.benefitModel || e.headlineModel || "미확인"];
    for (const model of models.slice(0, 12)) {
      offers.push({
        id: `hist-${e.carrier}-${e.promotionId}::${model}`, carrier: e.carrier,
        brand: brandForModel(model, sig.brand), model: cleanModel(model, brandForModel(model, sig.brand)),
        category: e.category, credit: sig.headlineCredits?.[0] ?? null,
        monthly: null, retail: null,
        line: (sig.lineActions || []).map((a) => LINE_SHORT[a] || a).join("·") || "미확인",
        tierCredits: [null, null, null], mrcHigh: null, econ: [],
        first: parseDate(e.firstSeenDate), last: parseDate(e.lastSeenDate),
        segments: (e.periods || []).map((p) => ({ first: parseDate(p.firstSeenDate), last: parseDate(p.lastSeenDate) })),
        previousIds: e.previousIds || [],
        status: e.status, seeded: !!e.seeded,
        periodText: `${e.firstSeenDate} ~ ${e.lastSeenDate} (관측 종료${e.status === "stale_source" ? " · 보존본" : ""})`,
        title: "종료 관측 오퍼 (history)", termMonths: sig.termMonths?.[0] ?? null,
        currency: "USD", record: null,
      });
    }
  }
  // Manufacturer-direct rows (Apple/Samsung TIV). Period = trade-in history
  // span for that brand; a single observation stays a single-day marker.
  const tivHistory = manufacturer?.tradeInHistory || [];
  for (const [brand, entry] of Object.entries(manufacturer?.manufacturers || {})) {
    const dates = tivHistory.filter((h) => h.brand === brand).map((h) => parseDate(h.date)).filter(Boolean);
    const first = dates.length ? Math.min(...dates) : parseDate(entry.observedDate);
    const last = dates.length ? Math.max(...dates) : parseDate(entry.observedDate);
    // Reference value, not a promotion: what you actually pay =
    // list price - max trade-in appraisal, monthly over 24 months.
    const maxTiv = Math.max(0, ...(entry.tradeIn?.perModelTable || [])
      .filter((t) => /iphone/i.test(t.device)).map((t) => t.maxCredit || 0)) || null;
    // Samsung.com serves the base-model page for S26+/FE, so their own
    // list price is unknown; fall back to the carrier-collected retail
    // for the same model (provenance stated) so 실구매가 still shows.
    const retailCounts = {};
    for (const o of offers) if (o.retail != null && o.brand === brand) {
      retailCounts[o.model] = retailCounts[o.model] || {};
      retailCounts[o.model][o.retail] = (retailCounts[o.model][o.retail] || 0) + 1;
    }
    const carrierRetail = Object.fromEntries(Object.entries(retailCounts).map(([m, counts]) =>
      [m, +Object.entries(counts).sort((a, b) => b[1] - a[1])[0][0]]));
    const rows = brand === "Samsung"
      ? (entry.models || []).map((m) => ({ model: m.model, credit: m.tradeInCreditUpTo,
          retail: m.products?.[0]?.listPriceFrom ?? carrierRetail[cleanModel(m.model, brand)] ?? null,
          retailFallback: m.products?.[0]?.listPriceFrom == null && carrierRetail[cleanModel(m.model, brand)] != null,
          note: "삼성닷컴 instant trade-in credit 최대" }))
      : (entry.products || []).map((pr) => ({ model: pr.model, credit: maxTiv,
          retail: pr.listPriceFrom ?? null, note: "애플닷컴 Trade In 감정가 최대" }));
    for (const row of rows) {
      const net = row.retail != null && row.credit != null
        ? Math.round((row.retail - row.credit) * 100) / 100 : null;
      offers.push({
        id: `mfr-${brand}-${row.model}`, carrier: `${brand}닷컴`, brand,
        model: cleanModel(row.model, brand), category: "참고",
        credit: row.credit, retail: row.retail, netPrice: net,
        monthly: net != null ? Math.round(net / 24 * 100) / 100 : null,
        line: "직판", tierCredits: [null, null, null], mrcHigh: null, econ: [],
        first, last, status: entry.stale ? "stale_source" : "ongoing", seeded: false,
        periodText: first && last && first !== last
          ? `${fmtDate(first)} ~ ${fmtDate(last)} (TIV 관측)` : `${entry.observedDate || "미확인"} 단일 관측`,
        title: row.note + (row.retailFallback ? " · 출고가는 통신사 수집 기준 (삼성닷컴 페이지가 기본 모델로 대체됨)" : ""), termMonths: 24, currency: "USD", record: null,
      });
    }
  }
  return offers;
}

// ---- normalize Canada cards. No observed-period history yet: every offer
// is a single-observation marker on the collection date, never a fake span.
export function caOffers(canada) {
  const offers = [];
  const observed = parseDate(canada?.observedDate);
  const push = (o) => offers.push({
    monthly: null, retail: null, tierCredits: [null, null, null], mrcHigh: null, econ: [],
    first: observed, last: observed, status: "ongoing", seeded: true, // first-observation baseline: never counted as new
    periodText: `${canada?.observedDate || "미확인"} 단일 관측 (기간 이력 축적 전)`,
    termMonths: 24, currency: "CAD", record: null, ...o,
  });
  for (const carrier of CA_CARRIERS) {
    const section = canada?.[carrier.toLowerCase()];
    for (const c of section?.cards || []) {
      const rp = c.returnProgram || {};
      const keep = c.keepProgram || c.ownProgram || {};
      push({
        id: `ca-${carrier}-${c.model}`, carrier, brand: brandOfModel(c.model),
        model: cleanModel(c.model, brandOfModel(c.model)), category: "EIP",
        credit: c.saveAndReturnCredit ?? rp.credit ?? c.credit ?? null,
        monthly: rp.monthly ?? c.keepMonthly ?? c.monthly ?? null,
        retail: c.retail ?? c.fullPrice ?? null,
        line: rp.monthly != null ? (rp.name || "반납형") : "소유형",
        title: `${rp.monthly != null ? `${rp.name || "반납형"} CAD ${rp.monthly}/mo × ${rp.termMonths || 24}` : "반납형 월액 미확인"}`
          + `${rp.buyout != null ? ` · buyout CAD ${rp.buyout}` : ""}`
          + `${c.upfrontSavings != null && c.upfrontSavings > 0 ? ` · upfront savings CAD ${c.upfrontSavings}` : ""}`
          + `${(keep.monthly ?? c.keepMonthly) != null ? ` · 소유형 CAD ${keep.monthly ?? c.keepMonthly}/mo` : ""}`
          + `${c.planMonthlyFrom != null ? ` · 요금제 CAD ${c.planMonthlyFrom}+` : ""}`,
        mrcHigh: rp.monthly != null && c.planMonthlyFrom != null
          ? Math.round((rp.monthly + c.planMonthlyFrom) * 100) / 100 : null,
        buyout: rp.buyout ?? null, planFrom: c.planMonthlyFrom ?? null,
        saveOverTerm: c.saveOverTerm ?? null, sourceUrl: c.sourceUrl || null,
        evidenceText: c.evidenceText || null, card: c,
      });
    }
  }
  for (const [key, entry] of Object.entries(canada?.manufacturers || {})) {
    const brand = key.replace(/CA$/, "");
    const rows = (entry.models || []).map((m) => ({ model: m.model, credit: m.tradeInCreditUpTo,
        retail: m.products?.[0]?.listPriceFrom ?? null }))
      .concat((entry.tradeIn?.perModelTable || []).filter((t) => /iphone|galaxy/i.test(t.device))
        .map((t) => ({ model: t.device, credit: t.maxCredit, retail: null })));
    for (const row of rows) {
      push({
        id: `ca-mfr-${key}-${row.model}`, carrier: `${brand}닷컴 CA`, brand,
        model: cleanModel(row.model, brand), category: "참고",
        credit: row.credit, retail: row.retail, line: "직판",
        title: `${brand} Canada Trade In 최대 (CAD)${entry.probeOnly ? " · 접속 상태만 확인됨" : ""}${entry.stale ? " · 이전 수집본" : ""}`,
        status: entry.stale ? "stale_source" : "ongoing",
      });
    }
  }
  return offers;
}

// ---- normalize STR/NR channel offers. Cable MVNO bill-credit offers
// carry credit + plan; prepaid/NR upfront prices stay separate from
// MRC (mrcHigh null, upfront shown on the bar). Single-observation
// marker until daily history accumulates, never a fake span.
export function channelOffers(channels) {
  const offers = [];
  for (const [account, section] of Object.entries(channels?.channels || {})) {
    const observed = parseDate(section.observedDate || channels?.observedDate);
    for (const c of section.offers || []) {
      offers.push({
        id: `ch-${account}-${c.model}-${c.category}`,
        carrier: account, brand: brandForModel(c.model, c.brand),
        model: cleanModel(c.model, brandForModel(c.model, c.brand)), category: c.category,
        credit: c.credit ?? null, monthly: c.monthly ?? null,
        retail: c.retailPrice ?? null, upfront: c.upfrontPrice ?? null,
        line: c.channelGroup === "NR" ? "언락"
          : c.requiresBroadband ? "인터넷 필수" : "선불",
        tierCredits: [null, null, null], tierLabels: ["해당 없음", "해당 없음", "해당 없음"],
        mrcHigh: null, econ: [],
        first: observed, last: observed,
        status: section.stale ? "stale_source" : "ongoing", seeded: true,
        segments: [],
        periodText: `${section.observedDate || channels?.observedDate || "미확인"} 단일 관측 (기간 이력 축적 전)${section.stale ? " · 이전 수집본" : ""}`,
        title: [c.headline, c.planCondition,
          c.parentCarrier ? `${c.parentCarrier} 하위` : null,
          c.statedEndDate ? `종료 ${c.statedEndDate}` : null].filter(Boolean).join(" · "),
        termMonths: c.termMonths ?? null, currency: "USD", record: null,
        sourceUrl: c.sourceUrl || section.source?.url || null,
        evidenceText: c.evidenceText || null, channelGroup: c.channelGroup,
        planCondition: c.planCondition || null, headline: c.headline || null,
        statedEndDate: c.statedEndDate || null,
        requiresBroadband: !!c.requiresBroadband,
        parentCarrier: c.parentCarrier || null,
      });
    }
  }
  return offers;
}

// Plan gate, said once: most "미적용" cells are not missing data — the
// offer itself is plan-gated (T-Mobile flagship $95+/mo Loaded only,
// Verizon UPG Ultimate only), so lower tiers have no amount by design.
function planGate(o) {
  const notes = (o.record?.eligibilityNotes || []).join(" ");
  const th = notes.match(/\$(\d+)\+\/mo/);
  if (th) return `$${th[1]}+ 요금제 전용`;
  if (/unlimited ultimate plan required/i.test(notes)) return "Ultimate 전용";
  const filled = ["H", "M", "L"].filter((t, i) => /^\d+$/.test(o.tierLabels?.[i] || ""));
  if (filled.length === 1) return `${filled[0]} 전용`;
  if (filled.length) return `${filled[filled.length - 1]} 이상`;
  return "상위 요금제 전용";
}

function barLabel(o) {
  // Bundle ETC: credit is for the bundled device, never phone MRC.
  if (o.isBundle)
    return `번들 ${o.benefitModel || "기기"} 최대 ${o.credit != null ? money(o.credit, 0, o.currency) : "미확인"} 할인`;
  if (o.isByod)
    return `BYOD Simplicity ${o.monthly != null ? `${money(o.monthly, 0, o.currency)}/mo` : "미확인"} · 번호이동 할인`;
  // Bar = MRC split by plan tier (H/M/L 각각), credit beside it:
  // "MRC H $95.56/$1,900 · M $100.56/$1,000 · L $94.45/$500".
  // Category/Condition live in their own columns.
  const mrc = o.mrcHigh != null ? `MRC ${money(o.mrcHigh, 2, o.currency)}` : null;
  if (o.tierLabels?.some((v) => v !== "해당 없음")) {
    const gated = o.tierLabels.some((v) => v === "미적용");
    const tiers = ["H", "M", "L"].map((t, i) => {
      const label = ["High", "Mid", "Low"][i];
      const e = (o.econ || []).find((x) => x.label === label);
      const v = o.tierLabels[i];
      if (v === "미적용" || v === "해당 없음") return null;
      const credit = /^\d+$/.test(v) ? money(+v, 0, o.currency) : v;
      return e?.totalMonthly != null
        ? `${t} ${money(e.totalMonthly, 2, o.currency)}/${credit}`
        : `${t} ${credit}`;
    }).filter(Boolean).join(" · ");
    return [`MRC ${tiers}`, gated ? planGate(o) : null].filter(Boolean).join(" · ");
  }
  if (o.category === "참고") {
    return o.netPrice != null
      ? `실구매 ${money(o.netPrice, 2, o.currency)} · 월 ${money(o.monthly, 2, o.currency)} (24개월)`
      : `감정가 최대 ${o.credit != null ? money(o.credit, 0, o.currency) : "미확인"}`;
  }
  // Canada return-type / channel cards state monthly + buyout, not tiers.
  const credit = o.upfront != null ? `일시불 ${money(o.upfront, 2, o.currency)}${o.credit != null ? ` · 할인 ${money(o.credit, 0, o.currency)}` : ""}`
    : o.credit != null ? money(o.credit, 0, o.currency)
    : o.monthly != null ? `${money(o.monthly, 2, o.currency)}/mo${o.buyout != null ? ` · buyout ${money(o.buyout, 0, o.currency)}` : ""}`
    : "미확인";
  return [mrc, credit].filter(Boolean).join(" · ");
}


// Promotion detail + crawl evidence: conditions as collected, the source
// URL and date, the raw card/terms text excerpt, and the collector's own
// screenshot of the offer dialog where one was captured (AT&T/T-Mobile
// detail dialogs are screenshotted every run into public/*-evidence/).
function evidenceImages(o) {
  // Ordered candidates: per-offer detail capture first, then the grid
  // capture from the same run, so Verizon offers show a real screenshot
  // instead of "캡처 이미지 없음".
  const out = [];
  const shot = o.record?.legacy?.detailScreenshot;
  if (shot) out.push(RAW_BASE + shot.replace(/^\.\//, ""));
  const offerId = o.record?.legacy?.offerId;
  if (offerId && o.carrier === "AT&T") out.push(`${RAW_BASE}att-evidence/details/${offerId}-expanded.jpg`);
  if (o.carrier === "AT&T") out.push(`${RAW_BASE}att-evidence/${(o.brand || "").toLowerCase()}-grid.jpg`);
  if (offerId && o.carrier === "T-Mobile") out.push(`${RAW_BASE}tmobile-evidence/details/${offerId}.jpg`);
  if (o.carrier === "T-Mobile") out.push(`${RAW_BASE}tmobile-evidence/${(o.brand || "").toLowerCase()}-grid.jpg`);
  const promoId = o.record?.legacy?.promotionId;
  if (o.carrier === "Verizon") {
    if (promoId) out.push(`${RAW_BASE}grid-evidence/details/${promoId}.jpg`);
    out.push(`${RAW_BASE}grid-evidence/all-brands-grid.jpg`);
  }
  return out;
}
// ---- plain-Korean explanation of an offer, generated from data fields ----
// The raw English terms stay on the right as crawl evidence; this side
// explains what they mean. Only recorded fields are used: anything the
// public page did not state is said to be 미확인, never invented, and
// internal collector notes (grid/API provenance) never reach the screen.
// English pillar stays the main label; Korean gloss auxiliary beside it.
const LINE_KO = {
  NEW_PORT: "NEW Port-in (신규가입·번호이동)",
  NEW_NON_PORT: "NEW Non-Port (신규가입·새 번호)",
  NEW: "NEW (신규가입)",
  AAL_PORT: "AAL Port-in (회선추가·번호이동)",
  AAL_NON_PORT: "AAL Non-Port (회선추가·새 번호)",
  AAL: "AAL (회선추가)",
  UPG: "UPG (기기변경)", UPG_NON_HPU: "UPG Non-HPU (기기변경)",
  BYOD_PLUS: "BYOD+ (기기 그대로·회선만)", PORT_IN: "Port-in (번호이동)",
};
// Why a plan sits in its tier, in two items only: premium-data amount
// and hotspot amount, from the crawled plan catalog. Nothing else.
function planCore(plan) {
  if (!plan) return "";
  const prem = plan.premiumData || "", hot = plan.hotspot || "";
  // Concrete data terms, not "프리미엄 무제한": cap amount and what
  // happens after it (deprioritization / speed cap), from the catalog.
  let premTxt = null;
  const premGb = prem.match(/(\d+)GB/);
  if (/can't slow by usage/i.test(prem)) premTxt = "데이터 무제한 · 사용량 감속 없음";
  else if (/no on-device cap|no cap stated/i.test(prem)) premTxt = "데이터 무제한 · 감속 상한 없음";
  else if (/unlimited premium/i.test(prem)) premTxt = "프리미엄 데이터 무제한 · 감속 없음";
  else if (/500GB\/mo then 4Mbps/i.test(prem) && /unlimited/i.test(prem)) premTxt = "데이터 무제한 · 500GB 후 4Mbps";
  else if (/may slow when congested/i.test(prem)) premTxt = "혼잡 시 감속 · UW 25Mbps 상한";
  else if (premGb) premTxt = `고속 ${premGb[1]}GB 후 혼잡 시 감속 가능`;
  const hotGb = hot.match(/(\d+)GB/);
  const hotAfter = hot.match(/then (?:unlimited )?(\d+(?:\.\d+)?(?:Kbps|Mbps)|3G)/i);
  const hotTxt = /not included/i.test(hot) ? "핫스팟 없음"
    : /unlimited at 3g/i.test(hot) ? "핫스팟 3G 속도만"
    : hotGb ? `핫스팟 ${hotGb[1]}GB${hotAfter ? ` 후 ${hotAfter[1]}` : ""}` : null;
  const bits = [premTxt, hotTxt].filter(Boolean);
  return bits.length ? ` — ${bits.join(" · ")}` : "";
}
const CATEGORY_KO = {
  "T/I": "반납 크레딧",
  EIP: "할부 할인",
  CRM: "대상 전용",
  ETC: "기타",
  "참고": "제조사 참고값",
};
const cleanPlanName = (n = "") => n.replace(/\s*\(planId[^)]*\)/g, "").trim();

export function explainOffer(o, country) {
  const r = o.record;
  const cur = o.currency || "USD";
  const rows = [];
  const add = (label, text) => { if (text) rows.push([label, text]); };
  const creditTxt = o.credit != null ? `최대 ${money(o.credit, 0, cur)}` : null;
  const termTxt = o.termMonths ? `${o.termMonths}개월` : null;
  const pt = (o.periodText || "").replace(/ · 관측 시작 전부터 진행 중| \(기간 이력 축적 전\)/g, "");

  if (r) {
    // What the customer actually has to DO, first: trade in, just buy
    // on installment, add a companion device, or bring their own.
    const ti0 = r.tradeIn || {};
    add("할 일", o.isBundle
      ? `폰 개통 시 번들 기기(${o.benefitModel || "태블릿/워치"}) 할인 · 번들 기기 동시구매 · 반납 불필요`
      : o.isByod
        ? "내 기기 그대로 사용 · 번호이동 + Simplicity 개통 · 새 기기 구매/반납 없음"
        : ti0.required
          ? "기기 반납 + 개통 (반납 조건 아래)"
          : o.category === "EIP"
            ? "반납 불필요 · 할부 개통만"
            : o.category === "ETC"
              ? `요금제/혜택 할인 (${o.title || "ETC"}) · 기기 반납 불필요`
              : null);
    // Benefit headline from category + recorded credit/monthly/retail.
    const bits = [];
    if (o.isBundle) {
      bits.push(`번들 기기 ${o.benefitModel || ""} 최대 ${o.credit != null ? money(o.credit, 0, cur) : "미확인"} 할인`);
      if (termTxt) bits.push(`${termTxt} 분할 차감`);
      bits.push("폰 가격 할인 아님");
    } else if (o.isByod) {
      bits.push(`Simplicity ${o.monthly != null ? `${money(o.monthly, 0, cur)}/mo` : "미확인"} (AutoPay + 번호이동 할인 적용)`);
      bits.push("기기 할인 아님 · 요금 할인");
    } else {
      if (creditTxt) bits.push(`${CATEGORY_KO[o.category] || o.category} ${creditTxt}`);
      if (termTxt && o.credit != null) bits.push(`${termTxt} 분할 차감`);
      if (o.monthly != null) bits.push(`기기 월 ${money(o.monthly, 2, cur)}`);
      if (o.retail != null) bits.push(`출고가 ${money(o.retail, 2, cur)}`);
    }
    add("혜택", bits.length ? bits.join(" · ") : o.title);

    // Per-plan-tier amounts: the same fact the English terms repeat three
    // times, said once per tier with the plan name and the MRC total.
    const tierLines = (r.planTiers || []).map((t, i) => {
      const e = (o.econ || []).find((x) => x.label === t.label);
      const dev = e?.deviceMonthly ?? t.monthly;
      return {
        plan: cleanPlanName((t.planNames || [])[0] || t.label).replace(/^AT&T |^Verizon |^T-Mobile /, ""),
        tier: t.label,
        planMonthly: e?.planMonthly != null ? money(e.planMonthly, 0, cur) : "—",
        credit: t.credit != null ? money(t.credit, 0, cur) : (o.tierLabels?.[i] === "미적용" ? "—" : (o.tierLabels?.[i] || "미확인")),
        device: t.credit != null && dev != null ? money(dev, 2, cur) : "—",
        mrc: e?.totalMonthly != null ? money(e.totalMonthly, 2, cur) : "—",
        core: planCore(e?.plan).replace(/^ — /, ""),
      };
    });
    if (tierLines.length) rows.push(["요금제별", { tierTable: tierLines }]);
    else {
      // Off-ladder / named-plan offers (Simplicity, segment plans, ETC):
      // name the required plan once, without planId variants.
      const names = [...new Set((r.matchedPlans || []).map((m) => cleanPlanName(m.name)))];
      if (names.length) add("요금제", names.join(", ")
        + `${(r.matchedPlans || []).some((m) => !m.tier) ? " (사다리 밖)" : ""}`);
      else if ((r.eligibilityNotes || []).some((n) => /^any plan/i.test(n)))
        add("요금제", "제한 없음");
    }
    // Plan-price threshold wording (T-Mobile "$95+/mo w/AutoPay", AT&T
    // "starting at $60/mo") translated once, not repeated per tier.
    const notes = r.eligibilityNotes || [];
    const th = notes.join(" ").match(/\$(\d+)\+?\/mo/);
    if (th && tierLines.length)
      add("요금제 조건", `AutoPay 월 $${th[1]}+`);
    else if (tierLines.length && o.tierLabels?.some((v) => v === "미적용"))
      add("요금제 조건", `${planGate(o)} · 하위 요금제는 이 오퍼 적용 안 됨`);

    const lines = [...new Set((r.lineActions || []).map((a) => LINE_KO[a]).filter(Boolean))];
    add("Line", lines.length ? lines.join(" · ") : "미확인");

    const ti = r.tradeIn || {};
    if (ti.required) {
      // Which models to trade in, not value bands: summarize the
      // eligible-device list by family/generation; anchor devices
      // (T-Mobile terms) name the model per credit directly.
      const summarize = (devs) => {
        if (!devs?.length) return null;
        if (devs.length <= 3) return devs.join(", ");
        const fam = (re, label) => {
          const ns = devs.map((d) => d.match(re)?.[1]).filter(Boolean).map(Number);
          return ns.length ? `${label} ${Math.min(...ns)}~${Math.max(...ns)}` : null;
        };
        const bits = [fam(/iphone (\d+)/i, "iPhone"), fam(/galaxy s(\d+)/i, "Galaxy S"),
          fam(/galaxy z (?:fold|flip)(\d+)/i, "Galaxy Z"), fam(/galaxy a(\d+)/i, "Galaxy A"),
          fam(/pixel (\d+)/i, "Pixel")].filter(Boolean);
        return `${bits.length ? bits.join(" · ") + " 등 " : ""}총 ${devs.length}종`;
      };
      const gens = (ti.generationTiers || [])
        .map((g) => {
          const amt = (g.amountsByPlanTier || []).find((v) => v != null);
          const devs = summarize(g.eligibleDevices);
          if (!devs) return null;
          return `${amt != null ? `${money(amt, 0, cur)}: ` : `${g.label}: `}${devs}`;
        }).filter(Boolean);
      const anchors = notes.find((n) => /trade-in device amounts/i.test(n));
      const anchorAmts = anchors && !gens.length
        ? [...anchors.matchAll(/\$[\d,]+/g)].map((m) => m[0]) : [];
      add("반납", ["필수", ti.anyCondition ? "상태 무관" : null,
        gens.length ? gens.join(" / ") : null,
        // AT&T terms publish no eligible-model list, only appraised
        // -value bands; say so plainly instead of listing bands.
        anchorAmts.length
          ? `대상 모델 목록 약관 비공개 · 감정가 ${anchorAmts[anchorAmts.length - 1]} 이상이면 최대 크레딧 구간`
          : null,
      ].filter(Boolean).join(" · "));
    } else if (ti.required === false) {
      add("반납", "불필요");
    }

    const cautions = [];
    if (r.legacy?.picksRequired)
      cautions.push(`Picks ${r.legacy.picksRequired}개 사용`);
    const fees = r.legacy?.fees || {};
    if (fees.deviceConnectionCharge != null)
      cautions.push(`연결 수수료 ${money(fees.deviceConnectionCharge, 0, cur)} 별도`);
    if (fees.activationUpgradeFee != null)
      cautions.push(`개통 수수료 ${money(fees.activationUpgradeFee, 0, cur)} 별도`);
    if (notes.some((n) => /only one switch-type discount per line/i.test(n)))
      cautions.push("전환 할인 회선당 1개");
    if (notes.some((n) => /headline credit unresolved/i.test(n)))
      cautions.push("크레딧 총액 미확인");
    add("주의", cautions.join(" · "));

    add("기간", [
      termTxt && o.credit != null ? `${termTxt} 분할` : null,
      r.endDate ? `종료 ${r.endDate}` : pt ? `종료일 없음 · ${pt}` : null,
    ].filter(Boolean).join(" · "));
  } else if (country === "CA" && o.card) {
    const c = o.card, rp = c.returnProgram || {}, keep = c.keepProgram || {};
    const keepMonthly = keep.monthly ?? c.keepMonthly;
    add("혜택", rp.monthly != null
      ? `${rp.name || "반납형"} ${rp.termMonths || 24}개월 · 기기 월 ${money(rp.monthly, 2, cur)}`
        + `${c.planMonthlyFrom != null ? ` · 요금제 ${money(c.planMonthlyFrom, 0, cur)}+ · 합계 월 ${money(rp.monthly + c.planMonthlyFrom, 2, cur)}+` : ""}`
      : keepMonthly != null ? `소유형 · 기기 월 ${money(keepMonthly, 2, cur)}` : null);
    if (rp.monthly != null)
      add("반납", `종료 시 반납 또는 buyout ${rp.buyout != null ? money(rp.buyout, 2, cur) : "미확인"}`);
    if (keepMonthly != null && rp.monthly != null)
      add("소유형", `기기 월 ${money(keepMonthly, 2, cur)}`);
    if (c.upfrontSavings > 0)
      add("할인", `upfront savings ${money(c.upfrontSavings, 0, cur)}`);
    if (o.retail != null) add("출고가", money(o.retail, 2, cur));
    add("기간", `종료일 없음 · ${pt}`);
  } else if (o.channelGroup) {
    const bits = [];
    if (o.upfront != null) bits.push(`일시불 ${money(o.upfront, 2, cur)}`);
    if (o.credit != null) bits.push(`할인 ${money(o.credit, 0, cur)}`);
    if (o.monthly != null) bits.push(`기기 월 ${money(o.monthly, 2, cur)}${termTxt ? ` × ${termTxt}` : ""}`);
    if (o.retail != null) bits.push(`정가 ${money(o.retail, 2, cur)}`);
    add("혜택", bits.length ? bits.join(" · ") : null);
    const cond = [];
    if (o.parentCarrier) cond.push(`${o.parentCarrier} 하위`);
    if (o.requiresBroadband) cond.push("인터넷 필수");
    const pc = o.planCondition || "";
    if (/switch|port/i.test(pc)) cond.push("번호이동 필수");
    if (/trade-in/i.test(pc)) cond.push("반납 필수");
    const prepay = pc.match(/prepay for (\d+) months/i);
    if (prepay) cond.push(`요금제 ${prepay[1]}개월 선납`);
    const planName = pc.match(/on (?:a |our )?([A-Z][A-Za-z ]*?(?:Unlimited|Plan)[A-Za-z ]*?)(?: plan)?(?:\.| when| Find|$)/)
      || pc.match(/of our ([A-Z][A-Za-z ]*?Plan)\b/);
    if (planName) cond.push(`${planName[1].trim()} 요금제`);
    const months = pc.match(/(\d+)-month .*?\(\$(\d+)\)/i) || pc.match(/(\d+)-month \$(\d+)/i);
    if (months) cond.push(`${months[1]}개월 $${months[2]} 요금제`);
    if (!cond.length && pc) cond.push(pc);
    add("조건", cond.join(" · "));
    add("기간", o.statedEndDate ? `종료 ${o.statedEndDate}` : `종료일 없음 · ${pt}`);
  } else if (o.category === "참고") {
    add("실구매가", o.netPrice != null
      ? `출고가 ${money(o.retail, 2, cur)} − 감정가 최대 ${money(o.credit, 0, cur)} = ${money(o.netPrice, 2, cur)} · 24개월 월 ${money(o.monthly, 2, cur)}`
      : `감정가 최대 ${creditTxt || "미확인"} · 출고가 미확인이라 실구매가 미확인`);
    add("기간", pt);
  } else {
    // Ended history entities and anything else without a live record.
    add("혜택", `${CATEGORY_KO[o.category] || o.category}${creditTxt ? ` ${creditTxt}` : ""}`);
    add("기간", `${pt} · 종료 관측`);
  }

  const summary = o.isBundle
    ? `${o.carrier} ${displayModel(o.model)} 개통 시 번들 ${o.benefitModel || "기기"} 최대 ${o.credit != null ? money(o.credit, 0, cur) : "미확인"} 할인${termTxt ? ` · ${termTxt}` : ""}`
    : o.isByod
      ? `${o.carrier} BYOD · Simplicity ${o.monthly != null ? `${money(o.monthly, 0, cur)}/mo` : "미확인"} · 번호이동 할인`
      : `${o.carrier} ${vendorLabel(o.brand)} ${displayModel(o.model)} · ${o.category}`
    + `${creditTxt ? ` ${creditTxt}` : o.monthly != null ? ` 월 ${money(o.monthly, 2, cur)}` : o.upfront != null ? ` 일시불 ${money(o.upfront, 2, cur)}` : ""}`
    + `${termTxt && o.credit != null ? ` · ${termTxt}` : ""}`;
  return { rows, summary };
}

export function OfferDetail({ offer: o, country }) {
  const [imgIdx, setImgIdx] = useState(0);
  const r = o.record;
  const imgs = evidenceImages(o);
  const img = imgs[imgIdx] || null;
  const sourceUrl = r?.source?.url || o.sourceUrl;
  const observed = r?.observedDate || (country === "CA" ? o.periodText : null);
  const raw = r?.rawText || o.evidenceText;
  // Left: the offer explained in plain Korean from recorded fields.
  // Right: the crawl evidence itself (screenshot + raw terms text),
  // headed by a one-line Korean summary of what it proves.
  const { rows, summary } = explainOffer(o, country);
  return <div className="cal-offer-detail">
    <div className="cal-offer-evidence-wrap">
      <p className="cal-evidence-summary">{summary}</p>
    <details className="cal-dropdown cal-offer-evidence" open>
      <summary>크롤링 증거 {observed && <small>· 수집 {observed}</small>}</summary>
      {sourceUrl && <p><a href={sourceUrl} target="_blank" rel="noreferrer">출처 원본 페이지 ↗</a>
        {r?.source?.label && <span> {r.source.label}</span>}</p>}
      {img
        ? <a href={img} target="_blank" rel="noreferrer">
            <img src={img} alt="수집 시점 오퍼 상세 캡처" loading="lazy"
              onError={() => setImgIdx(imgIdx + 1)} /></a>
        : <p className="cal-evidence-none">캡처 이미지 없음 — 아래 원본 텍스트가 증거</p>}
      {raw && <pre className="cal-raw-text">{raw.slice(0, 1200)}</pre>}
    </details>
    </div>
    <details className="cal-dropdown cal-offer-conditions" open>
      <summary>프로모션 설명</summary>
      {rows.length
        ? <dl className="cal-explain">{rows.map(([label, text], i) =>
            <div key={i} className={text?.tierTable ? "cal-explain-wide" : ""}><dt>{label}</dt><dd>{text?.tierTable
              ? <table className="cal-tier-table"><colgroup><col style={{width:"44%"}}/><col style={{width:"11%"}}/><col style={{width:"15%"}}/><col style={{width:"14%"}}/><col style={{width:"16%"}}/></colgroup><thead><tr>
                  <th>요금제</th><th>월액</th><th>크레딧</th><th>기기</th><th>MRC</th>
                </tr></thead><tbody>
                {text.tierTable.map((t) => <tr key={t.tier}>
                  <td>{t.plan}<small>{t.tier}{t.core ? ` · ${t.core}` : ""}</small></td><td>{t.planMonthly}</td>
                  <td>{t.credit}</td><td>{t.device}</td><td><b>{t.mrc}</b></td>
                </tr>)}
                </tbody></table>
              : text}</dd></div>)}</dl>
         : <p>미확인</p>}
    </details>
  </div>;
}

export function CalendarView({ deep, status, catalog, manufacturer, canada, channels, history, country, onCountryChange }) {
  const [carriers, setCarriers] = useState(() => [country === "CA" ? "Bell" : "AT&T"]); // default: one account only (AT&T first), null = all
  const [brand, setBrand] = useState("삼성+애플"); // default: AT&T account, Samsung+Apple side by side by price
  const [category, setCategory] = useState("All");
  const [statusFilter, setStatusFilter] = useState("ongoing");
  const [majorOnly, setMajorOnly] = useState(false); // default: every model shown (A series included)
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(null);
  const [planPanel, setPlanPanel] = useState(null); // tier econ whose plan benefits show in the right panel
  const [panelOpen, setPanelOpen] = useState(true); // left panel: open by default at narrow 188px, toggle to collapse
  const [colW, setColW] = useState(DEFAULT_COL_W); // drag header edges to resize each column
  const LEFT_W = Object.values(colW).reduce((a, b) => a + b, 0);
  const startResize = (key) => (e) => {
    e.preventDefault();
    const x0 = e.clientX, w0 = colW[key];
    const move = (ev) => setColW((w) => ({ ...w, [key]: Math.max(44, w0 + ev.clientX - x0) }));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const colHead = (key, label) => (
    <span key={key} className="cal-colhead" style={{ width: colW[key] }}>{label}
      <i className="cal-col-resize" onPointerDown={startResize(key)} title="드래그로 너비 조절" /></span>);

  const allOffers = useMemo(
    () => (country === "CA" ? caOffers(canada)
      : [...usOffers(deep, catalog, manufacturer, history), ...channelOffers(channels)]),
    [country, deep, catalog, manufacturer, canada, channels, history]);
  const carrierNames = useMemo(() => [...new Set(allOffers.map((o) => o.carrier))], [allOffers]);
  const brands = useMemo(() => ["삼성+애플", "All", ...new Set(allOffers.map((o) => o.brand))], [allOffers]);

  const filtered = allOffers.filter((o) => {
    const q = query.trim().toLowerCase();
    const major = /s26|z fold8|z flip8|galaxy a\d+|iphone 1[78]|iphone air|iphone duo|pixel 11|razr/i.test(o.model);
    return (!majorOnly || major)
      && (!carriers || carriers.includes(o.carrier))
      // BYOD is a carrier plan offer with no device brand; it must not
      // vanish under the default SS+Co.A brand filter.
      && (brand === "All" || (brand === "삼성+애플" ? (o.brand === "Samsung" || o.brand === "Apple" || o.isByod) : o.brand === brand))
      && (category === "All" || o.category === category)
      && (statusFilter === "all" || o.status === "ongoing")
      && (!q || `${o.carrier} ${o.brand} ${o.model} ${o.category} ${o.title || ""}`.toLowerCase().includes(q));
  });

  // Timeline window: Monday-aligned weeks covering observed periods, capped
  // at ~11 weeks, with one future week so ongoing bars show continuation.
  const { start, weeks, today } = useMemo(() => {
    const lasts = allOffers.map((o) => o.last).filter(Boolean);
    const firsts = allOffers.map((o) => o.first).filter(Boolean);
    const anchor = lasts.length ? Math.max(...lasts) : Date.now();
    // Axis ends with the current week: no future weeks, so bars never
    // look like they run into dates we have not observed yet.
    const end = mondayOf(anchor) + 7 * DAY;
    // Axis starts at the observation start (modal firstSeen = first
    // regular collection day), not weeks before it. Seeded legacy
    // snapshots with older dates must not drag in empty pre-observation
    // weeks (W48 when observation began 12-19).
    const freq = new Map();
    for (const t of firsts) freq.set(t, (freq.get(t) || 0) + 1);
    const modeFirst = firsts.length
      ? [...freq.entries()].sort((a, b) => b[1] - a[1])[0][0] : anchor - 14 * DAY;
    let begin = mondayOf(modeFirst);
    if (end - begin > 77 * DAY) begin = end - 77 * DAY;
    if (end - begin < 21 * DAY) begin = end - 21 * DAY;
    const list = [];
    for (let t = begin; t < end; t += 7 * DAY) list.push(t);
    return { start: begin, weeks: list, today: anchor };
  }, [allOffers]);
  const totalDays = weeks.length * 7;
  const scrollRef = useRef(null);
  const [scrollW, setScrollW] = useState(0);
  useEffect(() => {
    const el = scrollRef.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setScrollW(el.clientWidth));
    ro.observe(el); setScrollW(el.clientWidth);
    return () => ro.disconnect();
  }, []);
  const dayW = scrollW > LEFT_W + totalDays * DAY_W
    ? Math.floor((scrollW - LEFT_W) / totalDays) : DAY_W;
  const x = (t) => Math.max(0, Math.min(totalDays, (t - start) / DAY)) * dayW;

  // Group into carrier x brand x model x category rows with lane packing.
  const rows = useMemo(() => {
    const map = new Map();
    for (const o of filtered) {
      if (/^(iphone|galaxy|samsung|apple)$/i.test(o.model.trim())) continue;
      const condition = o.line || "미확인";
      const key = `${o.carrier}|${o.brand}|${o.model}|${o.category}|${condition}`;
      if (!map.has(key)) map.set(key, { key, carrier: o.carrier, brand: o.brand, model: o.model, category: o.category, categoryLabel: o.categoryLabel || o.category, condition, offers: [] });
      map.get(key).offers.push(o);
    }
    const carrierRank = (c) => { const i = [...US_CARRIERS, ...STR_ACCOUNTS, ...NR_ACCOUNTS, ...CA_CARRIERS].indexOf(c); return i < 0 ? 9 : i; };
    const catRank = (c) => CATEGORIES.indexOf(c);
    // Model retail price (max observed across carriers/offers) drives the
    // price-descending order; models without a known retail sink to the
    // bottom of their group, never sorted by an invented price.
    for (const row of map.values()) {
      row.modelGroup = groupOf(row.brand, row.model);
      // Row retail is this carrier's own price, never the max across
      // carriers/manufacturer-direct (Samsung.com 1TB $1,650 must not
      // label the AT&T row whose detail says $1,400.04).
      const own = row.offers.map((o) => o.retail).filter((v) => v != null);
      row.retail = own.length ? Math.min(...own) : null;
      row.group = modelOrder(row.brand, row.model);
      row.seg = segOf(row.brand, row.model);
    }
    const brandRank = (b) => b === "Samsung" ? 0 : b === "Apple" ? 1 : 2;
    // Brand blocks (2026-12-31 user direction): all SS models first
    // (Z(N) -> S(N) -> FE -> A -> 기타), then all Co.A models in the
    // same series order, then other brands. No SS/Co.A interleaving.
    const condRank = (c) => {
      const order = ["NEW Port-in", "AAL Port-in", "NEW Non-Port", "AAL Non-Port", "NEW", "AAL", "UPG", "BYOD+"];
      const i = order.findIndex((k) => c.startsWith(k));
      return i < 0 ? 99 : i;
    };
    const list = [...map.values()].sort((a, b) =>
      brandRank(a.brand) - brandRank(b.brand)
      || a.seg.rank - b.seg.rank
      || a.group.section - b.group.section
      || a.group.rank - b.group.rank
      || generationCohort(b.model) - generationCohort(a.model)
      || (b.retail ?? -1) - (a.retail ?? -1)
      || tierRank(a.model) - tierRank(b.model)
      || a.model.localeCompare(b.model)
      || carrierRank(a.carrier) - carrierRank(b.carrier)
      || catRank(a.category) - catRank(b.category)
      || condRank(a.condition) - condRank(b.condition)
      || a.condition.localeCompare(b.condition));
    for (const row of list) {
      const seen = new Set();
      row.offers = row.offers.filter((o) => {
        const k = `${o.credit}|${o.monthly}|${o.line}|${o.first}|${o.last}|${o.status}`;
        if (seen.has(k)) return false;
        seen.add(k); return true;
      });
      row.offers.sort((a, b) => (b.credit || 0) - (a.credit || 0));
      const laneEnds = [];
      for (const o of row.offers) {
        const s = o.first ?? start, e = (o.last ?? today) + DAY;
        let lane = laneEnds.findIndex((end) => end <= s);
        if (lane < 0) { lane = laneEnds.length; laneEnds.push(e); } else laneEnds[lane] = e;
        o._lane = lane;
      }
      row.lanes = Math.max(1, laneEnds.length);
      // Hover anywhere on the line shows the full, untruncated line:
      // account · Vendor · model · category · condition · retail,
      // then every offer on the row with its label and period.
      row.hover = [
        `${row.carrier} · ${vendorLabel(row.brand)} · ${displayModel(row.model)}`,
        `${row.category === "T/I" ? "Trade-in" : row.categoryLabel || row.category} · ${row.condition}`,
        row.retail != null ? `출고가 ${money(row.retail, 0, row.offers[0]?.currency || "USD")}` : "출고가 미확인",
        ...row.offers.map((o) => `${barLabel(o)} · ${o.periodText}`),
      ].join("\n");
    }
    return list;
  }, [filtered, allOffers, start, today]);

  // Executive summary cards for the selected account. Counts are promotion
  // entities (by-model expansion deduplicated), never model-expanded rows.
  const summary = useMemo(() => {
    const inAccount = (o) => !carriers || carriers.includes(o.carrier);
    const entityKey = (o) => o.id.split("::")[0];
    const ongoing = new Map(), fresh = new Map(), ended = new Map();
    for (const o of allOffers) {
      if (!inAccount(o)) continue;
      const k = entityKey(o);
      if (o.status === "ongoing") ongoing.set(k, o);
      if (!o.seeded && o.first != null && o.first >= today - 6 * DAY && o.first <= today) fresh.set(k, o);
      if (o.status !== "ongoing" && o.last != null && o.last >= today - 6 * DAY && o.last <= today) ended.set(k, o);
    }
    const bestMrc = (modelRe) => {
      const vals = allOffers.filter((o) => inAccount(o) && o.status === "ongoing"
        && (o.category === "T/I" || o.category === "EIP") && modelRe.test(o.model) && o.mrcHigh != null)
        .map((o) => o.mrcHigh);
      return vals.length ? Math.min(...vals) : null;
    };
    const samsungMrc = bestMrc(/galaxy s26 ultra/i);
    const appleMrc = bestMrc(/iphone 18 pro max/i);
    const bestCredit = (re) => {
      const vals = allOffers.filter((o) => inAccount(o) && o.status === "ongoing"
        && re.test(o.model) && o.credit != null).map((o) => o.credit);
      return vals.length ? Math.max(...vals) : null;
    };
    const samsungCredit = bestCredit(/galaxy s26 ultra|galaxy z fold8/i);
    const appleCredit = bestCredit(/iphone 18 pro max|iphone duo/i);
    const maxCredit = [...ongoing.values()]
      .filter((o) => o.credit != null || o.saveOverTerm != null)
      .sort((a, b) => (b.credit ?? b.saveOverTerm) - (a.credit ?? a.saveOverTerm))[0] || null;
    // Prepaid/NR channels state upfront prices, not credits: summarize
    // on that basis instead of 미확인/해당 오퍼 없음.
    const upfrontOffers = [...ongoing.values()].filter((o) => o.upfront != null);
    const bestUpfront = upfrontOffers.length
      ? [...upfrontOffers].sort((a, b) => a.upfront - b.upfront)[0] : null;
    const freeCount = upfrontOffers.filter((o) => o.upfront === 0).length;
    return {
      account: carriers?.length === 1 ? carriers[0] : "전체 어카운트",
      ongoing: ongoing.size, fresh: fresh.size, ended: ended.size,
      samsungMrc, appleMrc, samsungCredit, appleCredit,
      gap: samsungMrc != null && appleMrc != null ? Math.round((samsungMrc - appleMrc) * 100) / 100 : null,
      maxCredit, bestUpfront, freeCount,
    };
  }, [allOffers, carriers, today]);

  const toggleCarrier = (c) => {
    const current = carriers || carrierNames;
    const next = current.includes(c) ? current.filter((x) => x !== c) : [...current, c];
    setCarriers(next.length === carrierNames.length ? null : next);
  };
  const staleCarriers = country === "US"
    ? US_CARRIERS.filter((c) => deep?.[c]?.meta?.stale) : [];
  const snapshotDates = country === "US"
    ? US_CARRIERS.map((c) => `${c} ${deep?.[c]?.meta?.snapshotDate || "미확인"}`).join(" · ")
    : `캐나다 ${canada?.observedDate || "미확인"} · CAD · 24개월 반납형 기준`;

  if (country === "US" && !deep) return <div className="overview-loading">딥 데이터 로딩 중…</div>;
  if (country === "CA" && !canada) return <div className="overview-loading">캐나다 데이터 로딩 중… (다음 수집 후 표시)</div>;

  return <section className={`cal-shell ${panelOpen ? "panel-open" : "panel-closed"} ${selected ? "detail-open" : ""}`}>
    <aside className="cal-filters">
      <button className="cal-panel-toggle" onClick={() => setPanelOpen(!panelOpen)}
        aria-expanded={panelOpen} title={panelOpen ? "필터 패널 접기" : "필터 패널 펼치기"}>
        {panelOpen ? "◀ 접기" : "☰ 필터"}</button>
      <div className="cal-country" role="tablist" aria-label="국가">
        <button className={country === "US" ? "active" : ""} onClick={() => { onCountryChange("US"); setCarriers(["AT&T"]); setSelected(null); }}>{panelOpen ? "🇺🇸 미국" : "US"}</button>
        <button className={country === "CA" ? "active" : ""} onClick={() => { onCountryChange("CA"); setCarriers(["Bell"]); setSelected(null); }}>{panelOpen ? "🇨🇦 캐나다" : "CA"}</button>
      </div>
      {panelOpen && <>
      <h3>FILTERS</h3>
      <p className="cal-filter-label">어카운트 (기본 1개만 표시)</p>
      {(country === "US" ? ACCOUNT_GROUPS : [{ label: "캐나다", accounts: carrierNames }]).map((g) => {
        // STR/NR groups stay visible even before the first channel
        // collection lands (channels.json absent): hiding the group made
        // it look like the channels do not exist. Zero-count accounts
        // show as 수집 대기 instead of disappearing.
        return <div key={g.label}>
          <p className="cal-filter-sublabel">{g.label}</p>
          <div className="cal-chip-row cal-account-row">
            {g.accounts.map((c) => {
              const n = allOffers.filter((o) => o.carrier === c).length;
              return <button key={c} disabled={!n}
                className={`${carriers?.length === 1 && carriers[0] === c ? "active" : ""} ${n ? "" : "cal-chip-empty"}`}
                title={n ? c : `${c} 수집 대기 (다음 수집 후 표시)`}
                onClick={() => { setCarriers([c]); setSelected(null); }}>{c} <small>{n || "수집 대기"}</small></button>;
            })}
          </div>
        </div>;
      })}
      <div className="cal-chip-row cal-account-row">
        <button className={!carriers ? "active" : ""}
          onClick={() => { setCarriers(null); setSelected(null); }}>전체</button>
      </div>
      <p className="cal-filter-label">브랜드</p>
      <div className="cal-chip-row">{brands.map((b) => <button key={b}
        className={brand === b ? "active" : ""} onClick={() => setBrand(b)}>{b === "삼성+애플" ? "SS+Co.A" : vendorLabel(b)}</button>)}</div>
      <p className="cal-filter-label">카테고리</p>
      <div className="cal-chip-row">{["All", ...CATEGORIES].map((c) => <button key={c}
        className={category === c ? "active" : ""} onClick={() => setCategory(c)}>{c}</button>)}</div>
      <p className="cal-filter-label">모델 범위</p>
      <div className="cal-chip-row">
        <button className={!majorOnly ? "active" : ""} onClick={() => setMajorOnly(false)}>전체 모델</button>
        <button className={majorOnly ? "active" : ""} onClick={() => setMajorOnly(true)}>주요 모델</button>
      </div>
      <p className="cal-filter-label">상태</p>
      <div className="cal-chip-row">
        <button className={statusFilter === "ongoing" ? "active" : ""} onClick={() => setStatusFilter("ongoing")}>진행중</button>
        <button className={statusFilter === "all" ? "active" : ""} onClick={() => setStatusFilter("all")}>종료 포함</button>
      </div>
      <label className="cal-search"><Search size={13} />
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="모델 검색" /></label>
      <div className="cal-row-count"><strong>{rows.length}</strong> ROWS · 오퍼 {filtered.length}건</div>
      <div className="cal-legend">
        {CATEGORIES.map((c) => <span key={c}><i className={`cal-swatch cat-${c.replace("/", "")}`} />{c}</span>)}
      </div>
      </>}
    </aside>

    <div className="cal-main">
      <div className="cal-titlebar">
        <strong>{country === "US" ? "North America Promotion Calendar" : "Canada Promotion Calendar"}</strong>
        <span>{snapshotDates}</span>
        {staleCarriers.length > 0 && <em className="cal-stale"><AlertTriangle size={12} /> {staleCarriers.join(", ")} STALE 보존본</em>}
        {status?.generatedDate && country === "US" && <span>커버리지 {status.generatedDate}</span>}
      </div>

      <div className="cal-summary" aria-label="Executive summary">
        <div className="cal-summary-card hero">
          <small>{summary.account} · {summary.gap != null ? "플래그십 MRC 격차 (High)" : "플래그십 최대 크레딧"}</small>
          <strong>{summary.gap != null
            ? `삼성 ${summary.gap > 0 ? "+" : ""}${money(summary.gap, 2, country === "CA" ? "CAD" : "USD")}/mo`
            : summary.samsungCredit != null || summary.appleCredit != null
              ? `삼성 ${summary.samsungCredit != null ? money(summary.samsungCredit, 0) : "—"} · 애플 ${summary.appleCredit != null ? money(summary.appleCredit, 0) : "—"}`
              : summary.bestUpfront
                ? `${summary.bestUpfront.model} ${summary.bestUpfront.upfront === 0 ? "무료" : money(summary.bestUpfront.upfront, 2)}`
                : "해당 오퍼 없음"}</strong>
          <span>{summary.gap != null
            ? <>S26 Ultra {money(summary.samsungMrc, 2, country === "CA" ? "CAD" : "USD")}/mo vs iPhone 18 Pro Max {money(summary.appleMrc, 2, country === "CA" ? "CAD" : "USD")}/mo</>
            : summary.bestUpfront
              ? `일시불 기준${summary.freeCount ? ` · 무료 ${summary.freeCount}건` : ""} · ${summary.bestUpfront.line}`
              : "이 채널은 MRC 없음 · 크레딧/실구매가 기준"}</span>
        </div>
        <div className="cal-summary-card">
          <small>이번 주 변동 (관측)</small>
          <strong>신규 {summary.fresh} · 종료 {summary.ended}</strong>
          <span>최근 7일 관측 기준 · 관측 시작 전부터 있던 오퍼 제외</span>
        </div>
        <div className="cal-summary-card">
          <small>{summary.maxCredit ? "최대 크레딧 오퍼" : "최저 일시불 오퍼"}</small>
          <strong>{summary.maxCredit ? money(summary.maxCredit.credit ?? summary.maxCredit.saveOverTerm, 0, summary.maxCredit.currency)
            : summary.bestUpfront ? (summary.bestUpfront.upfront === 0 ? "무료" : money(summary.bestUpfront.upfront, 2)) : "미확인"}</strong>
          <span>{summary.maxCredit ? `${vendorLabel(summary.maxCredit.brand)} ${displayModel(summary.maxCredit.model)} · ${summary.maxCredit.category} · ${summary.maxCredit.line}${summary.maxCredit.credit == null ? " · 24개월 절감" : ""}`
            : summary.bestUpfront ? `${vendorLabel(summary.bestUpfront.brand)} ${displayModel(summary.bestUpfront.model)} · ${summary.bestUpfront.category} · ${summary.bestUpfront.line}${summary.freeCount ? ` · 무료 ${summary.freeCount}건` : ""}`
            : "크레딧 금액 미확인 (반납형 월액 기준)"}</span>
        </div>
        <div className="cal-summary-card">
          <small>진행 중 오퍼</small>
          <strong>{summary.ongoing}건</strong>
          <span>{summary.account} · 프로모션 실체 기준 (모델별 확장 제외)</span>
        </div>
        <div className="cal-summary-card">
          <small>수집 상태</small>
          <strong>{staleCarriers.length ? `${staleCarriers.join(", ")} STALE` : "정상"}</strong>
          <span>{snapshotDates}</span>
        </div>
      </div>

      <div className="cal-scroll" ref={scrollRef}>
        <div className="cal-grid" style={{ width: LEFT_W + totalDays * dayW, "--left-w": `${LEFT_W}px` }}>
          {/* gantt header */}
          <div className="cal-gantt-head cal-rowline">
            <div className="cal-left cal-colheads">
              {colHead("act", "Acct")}{colHead("seg", "Seg")}{colHead("model", "Model·Year")}
              {colHead("cat", "Category")}{colHead("cond", "Condition")}
            </div>
            {weeks.map((w) => <div key={w} className={`cal-week ${w <= today && today < w + 7 * DAY ? "current" : ""}`}
              style={{ width: 7 * dayW }}>W{isoWeek(w)}<small>{fmtDate(w).slice(5)}</small></div>)}
          </div>
          <div className="cal-day-head cal-rowline">
            <div className="cal-left cal-axis-label" />
            {Array.from({ length: totalDays }, (_, i) => {
              const t = start + i * DAY;
              const dow = new Date(t).getUTCDay();
              return <div key={i} title={fmtDate(t)}
                className={`cal-day ${dow === 1 ? "mon" : ""} ${dow === 0 || dow === 6 ? "weekend" : ""} ${t === today ? "today" : ""}`}
                style={{ width: dayW }}>
                <small>{"일월화수목금토"[dow]}</small>{new Date(t).getUTCDate()}
              </div>;
            })}
          </div>

          <div className="cal-body">
            <div className="cal-today" style={{ left: LEFT_W + x(today) + dayW / 2 }} title={`최신 관측 ${fmtDate(today)}`} />
            {rows.map((row) => (
              <div key={row.key} title={row.hover}
              className={`cal-row cal-rowline brand-${row.brand}`}
              style={{ height: Math.max(32, row.lanes * 29 + 8) }}>
              <div className="cal-left cal-rowlabel" title={row.hover}>
                <span className={`cal-act act-${row.carrier.replace(/[^a-z]/gi, "")}`} style={{ width: colW.act }}>{row.carrier}</span>
                <span className={`cal-seg seg-${row.brand}`} style={{ width: colW.seg }} title={row.hover}>{row.seg.label}</span>
                <span className="cal-model" style={{ width: colW.model }} title={row.hover}><span className="cal-model-name">{displayModel(row.model)}{yearBadge(row.model) && <b className={`cal-year-badge ${yearBadge(row.model).toLowerCase()}`}>{yearBadge(row.model)}</b>}</span>{row.retail != null && <small className="cal-model-price">{money(row.retail, 0, row.offers[0]?.currency || "USD")}</small>}</span>
                <span style={{ width: colW.cat }} title={row.hover}>{row.categoryLabel && row.categoryLabel !== row.category ? row.categoryLabel : categoryLabel(row.category)}</span>
                <span style={{ width: colW.cond }} title={row.hover}>{row.condition}</span>
              </div>
              <div className="cal-timeline" style={{ width: totalDays * dayW }}>
                {row.offers.flatMap((o) => {
                  const segs = o.segments?.length ? o.segments : [{ first: o.first, last: o.last }];
                  return segs.map((seg, si) => {
                    const single = seg.first === seg.last;
                    const left = x(seg.first ?? start);
                    // Observed period only: cap at the last observed day,
                    // never into the future. Single-observation markers
                    // stay one day wide (label may overflow, bar does not).
                    const segEnd = Math.min((seg.last ?? today) + DAY, today + DAY);
                    const label = si === 0 ? barLabel(o) : "↳ 재개";
                    const width = Math.max(single ? Math.max(dayW, 190) : Math.max(dayW, x(segEnd) - left), Math.min(360, label.length * 7.4 + 22));
                    const lastSeg = si === segs.length - 1;
                    return <button key={`${o.id}-${si}`}
                      className={`cal-bar cat-${o.category.replace("/", "")} ${single ? "single" : ""} ${o.status !== "ongoing" ? "ended" : ""} ${selected?.id === o.id ? "selected" : ""}`}
                      style={{ left, width, top: 4 + o._lane * 29 }}
                      title={`${row.carrier} · ${vendorLabel(row.brand)} · ${displayModel(row.model)} · ${o.category} · ${row.condition}\n${barLabel(o)}\n${o.periodText}${o.tierReasons ? `\n${o.tierReasons}` : ""}${o.previousIds?.length ? `\nID 교체 이력 ${o.previousIds.join(", ")} (기간 상속)` : ""}${o.title ? `\n${o.title}` : ""}`}
                      onClick={() => { setSelected(o); setPlanPanel(null); }}>
                      <span>{label}{lastSeg && o.status === "ongoing" && !single ? " ▸" : ""}{lastSeg && o.status !== "ongoing" ? " ■ 종료" : ""}</span>
                    </button>;
                  });
                })}
              </div>
            </div>))}
            {!rows.length && <p className="empty">조건에 맞는 프로모션이 없습니다. 필터를 넓혀보세요.</p>}
          </div>
        </div>
      </div>

    </div>

    {selected && <aside className="cal-detail cal-right-panel" aria-label="프로모션 상세">
        <div className="cal-detail-head">
          <strong>{selected.carrier} · {vendorLabel(selected.brand)} {displayModel(selected.model)} · {selected.categoryLabel || selected.category}</strong>
          <span>{selected.line} · {selected.periodText}</span>
          <button onClick={() => setSelected(null)}>닫기</button>
        </div>
        <div className={`cal-detail-layout ${planPanel ? "with-panel" : ""}`}>
        <div className="cal-detail-body">
          <div className="cal-detail-mrc">
            <small>{selected.isBundle ? `번들 기기 할인 (폰 MRC 아님)` : selected.isByod ? "BYOD 요금 (기기값 없음)" : country === "CA" ? "MRC (요금제 하한+반납형 월액, CAD)" : "MRC High (요금제+기기)"}</small>
            <strong>{selected.isBundle ? `${selected.benefitModel || "번들 기기"} 최대 ${selected.credit != null ? money(selected.credit, 0, selected.currency) : "미확인"}`
              : selected.isByod ? `${selected.monthly != null ? `${money(selected.monthly, 0, selected.currency)}/mo` : "미확인"}`
              : selected.mrcHigh != null ? `${money(selected.mrcHigh, 2, selected.currency)}/mo` : "미확인"}</strong>
            <span>{selected.isBundle ? "폰 개통 시 번들 기기 동시구매 · 반납 불필요" : selected.isByod ? "내 기기 그대로 · 번호이동 + Simplicity · 반납/구매 없음" : ""}{!selected.isBundle && !selected.isByod && selected.upfront != null ? `일시불 ${money(selected.upfront, 2, selected.currency)}` : ""}{selected.upfront != null && selected.credit != null && !selected.isBundle ? " · " : ""}{!selected.isBundle && !selected.isByod && selected.credit != null ? `크레딧 ${money(selected.credit, 0, selected.currency)}` : !selected.isBundle && !selected.isByod && selected.saveOverTerm != null ? `24개월 절감 ${money(selected.saveOverTerm, 2, selected.currency)}` : selected.upfront != null || selected.isBundle || selected.isByod ? "" : "크레딧 해당 없음"}
              {!selected.isByod && selected.monthly != null ? ` · 기기 ${money(selected.monthly, 2, selected.currency)}/mo` : ""}
              {selected.buyout != null ? ` · buyout ${money(selected.buyout, 2, selected.currency)}` : ""}
              {selected.planFrom != null ? ` · 요금제 ${money(selected.planFrom, 0, selected.currency)}+/mo` : ""}
              {selected.retail != null ? ` · 출고가 ${money(selected.retail, 2, selected.currency)}` : ""}
              {selected.termMonths ? ` · ${selected.termMonths}개월` : ""}</span>
          </div>
          {(selected.econ || []).map((e) =>
            <div key={e.label} className="cal-detail-tier">
              <small>{e.label} · {e.plan?.name || "요금제명 미확인"}</small>
              <strong>{e.totalMonthly != null ? `MRC ${money(e.totalMonthly, 2)}/mo`
                : e.tierState === "ineligible" ? "이 요금제 적용 안 됨"
                : e.tierState === "not_applicable" ? "해당 없음" : "MRC 미확인"}</strong>
              <span>요금제 {e.planMonthly != null ? money(e.planMonthly) : "미확인"} + 기기 {e.deviceMonthly != null ? money(e.deviceMonthly, 2) : e.tierState === "ineligible" ? "—" : e.tierState === "not_applicable" ? "해당 없음" : "미확인"}
                {e.creditTotal != null ? ` · 크레딧 ${money(e.creditTotal)}` : e.tierState === "ineligible" ? " · 상위 요금제 전용" : e.tierState === "not_applicable" ? "" : " · 크레딧 미확인"}</span>
              {e.plan && <button className={`cal-plan-open ${planPanel?.label === e.label ? "active" : ""}`}
                onClick={() => setPlanPanel(planPanel?.label === e.label ? null : e)}>
                요금제 혜택 {planPanel?.label === e.label ? "닫기" : "보기 ›"}</button>}
            </div>)}
        </div>
        {planPanel?.plan && <aside className="cal-plan-panel" aria-label="요금제 설명">
          <div className="cal-plan-panel-head">
            <div><small>{planPanel.label} 티어 요금제</small>
              <strong>{planPanel.plan.name}</strong></div>
            <button onClick={() => setPlanPanel(null)}>닫기</button>
          </div>
          <p className="cal-plan-panel-price">
            {planPanel.planMonthly != null ? `${money(planPanel.planMonthly)}/mo` : "월액 미확인"}
            <small> 1회선 AutoPay 기준{planPanel.plan.priceWithoutAutopay != null
              ? ` · AutoPay 없으면 ${money(planPanel.plan.priceWithoutAutopay)}` : ""}</small></p>
          <dl>
            {[["프리미엄 데이터", planPanel.plan.premiumData],
              ["핫스팟", planPanel.plan.hotspot],
              ["스트리밍", planPanel.plan.streaming],
              ["핵심 혜택", planPanel.plan.perks],
              ["국제", planPanel.plan.international],
              ["연결기기", planPanel.plan.connectedDevice],
              ["프로모션 자격", planPanel.plan.promoEligibility]]
              .filter(([, v]) => v).map(([k, v]) =>
                <div key={k}><dt>{k}</dt><dd>{v}</dd></div>)}
          </dl>
          {planPanel.plan.differentiator &&
            <p className="cal-plan-panel-diff"><b>인접 티어와 차이</b> {planPanel.plan.differentiator}</p>}
          {planPanel.vsLow &&
            <p className="cal-plan-panel-diff"><b>Low 대비</b> 요금제 +{money(planPanel.vsLow.planDeltaMonthly)}/mo
              · 크레딧 +{money(planPanel.vsLow.creditGain)}
              · 기간 순차이 {money(planPanel.vsLow.netDeltaTerm)}</p>}
          <p className="cal-plan-panel-mrc">이 오퍼 MRC {planPanel.totalMonthly != null
            ? `${money(planPanel.totalMonthly, 2)}/mo` : "미확인"}
            {planPanel.creditTotal != null ? ` · 크레딧 ${money(planPanel.creditTotal)}` : ""}</p>
        </aside>}
        </div>
        <OfferDetail key={selected.id} offer={selected} country={country} />
    </aside>}
  </section>;
}
