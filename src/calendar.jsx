import React, { Fragment, useEffect, useMemo, useState } from "react";
import { AlertTriangle, Search } from "lucide-react";
import { findPlan, tierEconomics } from "./plans.jsx";
import { T_MIX_PICKS, tierCell } from "./deep.jsx";
import { LAUNCHES, launchOf } from "./launches.js";
import { tivTrend } from "./tiv.jsx";

// North America Promotion Calendar view: dense work grid in the style of an
// internal promotion calendar. Rows are carrier x brand x model x category,
// bars are offers over their observed period (firstSeen ~ lastSeen from our
// daily runs; sites do not publish periods). Bar text carries the condition
// summary (credit / line action / H-M-L tier credits) and the High-tier MRC
// stays the biggest number in the detail strip. Unknown stays 미확인.

const DAY = 86400000;
const DAY_W = 20, DAY_W_MAX = 48; // px per day: wide screens keep days compact
const RANGES = [["14", "2주"], ["28", "4주"], ["all", "전체"]];
const loadRange = () => { try { return localStorage.getItem("cal-range") || "14"; } catch { return "14"; } };
const DEFAULT_COL_W = { act: 72, vendor: 54, seg: 76, model: 192, cat: 66, tier: 58, cond: 104 };
// Amounts printed at the start of the bar: MRC High/Mid/Low, then credit
// High/Mid/Low. Bars too short for that show less; hover has everything.
const BAR_FULL_W = 520, BAR_DEVICE_W = 342, BAR_MRC_W = 190, BAR_TIV_W = 620;
const LANE_H = 27;
const PHONE = "(max-width:760px)";
const PHONE_LANE_H = 54, PHONE_LABEL_H = 44; // phone: the label sits above its bars, amounts stack inside them
// Time scale of a maker's own store, whose rows carry a year of TIV history.
const ZOOMS = [["day", "일"], ["week", "주", 9], ["month", "월", 3.2]];
const T_MIX_NAMES = { High: "Loaded", Mid: "More", Low: "Standard" };
// Device sold at list price with no credit: listed for MRC comparison but
// never counted or labelled as a promotion.
const PLAIN = "PLAIN";
// What a maker pays for an old phone: one row per phone, a new bar per change.
// Vendor block for offers tied to the carrier, not to one phone (bundles,
// BYOD, switch/loyalty): one row each instead of one per attached phone.
const COMMON = "공통";
const CA_CATEGORIES = ["RV", "EIP"]; // 캐나다: 반납형(Residual Value) / EIP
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
  { label: "제조사", accounts: ["Apple닷컴", "Samsung닷컴", "Google닷컴", "Motorola닷컴"] },
];
const RAW_BASE = "https://raw.githubusercontent.com/kimks0510/VZW-Promotion-Crawling-/main/public/";
const LINE_SHORT = {
  NEW_PORT: "NEW Port", NEW_NON_PORT: "NEW Non-Port", NEW: "NEW",
  AAL_PORT: "AAL Port", AAL_NON_PORT: "AAL Non-Port", AAL: "AAL",
  UPG: "UPG", UPG_NON_HPU: "UPG Non-HPU", BYOD_PLUS: "BYOD+",
  PORT_IN: "Port-in", UNKNOWN: "미확인",
};

// Condition column. Port and Non-Port variants of the same action with the
// same amounts read as one: "NEW·AAL (Port 무관)", not four joined labels.
function conditionText(actions = []) {
  const has = (a) => actions.includes(a);
  const both = ["NEW", "AAL"].filter((b) => has(`${b}_PORT`) && has(`${b}_NON_PORT`));
  const rest = actions.filter((a) => a !== "UNKNOWN" && !both.some((b) => a.startsWith(`${b}_`)));
  const text = [...both, ...rest.map((a) => LINE_SHORT[a] || a)].join("·");
  return (text || "—") + (both.length ? " Port·Non-Port" : "");
}

const parseDate = (s) => (s ? new Date(`${s}T00:00:00Z`).getTime() : null);
const fmtDate = (t) => new Date(t).toISOString().slice(0, 10);
const mondayOf = (t) => { const d = new Date(t); const off = (d.getUTCDay() + 6) % 7; return t - off * DAY; };
export function isoWeek(t) {
  const d = new Date(t);
  const target = new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate()));
  const dayNr = (target.getUTCDay() + 6) % 7;
  target.setUTCDate(target.getUTCDate() - dayNr + 3);
  const firstThursday = new Date(Date.UTC(target.getUTCFullYear(), 0, 4));
  const firstDayNr = (firstThursday.getUTCDay() + 6) % 7;
  return 1 + Math.round(((target - firstThursday) / DAY - 3 + firstDayNr) / 7);
}
// Amounts show at most one decimal, rounded.
function money(v, digits = 0, currency = "USD") {
  if (v === null || v === undefined) return "미확인";
  return new Intl.NumberFormat("en-US", { style: "currency", currency, currencyDisplay: "narrowSymbol", maximumFractionDigits: Math.min(digits, 1), minimumFractionDigits: 0 }).format(v);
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
  let out = m.replace(new RegExp(`^${brand}\\s+`, "i"), "").replace(/ - with Crystals by Swarovski®?/i, " Swarovski").trim();
  out = out.split(/\s+(?:is built|is|for|with|built|easy|content)\b/i)[0].trim();
  out = out.replace(/\s+\d+\s*GB$/i, "").replace(/\(Certified Pre-Owned\)/i, "(CPO)").replace(/&amp;/g, "&").trim();
  // Rows collected before the AT&T parser fix carry a name cut mid-word.
  out = out.replace(/\s+See$/, "").replace(/^iPhone A$/, "iPhone Air");
  return out || m;
};
// Display labels everywhere on screen, in row order; any other phone maker is
// OA (Other Android). Internal brand values stay as collected.
const VENDORS = { Samsung: "SS", Apple: "Co.A", Google: "Co.G", Motorola: "Co.M" };
export const vendorLabel = (brand = "") => VENDORS[brand] || (!brand || brand === COMMON ? brand : "OA");
const VENDOR_ORDER = [...Object.values(VENDORS), "OA"];
const brandRank = (brand) => { const i = VENDOR_ORDER.indexOf(vendorLabel(brand)); return i < 0 ? 9 : i; };
// Model display drops the Galaxy/Apple/Samsung prefix ("Z Fold8 Ultra",
// "iPhone Duo"); internal model strings keep it for matching/sorting.
export const displayModel = (m = "") => m.replace(/^(?:galaxy|apple|samsung)\s+/i, "").replace(/^(?:galaxy|apple|samsung)\s+/i, "").trim() || m;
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
  if ((n = m.match(/galaxy a\d(\d)/))) return +n[1] - 5;
  return 0;
}
// Seg column. Rows run segment by segment, SS first and the Co.A counterpart
// right under it: S(N) S26 then 18 Pro Max..., Z(N) Fold8/Flip8 then Duo,
// FE then 17e, A High/Mid/Entry, then the same again for N-1. N = current-year line.
// FE is a Galaxy name: no generation on it, and 17e / Pixel a show the vendor only.
// A current phone missing from launches.json says so, instead of silently showing nothing.
const launchNote = (row, country) => {
  const phone = /^(?:galaxy (?:[saz]\d|z |xcover)|iphone (?!전)|pixel \d|razr|edge|moto|signature)/i.test(row.model.replace(/^(?:samsung|apple|google|motorola) /i, ""));
  if (country !== "US" || !phone || row.seg.rank === 1000 || /CPO/.test(row.model)) return null;
  const l = launchOf(row.model);
  return l ? `${l.date.slice(2).replace(/-0?/g, ".")} 출시` : "출시일 미확인";
};
const SEG_TIER = { S: 0, Z: 1, FE: 2, A: 3 };
const A_CLASS = { 5: ["High", 0], 3: ["Mid", 1], 2: ["Mid", 1], 1: ["Entry", 2], 0: ["Entry", 2] };
export function segOf(brand, model = "") {
  if (brand === COMMON) return { label: "전체", rank: 1000 };
  const m = model.toLowerCase();
  let n;
  const seg = (tier, back, coa) => {
    const d = Math.max(0, back);
    const gen = d ? `N-${d}` : "N";
    return { rank: d * 10 + SEG_TIER[tier],
      label: tier === "FE" ? (brand === "Samsung" ? "FE" : vendorLabel(brand)) : `${coa ? "Co.A" : tier}(${gen})` };
  };
  if (brand === "Samsung") {
    if ((n = m.match(/z (?:fold|flip)(\d+)/))) return seg("Z", 8 - +n[1]);
    if ((n = m.match(/galaxy s(\d+) fe/))) return seg("FE", 26 - +n[1]);
    if ((n = m.match(/galaxy s(\d+)/))) return seg("S", 26 - +n[1]);
    // A series by price class, all generations together: A5x, A3x and A2x, A1x and A0x.
    if ((n = m.match(/galaxy a(\d)\d/))) {
      const [name, order] = A_CLASS[n[1]] || A_CLASS[5];
      return { label: `A ${name}`, rank: SEG_TIER.A + order / 10 };
    }
  }
  if (brand === "Apple") {
    if (/iphone duo/.test(m)) return seg("Z", 0, true);
    if (/iphone air/.test(m)) return seg("S", 1, true);
    if ((n = m.match(/iphone (\d+)e/))) return seg("FE", 17 - +n[1], true);
    if ((n = m.match(/iphone (\d+)/))) return seg("S", 18 - +n[1], true);
  }
  // Google and Motorola sit beside the Galaxy they compete with: Pixel a-series
  // with FE, and Motorola's slab phones by price class (edge $600 = A5x,
  // stylus/power $400-500 = A3x/A2x, moto g and play under $300 = A1x).
  if (brand === "Google" && (n = m.match(/pixel (\d+)(a)?( pro fold)?/)))
    return n[2] ? seg("FE", 10 - +n[1]) : seg(n[3] ? "Z" : "S", 11 - +n[1]);
  if (brand === "Motorola") {
    const year = +(m.match(/20\d\d/)?.[0] ?? (/fifa/.test(m) ? 2025 : 2026)); // the FIFA edition is the 2025 razr
    if ((n = m.match(/signature (\d+)/))) return seg("S", 27 - +n[1]);
    if (/razr/.test(m)) return seg("Z", 2026 - year);
    const cls = /edge - 20|edge 20/.test(m) ? 5 : /moto g (?:stylus|power)/.test(m) ? 3 : /moto g/.test(m) ? 1 : null;
    if (cls) return { label: `A ${A_CLASS[cls][0]}`, rank: SEG_TIER.A + A_CLASS[cls][1] / 10 };
  }
  return { label: "기타", rank: brand === "Samsung" || brand === "Apple" ? 900 : 950 };
}
const categoryLabel = (c = "") => c === PLAIN || c === "참고" ? "RRP" : c;

// ---- normalize US deep records into calendar offers (by-model expansion) ----
export function usOffers(deep, catalog, manufacturer, history) {
  const offers = [];
  const prevByPromo = {};
  const changesByPromo = {};
  for (const [key, e] of Object.entries(history?.entities || {}))
    if (e.changes?.length) changesByPromo[key] = e.changes;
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
    // Simplicity after Auto Pay and the port-in discount, from the BYOD page.
    const switchPlan = (payload?.promotions || []).find((r) => (r.lineActions || []).includes("BYOD_PLUS"))?.headlineMonthly;
    for (const r of payload?.promotions || []) {
      // Verizon ETC bundle (promoType BICBMSM, "Save up to $600 on a
      // Tablet"): the credit discounts a bundled device (tablet/watch), not
      // the phone, so it carries no phone econ or tier credits. BYOD is a
      // plan offer (own device), so no device econ either.
      const isBundle = r.category === "ETC"
        && (r.legacy?.promoType === "BICBMSM" || /^save up to/i.test(r.rawText || ""));
      const isByod = (r.lineActions || []).includes("BYOD_PLUS");
      const isCommon = r.category === "ETC";
      // Simplicity-only offers sit outside High/Mid/Low: one plan, one MRC.
      const isSimple = r.legacy?.promoType === "SIMPLE";
      const models = isCommon
        ? [isBundle ? `${r.benefitModel || "기기"} 번들` : isByod ? "BYOD+ Simplicity" : (r.title || r.headlineModel || "혜택").replace(/&amp;/g, "&")]
        : r.queryModels?.length ? r.queryModels : [r.headlineModel || r.benefitModel || "미확인"];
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
        const brand = isCommon ? COMMON : brandForModel(model, r.brand);
        const econ = isBundle || isByod ? [] : tierEconomics(r, catalog, carrier, { ...variant, retail });
        const high = econ.find((e) => e.label === "High");
        const device = variant?.monthly ?? r.headlineMonthly;
        const simplePrice = isSimple ? findPlan(catalog, carrier, "Simplicity Plan")?.monthlyPrice : null;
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
        // A plan the offer excludes can still buy the phone on installment, so
        // its MRC is plan + full device price over the term, credit 0.
        econ.forEach((e) => {
          if (tierLabels[["High", "Mid", "Low"].indexOf(e.label)] !== "미적용"
            || retail == null || !r.termMonths || e.planMonthly == null) return;
          e.noCredit = true;
          e.creditTotal = 0;
          e.deviceMonthly = Math.round(retail / r.termMonths * 100) / 100;
          e.totalMonthly = Math.round((e.planMonthly + e.deviceMonthly) * 100) / 100;
        });
        const headline = variant?.credit ?? r.headlineCredit;
        const isPlain = !isBundle && !isByod && (r.category === "EIP" || r.category === "T/I")
          && headline === 0 && tierCredits.every((c) => !c);
        offers.push({
          id: `${r.id}::${model}`, carrier, brand, isPlain, isCommon, isSimple, simplePrice,
          mrcSimple: simplePrice != null && device != null ? Math.round((simplePrice + device) * 100) / 100 : null,
          // Verizon advertises Simplicity to switchers over 48 months: "S26+ for
          // $50/mo, phone $20 + plan $30" = (1199.99 - 240) / 48 + 30.
          mrcSwitch: isSimple && switchPlan != null && retail != null && r.headlineCredit != null
            ? Math.round((switchPlan + (retail - (variant?.credit ?? r.headlineCredit)) / 48) * 100) / 100 : null,
          phones: isBundle ? r.queryModels || [] : null,
          model: isCommon ? model : cleanModel(model, brand), category: isPlain ? PLAIN : r.category,
          categoryLabel: isBundle ? "번들" : isByod ? "BYOD" : null,
          benefitModel: r.benefitModel || null, isBundle, isByod, multiLine: r.legacy?.multiLine || null,
          credit: variant?.credit ?? r.headlineCredit,
          // Bundle headlineMonthly is the PHONE's DPP monthly, not the
          // companion discount; showing it as 기기 월 misleads.
          monthly: isBundle ? null : variant?.monthly ?? r.headlineMonthly,
          retail,
          line: conditionText(r.lineActions || []) + (/apple\.com\/shop/.test(r.source?.url || "") ? " · Apple 스토어" : "") + (r.legacy?.estimatedFrom ? " · Mid·Low 추정" : ""),
          tierCredits, tierLabels, tierReasons, mrcHigh: high?.totalMonthly ?? null, econ,
          first: parseDate(r.observedPeriod?.firstSeenDate),
          last: parseDate(r.observedPeriod?.lastSeenDate),
          status: r.observedPeriod?.status || "미확인",
          seeded: !!r.observedPeriod?.seeded,
          segments: (r.observedPeriod?.periods || []).map((p) => ({ first: parseDate(p.firstSeenDate), last: parseDate(p.lastSeenDate) })),
          changes: changesByPromo[`${carrier}:${r.legacy?.promotionId || r.legacy?.offerId || r.id}`] || [],
          previousIds: prevByPromo[`${carrier}:${(r.id || '').split('-').pop()}`] || [],
          periodText: r.observedPeriod
            ? `${r.observedPeriod.firstSeenDate} ~ ${r.observedPeriod.status === "ongoing" ? "진행중" : r.observedPeriod.lastSeenDate}`
            : "미확인",
          title: r.title, termMonths: r.termMonths, currency: "USD", record: r,
        });
      }
    }
  }
  // A model with a real device promotion does not need its list-price row.
  const promoted = new Set(offers.filter((o) => o.category === "T/I" || o.category === "EIP")
    .map((o) => `${o.carrier}|${o.model}`));
  for (let i = offers.length - 1; i >= 0; i--)
    if (offers[i].isPlain && promoted.has(`${offers[i].carrier}|${offers[i].model}`)) offers.splice(i, 1);
  // Ended / stale entities live only in history: their bars stop where
  // observation stopped (단절), so the calendar fills in day by day.
  for (const e of Object.values(history?.entities || {})) {
    // unconfirmed = read on one day only: neither its run nor its end is known.
    if (e.status === "ongoing" || e.status === "unconfirmed") continue;
    const [endWord, endTitle] = { missing: ["재확인 중", "최근 수집에서 안 보임, 종료 여부 재확인 중"],
      replaced: ["조건 변경", "조건이 바뀐 오퍼 (이전 조건)"] }[e.status] || ["종료", "종료된 오퍼"];
    const sig = e.signature || {};
    const isCommon = e.category === "ETC";
    const models = sig.models?.length && !isCommon ? sig.models : [e.benefitModel || e.headlineModel || "미확인"];
    for (const model of models.slice(0, 12)) {
      offers.push({
        id: `hist-${e.carrier}-${e.promotionId}::${model}`, carrier: e.carrier,
        brand: isCommon ? COMMON : brandForModel(model, sig.brand), isCommon,
        model: isCommon ? model : cleanModel(model, brandForModel(model, sig.brand)),
        category: e.category, credit: sig.headlineCredits?.[0] ?? null,
        monthly: null, retail: null,
        line: conditionText(sig.lineActions || []),
        tierCredits: [null, null, null], mrcHigh: null, econ: [],
        first: parseDate(e.firstSeenDate), last: parseDate(e.lastSeenDate),
        segments: (e.periods || []).map((p) => ({ first: parseDate(p.firstSeenDate), last: parseDate(p.lastSeenDate) })),
        previousIds: e.previousIds || [],
        status: e.status, seeded: !!e.seeded, sameKindLive: !!e.sameKindLive,
        newCredit: e.status === "replaced" ? e.replacedBy?.credits?.[0] ?? null : null,
        periodText: `${e.firstSeenDate} ~ ${e.lastSeenDate} ${endWord}`,
        title: endTitle, termMonths: sig.termMonths?.[0] ?? null,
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
    const bestTrade = (entry.tradeIn?.perModelTable || [])
      .filter((t) => /iphone/i.test(t.device) && t.maxCredit)
      .sort((a, b) => b.maxCredit - a.maxCredit)[0];
    const maxTiv = bestTrade?.maxCredit ?? null;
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
          ...manufacturerRetail(m.products?.[0], carrierRetail[cleanModel(m.model, brand)]),
          note: "삼성닷컴 instant trade-in credit 최대" }))
      : (entry.products || []).map((pr) => ({ model: pr.model, credit: maxTiv,
          retail: pr.listPriceFrom ?? null, note: "애플닷컴 Trade In TIV 최대", tradeDevice: bestTrade?.device }))
        .map((row) => {
          if (brand === "Apple") return row;
          // Google states one example per phone; Motorola states none.
          const ex = (entry.tradeIn?.perModelTable || []).find((t) => t.device === `toward ${row.model}`);
          return { ...row, credit: ex?.maxCredit ?? null, tradeDevice: ex?.oldDevice };
        });
    const priceLines = (manufacturer?.priceHistory || []).filter((p) => p.brand === brand);
    const values = (manufacturer?.tradeInValueHistory || []).filter((v) => v.brand === brand);
    for (const row of rows) {
      // Store price as tracked: each stretch of an unchanged price is its own
      // bar, so a price cut shows the day it started and ended.
      const lines = priceLines.filter((p) => p.model === row.model);
      const base = lines.length ? lines.reduce((a, b) => (b.msrp < a.msrp ? b : a)).storage : null;
      const stretches = lines.filter((p) => p.storage === base).sort((a, b) => b.first.localeCompare(a.first));
      if (stretches.length) {
        const lastDay = stretches[0].last;
        const moves = lines.filter((p) => p.last === lastDay).map((p) => {
          const was = lines.filter((w) => w.storage === p.storage && w.last < p.first).sort((a, b) => b.last.localeCompare(a.last))[0];
          return was && was.msrp !== p.msrp ? { storage: p.storage || "기본", from: was.msrp, to: p.msrp, date: p.first } : null;
        }).filter(Boolean).sort((a, b) => a.to - b.to);
        for (const p of stretches) offers.push({
          id: `mfr-${brand}-${row.model}-${p.first}`, carrier: `${brand}닷컴`, brand,
          model: cleanModel(row.model, brand), category: "참고", store: p,
          sizes: lines.filter((x) => x.first <= p.last && x.last >= p.first),
          tradeMax: row.credit, tradeDevice: brand === "Google" ? row.tradeDevice : null, tradeValues: values,
          credit: p.msrp > p.price ? Math.round((p.msrp - p.price) * 100) / 100 : null,
          retail: p.msrp, netPrice: p.price, monthly: null, line: "직판",
          tierCredits: [null, null, null], mrcHigh: null, econ: [],
          first: parseDate(p.first), last: parseDate(p.last),
          status: p.last === lastDay ? "ongoing" : "ended", stale: !!entry.stale, seeded: p === stretches.at(-1),
          moves: p.last === lastDay ? moves : [],
          periodText: `${fmtDate(parseDate(p.first))} ~ ${p.last === lastDay ? "진행중" : fmtDate(parseDate(p.last))}`,
          title: "제조사 직판가", termMonths: null, currency: "USD", record: null,
        });
        continue;
      }
      const net = row.retail != null && row.credit != null
        ? Math.round((row.retail - row.credit) * 100) / 100 : null;
      offers.push({
        id: `mfr-${brand}-${row.model}`, tradeDevice: row.tradeDevice || null, carrier: `${brand}닷컴`, brand,
        model: cleanModel(row.model, brand), category: "참고",
        credit: row.credit, retail: row.retail, netPrice: net,
        monthly: net != null ? Math.round(net / 24 * 100) / 100 : null,
        line: "직판", tierCredits: [null, null, null], mrcHigh: null, econ: [],
        first, last, status: "ongoing", stale: !!entry.stale, seeded: false,
        periodText: first && last && first !== last
          ? `${fmtDate(first)} ~ ${fmtDate(last)}` : `${entry.observedDate || "미확인"} 확인`,
        title: row.note + (row.retailFallback ? " · RRP는 통신사 수집 기준 (삼성닷컴 페이지에 기본 용량 가격 없음)" : ""), termMonths: 24, currency: "USD", record: null,
      });
    }
  }
  return offers;
}

const TRADE_CONDITIONS = [["good", "정상"], ["damaged", "가벼운 손상"], ["display", "화면 파손"]];

// Samsung.com sometimes lists only a big-storage variant (S26 Ultra 1TB);
// the base price carriers state is then the comparable one.
function manufacturerRetail(product, carrier = null) {
  const list = product?.listPriceFrom ?? null;
  const bigOnly = /512GB|1TB/.test(product?.model || "") && carrier != null && carrier < list;
  return { retail: bigOnly ? carrier : list ?? carrier, retailFallback: bigOnly || (list == null && carrier != null) };
}

// ---- normalize Canada cards. No observed-period history yet: every offer
// is a single-observation marker on the collection date, never a fake span.
export function caOffers(canada) {
  const offers = [];
  const observed = parseDate(canada?.observedDate);
  const push = (o) => offers.push({
    monthly: null, retail: null, tierCredits: [null, null, null], mrcHigh: null, econ: [],
    first: observed, last: observed, status: "ongoing", seeded: true, // first-observation baseline: never counted as new
    periodText: `${canada?.observedDate || "미확인"} 확인`,
    termMonths: 24, currency: "CAD", record: null, ...o,
  });
  for (const carrier of CA_CARRIERS) {
    const section = canada?.[carrier.toLowerCase()];
    for (const c of section?.cards || []) {
      if (c.condition === "Preowned") continue; // never priced as the new phone
      const rp = c.returnProgram || {};
      const keepMonthly = c.keepProgram?.monthly ?? c.keepMonthly ?? null;
      const brand = brandOfModel(c.model);
      const since = parseDate(c.priceSince) ?? observed;
      const row = (category, monthly, line, extra) => push({
        id: `ca-${carrier}-${c.model}-${c.memory || ""}-${category}`, carrier, brand,
        model: cleanModel(c.model, brand), category, credit: null, monthly,
        retail: c.retail ?? c.fullPrice ?? null, line,
        title: `${line} · ${monthly != null ? `CAD ${monthly}/mo` : "월액 미확인"}`,
        mrcHigh: monthly != null && c.planMonthlyFrom != null
          ? Math.round((monthly + c.planMonthlyFrom) * 100) / 100 : null,
        planFrom: c.planMonthlyFrom ?? null, sourceUrl: c.sourceUrl || null,
        evidenceText: c.evidenceText || null, card: c,
        first: since, last: parseDate(c.lastSeen) ?? observed, seeded: !c.pastPrices?.length,
        periodText: c.priceSince ? `${c.priceSince} ~ 진행중` : `${canada?.observedDate || "미확인"} 확인`, ...extra,
      });
      // The two ways to buy are separate rows: RV returns the phone at the
      // end of the term, EIP pays it off. A phone sold as RV always shows
      // both, so a price that could not be read stays visible as 미확인.
      if (rp.monthly != null) row("RV", rp.monthly, rp.name || "RV", {
        credit: c.saveAndReturnCredit ?? rp.credit ?? c.credit ?? null, buyout: rp.buyout ?? null,
        termMonths: rp.termMonths || 24, saveOverTerm: c.saveOverTerm ?? null });
      row("EIP", keepMonthly, "EIP",
        { saveOverTerm: rp.monthly == null ? c.saveOverTerm ?? null : null,
          derived: !!c.keepProgram?.derived });
    }
  }
  for (const [key, entry] of Object.entries(canada?.manufacturers || {})) {
    const brand = key.replace(/CA$/, "");
    const rows = (entry.models || []).map((m) => ({ model: m.model, credit: m.tradeInCreditUpTo,
        retail: m.products?.[0]?.listPriceFrom ?? null }))
      .concat((entry.tradeIn?.perModelTable || []).filter((t) => /^(?!toward ).*(?:iphone|galaxy)/i.test(t.device)) // "toward X" repeats model X
        .map((t) => ({ model: t.device, credit: t.maxCredit, retail: null })));
    for (const row of rows) {
      push({
        id: `ca-mfr-${key}-${row.model}`, carrier: `${brand}닷컴 CA`, brand,
        model: cleanModel(row.model, brand), category: "참고",
        credit: row.credit, retail: row.retail, line: "직판",
        title: `${brand} Canada Trade In 최대 (CAD)${entry.probeOnly ? " · 접속 상태만 확인됨" : ""}${entry.stale ? " · 이전 수집본" : ""}`,
        status: "ongoing", stale: !!entry.stale,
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
      const tier = (label) => (c.planTiers || []).find((t) => t.label === label);
      const econ = (c.planTiers || []).map((t) => ({
        label: t.label, planMonthly: t.planMonthly, deviceMonthly: t.monthly,
        creditTotal: t.credit, termMonths: c.termMonths,
        totalMonthly: Math.round((t.planMonthly + t.monthly) * 100) / 100,
        plan: { name: t.planName, premiumData: t.data, hotspot: t.hotspot } }));
      offers.push({
        id: `ch-${account}-${c.model}-${c.category}-${c.credit ?? ""}`,
        carrier: account, brand: brandForModel(c.model, c.brand),
        model: cleanModel(c.model, brandForModel(c.model, c.brand)), category: c.category,
        credit: c.credit ?? null, monthly: c.monthly ?? null,
        retail: c.retailPrice ?? null, upfront: c.upfrontPrice ?? null,
        line: c.channelGroup === "NR" ? (c.planCondition?.match(/(AT&T|Verizon|T-Mobile) 개통/)?.[0] || "언락")
          : c.requiresBroadband ? "인터넷 필수" : "선불",
        tierCredits: [null, null, null],
        tierLabels: ["High", "Mid", "Low"].map((l) => tier(l) ? String(Math.round(tier(l).credit)) : "해당 없음"),
        mrcHigh: econ.length ? econ[0].totalMonthly
          : // Prepaid: the phone is paid once, so the monthly bill is the plan.
            c.planMonthly != null && (c.monthly != null || c.upfrontPrice != null) ? c.planMonthly + (c.monthly || 0) : null,
        prepayTotal: c.prepayTotal ?? null, prepayMonths: c.prepayMonths ?? null,
        econ, planName: c.planName || null, planMonthly: c.planMonthly ?? null,
        under: !!c.monthlyUnder, sourceNote: c.sourceNote || null, sourceType: c.sourceType || null,
        first: parseDate(c.firstSeenDate) || observed, last: observed,
        status: "ongoing", stale: !!section.stale, seeded: true,
        segments: [],
        periodText: `${c.firstSeenDate && c.firstSeenDate !== section.observedDate ? `${c.firstSeenDate} ~ 진행중` : `${section.observedDate || channels?.observedDate || "미확인"} ~ 진행중`}${section.stale ? " · 이전 수집본" : ""}`,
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
  const filled = ["High", "Mid", "Low"].filter((t, i) => /^\d+$/.test(o.tierLabels?.[i] || ""));
  if (o.record?.legacy?.picksRequired && filled.length)
    return filled.length === 1 ? "Loaded 전용" : `${T_MIX_NAMES[filled[filled.length - 1]]} 이상`;
  if (th) return `$${th[1]}+ 전용`;
  if (filled.length <= 1 && /unlimited ultimate plan required/i.test(notes)) return "Ultimate 전용";
  if (filled.length === 1) return `${filled[0]} 전용`;
  if (filled.length) return `${filled[filled.length - 1]} 이상`;
  return "상위 요금제 전용";
}

// Per-tier amounts for the fixed columns; null when the offer has no plan
// ladder (bundle, BYOD, prepaid, manufacturer, Canada) and reads as text.
// With a returned-phone tier (t), the credit is that tier's and the device
// payment grows by the credit it loses against the best tier.
function tierCells(o, t) {
  if (o.isCommon || o.isSimple || !o.tierLabels?.some((v) => v !== "해당 없음")) return null;
  return ["High", "Mid", "Low"].map((label, i) => {
    const e = (o.econ || []).find((x) => x.label === label);
    const v = o.tierLabels[i];
    const gated = v === "미적용" || v === "해당 없음";
    if (t?.n && !gated) {
      const credit = typeof t.cells[i] === "number" ? t.cells[i] : null;
      const lost = credit != null && /^\d+$/.test(v) && e?.termMonths && e.deviceMonthly != null
        ? Math.min((+v - credit) / e.termMonths, o.retail != null ? Math.max(0, o.retail / e.termMonths - e.deviceMonthly) : Infinity) : null;
      return { label, gated, unknown: credit == null, credit,
        device: lost == null ? null : e.deviceMonthly + lost, mrc: lost == null || e.totalMonthly == null ? null : e.totalMonthly + lost };
    }
    return { label, gated, hidden: v === "비공개", device: gated && !e?.noCredit ? null : e?.deviceMonthly ?? null, mrc: gated && !e?.noCredit ? null : e?.totalMonthly ?? null,
      credit: /^\d+$/.test(v) ? +v : null };
  });
}

// Monthly device payment left after the credit: (price - credit) / months.
const deviceText = (v, cur) => v === 0 ? "Free" : money(v, 2, cur);

// BYOD price for several lines: "4회선은 회선당 $25".
const multiLineText = (m, cur) => m ? `${m.lines}회선은 회선당 ${money(m.total / m.lines, 0, cur)}` : null;

// One-line amount text for offers without a plan ladder.
function amountText(o) {
  // Bundle ETC: credit is for the bundled device, never phone MRC.
  if (o.isBundle)
    return `최대 ${o.credit != null ? money(o.credit, 0, o.currency) : "미확인"} 할인 · 폰 ${o.phones?.length || 0}종과 함께 구매`;
  if (o.isSimple)
    return `Simplicity 전용 · MRC ${money(o.mrcSimple, 2)}${o.mrcSwitch != null ? ` (Port-in·48개월 ${money(o.mrcSwitch, 0)})` : ""} · 크레딧 ${money(o.credit, 0)}`;
  if (o.isByod)
    return `${o.monthly != null ? `${money(o.monthly, 0, o.currency)}/mo` : "미확인"}${o.multiLine ? ` · ${multiLineText(o.multiLine, o.currency)}` : ""} · Port-in 할인`;
  if (o.store) {
    const { msrp, price } = o.store;
    return `${o.moves?.length ? `${o.moves[0].storage} RRP ${moveText(o.moves[0])} · ` : ""}${msrp > price ? `RRP ${money(msrp, 0)} → ${money(price, 0)} (−${money(msrp - price, 0)})` : `RRP ${money(price, 0)}`}${o.tradeMax ? ` · TIV ${o.tradeDevice ? "예상" : "최대"} ${money(o.tradeMax, 0)}` : ""}`;
  }
  if (o.category === "참고") {
    return o.netPrice != null
      ? `실구매 ${money(o.netPrice, 0, o.currency)} (RRP ${money(o.retail, 0, o.currency)} − TIV ${money(o.credit, 0, o.currency)}) · 월 ${money(o.monthly, 2, o.currency)}`
      : `TIV 최대 ${o.credit != null ? money(o.credit, 0, o.currency) : "미확인"}${o.retail == null ? " · RRP 미확인" : ""}`;
  }
  if (o.isCommon) {
    const fee = /fee|charge/i.test(o.model);
    if (o.credit != null) return fee ? money(o.credit, 0) : `최대 ${money(o.credit, 0)}`;
    return o.monthly != null ? `월 ${money(o.monthly, 0)}${fee ? "" : " 할인"}` : "금액 비공개";
  }
  if (o.isPlain) return `기기 월 ${money(o.monthly, 2, o.currency)} · 할인 없음`;
  // Canada return-type / channel cards state monthly + buyout, not tiers.
  if (o.card) return [`월 ${o.monthly == null ? "미확인" : money(o.monthly, 1, o.currency)}`,
    o.buyout != null ? `반납 안 하면 ${money(o.buyout, 0, o.currency)}` : null,
    o.mrcHigh != null ? `요금제 포함 ${money(o.mrcHigh, 1, o.currency)}+` : null].filter(Boolean).join(" · ");
  const bits = [];
  if (o.mrcHigh != null) bits.push(`MRC ${money(o.mrcHigh, 2, o.currency)}${o.under ? " 미만" : ""}`);
  if (o.upfront != null) bits.push(`기기값 ${deviceText(o.upfront, o.currency)}`);
  if (o.channelGroup === "STR" && o.mrcHigh == null && o.upfront != null) bits.push("요금제 미확인");
  if (o.channelGroup === "NR") bits.push("요금제 별도");
  if (o.monthly != null) bits.push(`기기 ${o.monthly === 0 ? "" : "월 "}${deviceText(o.monthly, o.currency)}`);
  if (o.credit != null) bits.push(`크레딧 ${money(o.credit, 0, o.currency)}`);
  if (o.buyout != null) bits.push(`buyout ${money(o.buyout, 0, o.currency)}`);
  return bits.join(" · ") || "금액 미확인";
}

const FRESH_ACCOUNT = { "Verizon 카드": "Verizon", "Apple.com": "Apple닷컴", "Samsung.com": "Samsung닷컴",
  "Google.com": "Google닷컴", "Motorola.com": "Motorola닷컴", "캐나다 bell": "Bell", "캐나다 telus": "Telus", "캐나다 rogers": "Rogers" };

// Which figures were not read on the latest run, and when they were.
function readNote(o) {
  const r = o.record;
  if (r?.missingSince) return `${r.missingSince} 페이지에 안 보임, 종료 여부 재확인 중 (금액은 ${r.observedDate} 확인)`;
  if (r?.carriedFrom && r.carriedFrom !== r.observedDate)
    return `High 크레딧 ${r.observedDate} 확인, Mid·Low와 Tier별 금액 ${r.carriedFrom} 확인`;
  return null;
}
// Where the lower-plan amounts come from when the carrier does not state them.
const termsNote = (o) => (o.record?.eligibilityNotes || []).find((n) => /^(Mid·Low 크레딧|일부 요금제·반납 금액|Welcome Tier2|금액 출처)/.test(n));
// Amounts shown without the carrier's own statement behind them.
function checkNote(o) {
  if (o.sourceType === "search-result") return "확인 필요: High는 공식 페이지 검색 결과 금액이며, 기기·요금제 할인까지 합친 총액";
  if (o.sourceType === "third-party") return "확인 필요: 외부 비교 사이트 금액이라 통신사 공식 금액과 다를 수 있음";
  const lines = o.record?.lineActions || [];
  if (o.carrier === "Verizon" && o.brand === "Samsung" && o.category === "T/I"
    && o.record.tradeIn?.generationTiers?.length > 1 && lines.includes("NEW_PORT") && lines.includes("NEW_NON_PORT"))
    return "확인 필요: Low 금액은 회선 추가 기준이며, Port-in 전용 금액은 공개 자료에 따로 없음";
  return null;
}

// One plan's amount as shown: "?" unread, "–" not offered on that plan.
const cellAmount = (c, key, f) => c[key] == null && c.unknown ? "?" : c[key] == null && (c.gated || (c.hidden && key !== "credit")) ? "–"
  : c.hidden && key === "credit" ? "비공개" : f(c[key]);

const mmdd = (t) => fmtDate(t).slice(5).replace("-", "/");
function BarText({ offer: o, width, tier }) {
  const cells = tierCells(o, tier);
  const line = (text) => <span className="cal-bt cal-bt-line">{text}</span>;
  // Too short for the full text: one whole-dollar amount if it fits, else
  // nothing. Digits are never cut; the hover card has the exact figures.
  const short = (v) => {
    const fits = (t) => width >= t.length * 7 + 6;
    const full = v == null ? "" : money(v, 0, o.currency);
    const text = fits(full) ? full : full.replace(",", "");
    return text && fits(text) ? <span className="cal-bt cal-bt-short">{text}</span> : null;
  };
  if (!cells) {
    const text = amountText(o);
    if (width >= text.length * 7.5 + 16) return line(text);
    return short(o.card ? o.monthly : o.netPrice ?? o.mrcSimple ?? o.mrcHigh ?? o.upfront ?? o.monthly ?? o.credit);
  }
  if (width < BAR_MRC_W) {
    return short(cells.find((c) => c.mrc != null)?.mrc);
  }
  // High/Mid/Low joined by slashes: MRC, device payment, then credit.
  const join = (list, f) => list.map(f).join("/");
  const on = cells.filter((c) => !c.gated);
  // Lower tiers without this offer: the gate is said once after the credits.
  const trailing = on.length < 3 && cells.slice(on.length).every((c) => c.gated);
  const amount = cellAmount;
  const usd = (digits) => (v) => money(v, digits, o.currency);
  return <><span className="cal-bt cal-bt-tiers">
    <span><em>MRC</em>{join(cells, (c) => amount(c, "mrc", usd(1)))}</span>
    {width >= BAR_DEVICE_W && <span className="sub"><em>기기</em>{join(cells, (c) => amount(c, "device", (v) => deviceText(v, o.currency)))}</span>}
    {width >= BAR_FULL_W && <span className="sub"><em>크레딧</em>{o.isPlain ? "할인 없음"
      : <>{join(trailing ? on : cells, (c) => amount(c, "credit", usd(0)))}{trailing && <span className="gate"> {planGate(o)}</span>}</>}</span>}
    {tier?.g.tivMin != null && width >= BAR_TIV_W && <span className="sub"><em>TIV</em>${tier.g.tivMin}+</span>}
  </span></>;
}

// Phone: one card per offer. A calendar row needs 700px before its first bar.
const segHead = (rank) => rank >= 900 ? "기타"
  : ["S", "Z", "FE"][rank % 10] ? `${["S", "Z", "FE"][rank % 10]}${rank % 10 === 2 ? "" : rank < 10 ? " (N)" : ` (N-${Math.floor(rank / 10)})`}`
  : `A ${["High", "Mid", "Entry"][Math.round((rank % 10 - SEG_TIER.A) * 10)]}`;
function OfferCards({ rows, showCarrier, onOpen }) {
  return <div className="cal-cards">{rows.map((row, i) => <Fragment key={row.key}>
    {(!i || segHead(rows[i - 1].seg.rank) !== segHead(row.seg.rank)) && <h3>{segHead(row.seg.rank)}</h3>}
    {row.offers.map((o) => {
      const lanes = tierLanes(o), cells = tierCells(o), usd = (d) => (v) => money(v, d, o.currency);
      return <article key={o.id} className={`cal-card cat-${o.category.replace("/", "")} ${o.status !== "ongoing" ? "ended" : ""}`}>
        <header>
          <span className={`cal-vendor vendor-${o.brand}`}><b>{vendorLabel(o.brand)}</b></span>
          <button onClick={() => onOpen(o)}>{displayModel(o.model)}</button>
          <em>{o.categoryLabel || categoryLabel(o.category)}</em>
        </header>
        <p>{[showCarrier && o.carrier, row.condition, o.retail != null && !o.store && `RRP ${money(o.retail, 0, o.currency)}`].filter(Boolean).join(" · ")}</p>
        {!cells ? <strong>{amountText(o)}</strong> : <table>
          <thead><tr><th />{cells.map((c) => <th key={c.label}>{c.label}</th>)}</tr></thead>
          {lanes.map((tier, n) => {
            const at = tierCells(o, tier);
            const line = (label, key, f, cls) => <tr className={cls}><th>{label}</th>{at.map((c) => <td key={c.label}>{cellAmount(c, key, f)}</td>)}</tr>;
            return <tbody key={n}>
              {tier && <tr className="tier"><th colSpan={4}>Tier{tier.n + 1}{tier.g.anyCondition ? " AC" : ""}{tier.g.tivMin != null ? ` · TIV $${tier.g.tivMin}+` : ""}</th></tr>}
              {line("MRC", "mrc", usd(1), "mrc")}
              {line("기기", "device", (v) => deviceText(v, o.currency))}
              {!o.isPlain && line("크레딧", "credit", usd(0))}
            </tbody>;
          })}
        </table>}
        <footer>{o.periodText}{!o.isPlain && cells?.some((c) => c.gated) && ` · 크레딧은 ${planGate(o)}`}{checkNote(o) && <i className="cal-verify">확인 필요</i>}</footer>
      </article>;
    })}
  </Fragment>)}</div>;
}

// Phone bar: MRC, device and credit on a line each. A line that does not fit
// loses its label, then is left out; digits are never cut.
function PhoneBarText({ offer: o, width, tier }) {
  const cells = tierCells(o, tier), fits = (t) => width >= t.length * 6.9 + (t.match(/[가-힣]/g)?.length || 0) * 5 + 12; // Hangul is wider
  let lines;
  if (cells) {
    const row = (label, key, f) => {
      const text = cells.map((c) => cellAmount(c, key, f)).join("/");
      return [[label, text], ["", text]].find(([l, t]) => fits(l ? `${l}  ${t}` : t));
    };
    const usd = (d) => (v) => money(v, d, o.currency);
    lines = [row(`${tier ? `Tier${tier.n + 1} ` : ""}MRC`, "mrc", usd(1)) || row("MRC", "mrc", usd(1)),
      row("기기", "device", (v) => deviceText(v, o.currency)), !o.isPlain && row("크레딧", "credit", usd(0))];
    if (!lines[0]) { // a few days old: MRC by plan, one under another
      lines = cells.map((c) => [c.label[0], cellAmount(c, "mrc", usd(1))]);
      if (!lines.every(([l, t]) => fits(`${l} ${t}`))) lines = [];
    }
    else if (!lines[0][0]) lines = [lines[0]]; // unlabelled: MRC only, as on the short desktop bar
  } else {
    // Pack the pieces into at most three lines.
    const packed = [];
    for (const p of amountText(o).split(" · ")) {
      const joined = packed.length ? `${packed.at(-1)} · ${p}` : p;
      if (packed.length && fits(joined)) packed[packed.length - 1] = joined; else packed.push(p);
    }
    lines = packed.length <= 3 && packed.every(fits) ? packed.map((t) => ["", t]) : [];
  }
  if (!lines.some(Boolean)) return <BarText offer={o} width={Math.min(width, BAR_MRC_W - 1)} tier={tier} />;
  return <span className="cal-bt cal-bt-phone">{lines.filter(Boolean).map(([l, t], i) => <span key={i}>{l && <em>{l}</em>}{t}</span>)}</span>;
}

// Brief hover card. Keeps its own state so pointer moves never re-render the
// calendar; rows and bars carry data-offer.
function HoverCard({ root, offers, country }) {
  const [tip, setTip] = useState(null);
  useEffect(() => {
    if (!root) return;
    const move = (e) => {
      const id = e.target.closest?.("[data-offer]")?.dataset.offer;
      setTip(id ? { id, x: e.clientX, y: e.clientY } : null);
    };
    const hide = () => setTip(null);
    root.addEventListener("pointermove", move);
    root.addEventListener("pointerleave", hide);
    root.addEventListener("scroll", hide);
    root.addEventListener("click", hide);
    return () => {
      root.removeEventListener("pointermove", move);
      root.removeEventListener("pointerleave", hide);
      root.removeEventListener("scroll", hide);
      root.removeEventListener("click", hide);
    };
  }, [root]);
  const o = tip && offers.find((v) => v.id === tip.id);
  if (!o) return null;
  const cells = tierCells(o);
  const lower = cells && lowerTiers(o).length > 0;
  const todo = explainOffer(o, country).rows.find(([k]) => k === "조건")?.[1];
  const style = { left: Math.min(tip.x + 14, window.innerWidth - 436) };
  if (tip.y > window.innerHeight - 380) style.bottom = window.innerHeight - tip.y + 14;
  else style.top = tip.y + 16;
  return <div className={`cal-tip ${lower ? "wide" : ""}`} style={style}>
    <strong>{o.carrier} · {vendorLabel(o.brand)} {displayModel(o.model)}</strong>
    <p>{o.categoryLabel || categoryLabel(o.category)} · {o.line}{o.retail != null ? ` · RRP ${money(o.retail, 0, o.currency)}` : ""}</p>
    {cells ? <table><tbody>
      <tr><th />{cells.map((c) => <th key={c.label}>{c.label}</th>)}</tr>
      <tr><th>MRC</th>{cells.map((c) => <td key={c.label}>{c.mrc == null && c.gated ? "—" : money(c.mrc, 2, o.currency)}</td>)}</tr>
      <tr><th>기기 월</th>{cells.map((c) => <td key={c.label}>{c.device == null && c.gated ? "—" : deviceText(c.device, o.currency)}</td>)}</tr>
      {!lower && <tr><th>크레딧</th>{cells.map((c) => <td key={c.label}>{c.gated || o.isPlain ? "없음" : money(c.credit, 0, o.currency)}</td>)}</tr>}
    </tbody></table> : <p><b>{amountText(o)}</b></p>}
    {cells?.some((c) => c.gated) && <p>크레딧은 {planGate(o)}</p>}
    {lower && <table className="cal-tip-trade"><tbody>
      <tr><th>T/I Tier별 크레딧</th>{cells.map((c) => <th key={c.label}>{c.label}</th>)}</tr>
      {tradeRows(o).map((t) => <tr key={t.n}><td>Tier{t.n + 1} · {t.name}</td>
        {t.cells.map((v, i) => <td key={i}>{typeof v === "number" ? money(v, 0, o.currency) : v}</td>)}</tr>)}
    </tbody></table>}
    {todo && <p><b>조건:</b> {todo}</p>}
    <p>{o.periodText}</p>
    {launchOf(o.model) && <p>미국 출시일 {launchOf(o.model).date}</p>}
    {checkNote(o) && <p className="cal-verify-note">{checkNote(o)}</p>}
    {readNote(o) && <p>{readNote(o)}</p>}
    {termsNote(o) && <p>{termsNote(o)}</p>}
  </div>;
}

// Crawl evidence images, most specific first. The capture of the offer's own
// terms dialog (AT&T/T-Mobile) or its model card (Verizon, whose terms pages
// are off limits to crawlers) comes first; a whole list page is only a
// fallback and is labelled as one.
function evidenceImages(o) {
  const out = [];
  const add = (path, label) => out.push({ src: RAW_BASE + path.replace(/^\.\//, ""), label });
  const l = o.record?.legacy || {}, brand = (o.brand || "").toLowerCase();
  if (l.detailScreenshot) add(l.detailScreenshot, "오퍼 약관 창");
  if (l.offerId && o.carrier === "AT&T") add(`att-evidence/details/${l.offerId}-expanded.jpg`, "오퍼 약관 창");
  if (l.offerId && o.carrier === "T-Mobile") add(`tmobile-evidence/details/${l.offerId}.jpg`, "오퍼 약관 창");
  if (o.carrier === "AT&T") add(`att-evidence/${brand}-grid.jpg`, "목록 화면 (이 오퍼의 약관 캡처 없음)");
  if (o.carrier === "T-Mobile") add(`tmobile-evidence/${brand}-grid.jpg`, "목록 화면 (이 오퍼의 약관 캡처 없음)");
  const slug = o.carrier === "Verizon" && l.canonicalUrl?.match(/smartphones\/([a-z0-9-]+)/)?.[1];
  if (slug) add(`grid-evidence/cards/${slug}.jpg`, "모델 카드 (대표 가격)");
  return out;
}
// The fields this offer's numbers were read from, as collected.
function sourceFields(o) {
  const r = o.record, l = r?.legacy;
  if (!r) return [];
  return [
    ["오퍼 ID", l?.promotionId || l?.offerId],
    ["대상 모델", (r.queryModels || []).join(", ")],
    ["가입 유형", (l?.eligibleFlows || r.lineActions || []).join(", ")],
    ["요금제 ID", (l?.planIds || []).join(", ")],
    ["크레딧", r.headlineCredit != null ? money(r.headlineCredit, 2) : null],
    ["기기 월액", r.headlineMonthly != null ? money(r.headlineMonthly, 2) : null],
    ["EIP 기간", r.termMonths ? `${r.termMonths}개월` : null],
    ["RRP", r.retail != null ? money(r.retail, 2) : null],
  ].filter(([, v]) => v);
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
// Why a plan sits in its tier: high-speed data and hotspot amounts from the
// crawled plan catalog, short enough to compare down a column.
function planDiff(plan) {
  const prem = plan?.premiumData || "", hot = plan?.hotspot || "";
  const gb = prem.match(/(\d+)GB/), hotGb = hot.match(/(\d+)GB/);
  const data = !prem ? "미확인"
    : /^may slow/i.test(prem) ? "혼잡 시 감속"
    : /^unlimited|no (?:on-device )?cap/i.test(prem) ? "무제한"
    : gb ? `${gb[1]}GB` : "미확인";
  const hotspot = !hot ? "미확인" : /^not included/i.test(hot) ? "없음"
    : /^unlimited at 3g/i.test(hot) ? "3G 속도" : hotGb ? `${hotGb[1]}GB` : "미확인";
  return { data, hotspot };
}
const CATEGORY_KO = {
  "T/I": "Trade-in 크레딧",
  EIP: "월 할부 할인",
  RV: "만기 반납형 월 할부",
  CRM: "대상 전용",
  ETC: "기타",
  "참고": "제조사 판매가",
  [PLAIN]: "할인 없음",
};
const cleanPlanName = (n = "") => n.replace(/\s*\(planId[^)]*\)/g, "").trim();

const shortPlan = (n = "") => cleanPlanName(n).replace(/^AT&T |^Verizon |^T-Mobile |^Unlimited (?=\S)/, "");

// One aligned table answers "why does the monthly differ by plan":
// plan + device = MRC, then credit, then what the pricier plan adds.
function TierTable({ offer: o, planPanel, onPlan }) {
  const cur = o.currency || "USD";
  const rows = o.econ || [];
  const ok = rows.filter((e) => e.totalMonthly != null);
  const hi = ok[0], lo = ok[ok.length - 1];
  const signed = (v, d) => `${v < 0 ? "−" : "+"}${money(Math.abs(v), d, cur)}`;
  return <div className="cal-tier-box">
    <table className="cal-tiers">
      <thead><tr><th>요금제</th><th>요금</th><th>기기</th><th>MRC</th><th>크레딧</th><th>데이터</th><th>핫스팟</th></tr></thead>
      <tbody>{rows.map((e) => {
        const off = !e.noCredit && (e.tierState === "ineligible" || e.tierState === "not_applicable")
          && !["미확인", "비공개"].includes(o.tierLabels?.[["High", "Mid", "Low"].indexOf(e.label)]);
        const hidden = o.tierLabels?.[["High", "Mid", "Low"].indexOf(e.label)] === "비공개";
        const d = planDiff(e.plan);
        const val = (v, digits) => off || (hidden && v == null) ? "—" : money(v, digits, cur);
        return <tr key={e.label} className={off ? "off" : ""}>
          <td><small>{e.label}</small>{e.plan
            ? <button className={planPanel?.label === e.label ? "active" : ""} title="요금제 혜택 보기"
                onClick={() => onPlan(planPanel?.label === e.label ? null : e)}>{shortPlan(e.plan.name)}</button>
            : "미확인"}</td>
          <td>{money(e.planMonthly, 0, cur)}</td>
          <td>{val(e.deviceMonthly, 2)}</td>
          <td><b>{val(e.totalMonthly, 2)}</b></td>
          <td>{o.isPlain || e.noCredit ? "없음" : hidden ? "비공개" : val(e.creditTotal, 0)}</td>
          <td>{d.data}</td><td>{d.hotspot}</td>
        </tr>;
      })}</tbody>
    </table>
    {o.tierLabels?.includes("비공개") && <p>비공개: 통신사가 이 요금제의 금액을 공개하지 않음 (할인 없음이 아님)</p>}
    {hi && hi !== lo && <p>{hi.label}는 {lo.label}보다 월 <b>{signed(hi.totalMonthly - lo.totalMonthly, 2)}</b>
      {!o.isPlain && hi.creditTotal != null && lo.creditTotal != null
        && <> · 크레딧 <b>{signed(hi.creditTotal - lo.creditTotal, 0)}</b></>}</p>}
    {rows.some((e) => e.noCredit) && <p>크레딧은 {planGate(o)} · 나머지는 할인 없이 RRP를 {o.termMonths}개월로 나눈 금액</p>}
  </div>;
}

// Which phone to hand in, and the credit it earns on each plan.
function tradeDevices(g) {
  if (g.devicesText) {
    const text = g.devicesText.replace(/ smartphone/i, "").replace(/ from any year/i, "");
    if (!/ or higher/i.test(text)) return `모든 ${text}`;
    return displayModel(text.replace(/ or higher/i, " 이상").replace(/\(excl\. ([^)]+)\)/i, "($1 제외)"));
  }
  const devs = g.eligibleDevices || [];
  if (devs.length <= 3) return devs.map((d) => `${displayModel(d.replace(/^(Samsung|Apple|Google) /, ""))} 등`).join(", ");
  const fam = (re, label) => {
    const ns = devs.map((d) => d.match(re)?.[1]).filter(Boolean).map(Number);
    if (!ns.length) return null;
    const lo = Math.min(...ns), hi = Math.max(...ns);
    return `${label}${lo === hi ? lo : `${lo}~${hi}`}`;
  };
  const bits = [fam(/iphone (\d+)/i, "iPhone "), fam(/galaxy s ?(\d+)/i, "S"),
    fam(/galaxy z (?:fold|flip) ?(\d+)/i, "Z"), fam(/pixel (\d+)/i, "Pixel ")].filter(Boolean);
  return `${bits.length ? `${bits.join(", ")} 등 ` : ""}${devs.length}종`;
}
// Maker store: price per storage, then what the maker pays for each old phone
// by condition, with the latest move against the value before it.
function StoreTables({ offer: o }) {
  const devices = [...new Set(o.tradeValues.map((v) => v.device))];
  const at = (device, condition) => {
    const line = o.tradeValues.filter((v) => v.device === device && v.condition === condition)
      .sort((a, b) => b.first.localeCompare(a.first));
    if (!line.length) return "—";
    const diff = line[1] ? line[0].value - line[1].value : 0;
    return <>{money(line[0].value, 0)}{diff ? <small> {diff < 0 ? "▼" : "▲"}{money(Math.abs(diff), 0)} ({line[0].first.slice(5)})</small> : null}</>;
  };
  const conditions = TRADE_CONDITIONS.filter(([k]) => o.tradeValues.some((v) => v.condition === k));
  const best = (d) => Math.max(...o.tradeValues.filter((v) => v.device === d).map((v) => v.value));
  return <div className="cal-tier-box">
    <table className="cal-tiers"><thead><tr><th>용량</th><th>RRP</th><th>판매가</th><th>인하</th></tr></thead>
      <tbody>{[...new Map(o.sizes.map((s) => [s.storage, s])).values()].sort((a, b) => a.msrp - b.msrp).map((s) => <tr key={s.storage}>
        <td>{s.storage || "기본"}</td><td>{s.msrp > s.price ? <s>{money(s.msrp, 2)}</s> : money(s.msrp, 2)}</td>
        <td><b>{money(s.price, 2)}</b>{s.lowest < s.price ? <small> 일부 색상 {money(s.lowest, 2)}</small> : null}</td><td>{s.msrp > s.price ? `−${money(s.msrp - s.price, 0)}` : "없음"}</td></tr>)}</tbody></table>
    {devices.length > 0 && <><table className="cal-tiers"><thead><tr><th>반납 기기</th>{conditions.map(([k, label]) => <th key={k}>{o.brand === "Samsung" ? "현금 TIV(최대)" : label}</th>)}</tr></thead>
      <tbody>{devices.sort((a, b) => best(b) - best(a)).map((d) => <tr key={d}><td>{d.replace(/iPhone |Galaxy /, "")}</td>
        {conditions.map(([k]) => <td key={k}>{at(d, k)}</td>)}</tr>)}</tbody></table>
      <p>{o.brand === "Samsung"
        ? "새 폰 구매 없이 반납만 할 때 금액 (삼성 공식 대행 Likewize). 새 폰을 살 때 받는 크레딧은 이와 별도이며, 기종별 금액은 확인하지 못함."
        : "가벼운 손상: 작동·화면·외관은 정상이나 흠집 있음. 작동 불가·외관 파손은 $0(재활용). 13 이전 기종은 정상 값만 수집."}</p></>}
  </div>;
}

// Credit by returned-phone tier (best first) for each plan: a number, or the
// text that says why there is none. One source for bar, hover card and table.
function tradeRows(o) {
  const ti = o.record?.tradeIn;
  const plans = o.record?.planTiers || [];
  const status = o.record?.legacy?.tierStatus || {};
  const cell = (g, i) => {
    const v = g.amountsByPlanTier?.[i];
    // The plan does not get this offer at all (price floor or too few Picks).
    if (o.tierLabels?.[i] === "미적용") return "—";
    if (v == null) {
      // "Not eligible" can mean this entity only; tierLabels already tells a
      // plan without the offer from an amount that is just not public.
      if (["미확인", "비공개"].includes(o.tierLabels?.[i])) return o.tierLabels[i];
      return ["ineligible", "not_applicable"].includes(status[(plans[i]?.label || "").toLowerCase()]) ? "—" : "미확인";
    }
    // Shared promotions list the largest model's credit; this model's is the cap.
    return Math.round(Math.min(v, ...[o.tierCredits?.[i], o.credit].filter((n) => n != null)));
  };
  return (ti?.required ? ti.generationTiers || [] : []).map((g, n) => {
    const devices = tradeDevices(g);
    const value = g.tivMin != null ? `TIV $${g.tivMin}${g.tivMax ? `~${g.tivMax}` : " 이상"}` : null;
    return { g, n, devices, value, cells: plans.map((_, i) => cell(g, i)),
      name: g.devicesText ? `${devices} AC 또는 ${value}` : value || devices || (n ? "그 아래 반납폰" : "최고 금액 반납폰") };
  });
}
// Lower tiers whose amounts differ from the best one.
const lowerTiers = (o) => {
  const [top, ...rest] = tradeRows(o);
  return rest.filter((t) => t.cells.some((v, i) => typeof v === "number" && v !== top.cells[i]));
};
// One calendar line per returned-phone tier; a single null line without tiers.
const tierLanes = (o) => {
  const lower = tierCells(o) ? lowerTiers(o) : [];
  return lower.length ? [tradeRows(o)[0], ...lower] : [null];
};

// Every phone the carrier names for each tier; a phone already in a better tier
// is not repeated below it.
function TierDevices({ rows, carrier, apple }) {
  const seen = new Set();
  const tiers = rows.map(({ g, n, value }) => {
    const lists = g.deviceLists?.length ? g.deviceLists
      : (g.eligibleDevices || []).length > 3 ? ["iPhone", "Galaxy", "Pixel", "기타"].map((maker) => ({ maker,
          devices: g.eligibleDevices.filter((d) => (["iPhone", "Galaxy", "Pixel"].find((m) => d.includes(m)) || "기타") === maker)
            .map((d) => d.replace(/^(Samsung|Apple|Google) /, "").replace(new RegExp(`^${maker} `), "").replace(/^S (?=\d)/, "S").replace(" +", "+")) })) : [];
    const fresh = lists.map((l) => ({ ...l, devices: l.devices.filter((d) => !seen.has(`${l.maker} ${d}`)) })).filter((l) => l.devices.length);
    fresh.forEach((l) => l.devices.forEach((d) => seen.add(`${l.maker} ${d}`)));
    return { n, value, fresh, count: new Set(fresh.flatMap((l) => l.devices.map((d) => `${l.maker} ${d}`))).size };
  }).filter((t) => t.count);
  if (!tiers.length) return carrier === "T-Mobile" ? <p>T-Mobile은 Tier마다 예시 기종만 공개하고 전체 목록은 공개하지 않음</p> : null;
  return <>
    {tiers.map((t) => <details key={t.n} className="cal-tier-devices">
      <summary>Tier{t.n + 1} 반납 기종 {t.n ? "추가 " : ""}{t.count}종{t.value ? ` · ${t.value}` : ""}</summary>
      {t.fresh.map((l, i) => <div key={i}><b>{l.maker}{l.anyCondition ? " AC" : ""}</b> {l.devices.join(", ")}</div>)}
    </details>)}
    {apple && <p>기종 구분은 Apple 스토어의 T-Mobile 크레딧 기준 · {apple.date} 확인, 상태 양호, 목록 {apple.listed}종 중 {apple.read}종</p>}
    {rows.some((r) => r.value) && <p>TIV는 기기 상태 질문에 답한 뒤 나온 금액 · 위 Tier 기종도 TIV가 모자라면 아래 Tier 적용</p>}
  </>;
}

function TradeTable({ offer: o }) {
  const rows = tradeRows(o);
  if (!rows.length) return null;
  const cur = o.currency || "USD";
  const plans = o.record.planTiers || [];
  return <div className="cal-tier-box cal-trade-box">
    <table className="cal-tiers cal-trade">
      <thead><tr><th>T/I Tier별 크레딧</th>{plans.map((p) => <th key={p.label}>{p.label}</th>)}</tr></thead>
      <tbody>{rows.map(({ g, n, devices, value, name, cells }) => <tr key={n}>
        <td><b>Tier{n + 1}</b> {g.devicesText ? <>{devices} <i>AC</i><small>또는 {value}</small></> : name}</td>
        {cells.map((v, i) => <td key={plans[i].label}>{typeof v === "number" ? money(v, 0, cur) : v}</td>)}
      </tr>)}
      {rows.length === 1 && o.record.carrier === "Verizon" && (o.record.lineActions || []).join() === "UPG"
        && !rows[0].g.eligibleDevices?.includes("Apple iPhone 12") && <tr><td>그보다 오래된 폰</td>{plans.map((p) => <td key={p.label}>미확인</td>)}</tr>}
      </tbody>
    </table>
    <TierDevices rows={rows} carrier={o.record.carrier} apple={o.record.legacy?.deviceListsRead} />
  </div>;
}

export function explainOffer(o, country) {
  const r = o.record;
  const cur = o.currency || "USD";
  const rows = [];
  const add = (label, text) => { if (text) rows.push([label, text]); };
  const creditTxt = o.credit != null ? `최대 ${money(o.credit, 0, cur)}` : null;
  const termTxt = o.termMonths ? `${o.termMonths}개월` : null;
  const pt = o.periodText || "";

  if (r) {
    // What the customer actually has to DO, first: trade in, just buy
    // on installment, add a companion device, or bring their own.
    const ti0 = r.tradeIn || {};
    add("조건", o.isBundle
      ? `폰 개통하면서 ${o.benefitModel || "번들 기기"} 함께 구매 · T/I 없음`
      : o.isByod
        ? "내 기기 그대로 사용 · Port-in + Simplicity 개통 · 새 기기 구매/반납 없음"
        : ti0.required
          ? "T/I + 개통"
          : o.isPlain ? "진행 중인 기기 할인 없음 · RRP로 EIP"
          : o.category === "EIP"
            ? "T/I 없음 · EIP 개통만"
            : o.category === "ETC"
              ? `요금제/혜택 할인 (${o.title || "ETC"}) · T/I 없음`
              : null);
    // verizon.com shows one public upgrade price; its authorized retailers state
    // the add-a-line condition and that upgrade deals are personalized.
    if (r.carrier === "Verizon" && !o.isBundle && ["EIP", "T/I"].includes(o.category) && (r.lineActions || []).join() === "UPG")
      add("UPG", "계정마다 금액이 다를 수 있음 · 대리점 안내로는 최대 $1,020은 쓰던 폰으로 회선을 추가할 때 적용");
    // T-Mix plans give Picks; a device discount uses some up. One-line counts
    // from the plan catalog (the calendar's MRC is one line too).
    const picks = r.legacy?.picksRequired;
    if (picks) {
      const ok = Object.entries(T_MIX_PICKS).filter(([, n]) => n >= picks).map(([label]) => T_MIX_NAMES[label]);
      add("T-Mix", `혜택을 Pick으로 골라 쓰는 요금제 · 1회선 기준 ${Object.entries(T_MIX_PICKS).map(([label, n]) => `${T_MIX_NAMES[label]} ${n}개`).join(", ")}`);
      const less = (o.record?.planTiers || []).filter((t) => t.picks && t.credit != null).map((t) => `${t.picks}개 ${money(t.credit, 0)}`);
      add("필요 Pick", `${picks}개 (할부 기간 내내 유지) · ${less.length ? `적게 쓰면 ${less.join(", ")}` : `1회선이면 ${ok.join(", ")}${ok.length > 1 ? " 가능" : "만 가능"}`}`);
    }
    // Benefit headline from category + recorded credit/monthly/retail.
    const bits = [];
    if (o.isBundle) {
      bits.push(`번들 기기 ${o.benefitModel || ""} 최대 ${o.credit != null ? money(o.credit, 0, cur) : "미확인"} 할인`);
      if (termTxt) bits.push(`${termTxt} 분할 차감`);
      bits.push("폰 가격 할인 아님");
    } else if (o.isByod) {
      bits.push(`Simplicity ${o.monthly != null ? `${money(o.monthly, 0, cur)}/mo` : "미확인"} (AutoPay + Port-in 할인 적용)`);
      bits.push("기기 할인 아님 · 요금 할인");
      const m = o.multiLine;
      if (m) add(`${m.lines}회선`, `월 ${money(m.total, 0, cur)} (회선당 ${money(m.total / m.lines, 0, cur)}) · 계정 크레딧 월 ${money(m.monthlyCredit, 0, cur)} × ${m.months}개월 = ${money(m.monthlyCredit * m.months, 0, cur)} · 신규 고객이 ${m.lines}회선 새로 개통 · AutoPay + Port-in 할인 적용 (Port-in 대신 타 통신사 청구서 가능)`);
    } else {
      if (creditTxt) bits.push(`${CATEGORY_KO[o.category] || o.category} ${creditTxt}`);
      if (termTxt && o.credit != null) bits.push(`${termTxt} 분할 차감`);
      if (o.monthly != null) bits.push(`기기 월 ${money(o.monthly, 2, cur)}`);
      if (o.retail != null) bits.push(`RRP ${money(o.retail, 2, cur)}`);
      if (o.mrcSwitch != null) add("Port-in", `월 ${money(o.mrcSwitch, 2, cur)} (요금제 Port-in 할인 후 + 기기 48개월 분할)`);
    }
    add("혜택", bits.length ? bits.join(" · ") : o.title);
    if (o.phones?.length) {
      const names = [...new Set(o.phones.map(displayModel))];
      add("대상 폰", `${names.slice(0, 8).join(", ")}${names.length > 8 ? ` 등 ${names.length}종` : ""}`);
    }

    // Per-tier amounts are in the TierTable above this list.
    const hasTiers = !!(r.planTiers || []).length;
    if (!hasTiers) {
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
    if (th && hasTiers)
      add("요금제 조건", `AutoPay 월 $${th[1]}+`);
    else if (hasTiers && o.tierLabels?.some((v) => v === "미적용"))
      add("요금제 조건", `${planGate(o)} · 하위 요금제도 구매는 가능하지만 이 크레딧은 없음`);

    const lines = [...new Set((r.lineActions || []).map((a) => LINE_KO[a]).filter(Boolean))];
    add("Line", lines.length ? lines.join(" · ") : "미확인");

    const ti = r.tradeIn || {};
    if (ti.required) {
      // Amounts by phone are in the TradeTable above this list.
      add("T/I", ["필수", ti.anyCondition ? "AC (아래 Tier 표에 표시된 기종)"
        : ti.anyCondition === false ? "상태 무관이라는 약관 문구 없음" : "상태 조건 미확인",
        (ti.generationTiers || []).length ? null : "대상 기종 미확인"].filter(Boolean).join(" · "));
    } else if (ti.required === false) {
      add("T/I", "없음");
    }

    const cautions = [];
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

    add("공식 프로모션", (r.legacy?.officialOffers || []).map((p) =>
      `코드 ${p.code} · 시작 ${p.startDate || "미확인"}${p.endDate ? ` · 종료 ${p.endDate}` : ""}`).join(" / "));
    add("반납폰 참고", (r.legacy?.officialOffers || []).flatMap((p) => p.sisterExamples || []).map((s) =>
      `${s.examples.map((e) => `${e.device} ${money(e.credit, 0)}`).join(", ")} (같은 금액의 다른 요금제용 ${s.code} 예시)`).join(" / "));
    add("기간", [
      termTxt && o.credit != null ? `${termTxt} 분할` : null,
      r.endDate ? `종료 ${r.endDate}` : pt ? `종료일 없음 · ${pt}` : null,
    ].filter(Boolean).join(" · "));
  } else if (country === "CA" && o.card) {
    const c = o.card, isRv = o.category === "RV";
    add("혜택", o.monthly != null
      ? `${o.line} ${o.termMonths}개월 · 기기 월 ${money(o.monthly, 2, cur)}`
        + `${o.planFrom != null ? ` · 요금제 ${money(o.planFrom, 0, cur)}+ · 합계 월 ${money(o.mrcHigh, 2, cur)}+` : ""}`
      : "기기 월액 미확인");
    if (isRv) add("반납", `종료 시 반납, 계속 쓰려면 ${o.buyout != null ? money(o.buyout, 2, cur) : "미확인 금액"} 추가 납부`);
    else add("반납", "없음 (할부 완납 후 본인 소유)");
    if (!isRv && o.derived) add("계산", `RV 월 ${money(c.returnProgram.monthly, 2, cur)} + 반납 면제금 ${money(c.returnProgram.buyout, 2, cur)} ÷ ${o.termMonths}개월`);
    if (!isRv && o.monthly == null) add("주의", o.carrier === "Telus" ? "EIP 월액 미확인 · 반납 면제금이 결제 화면에만 표시됨" : "통신사 목록에 RV 월액만 있어 EIP 월액은 미확인");
    if (c.upfrontSavings > 0)
      add("할인", `upfront savings ${money(c.upfrontSavings, 0, cur)}`);
    if (o.retail != null) add("RRP", money(o.retail, 2, cur));
    const past = (c.pastPrices || []).map((p) => [p, isRv ? p.rv : p.eip]).filter(([, v]) => v != null);
    if (past.length) add("이전 월액", past.slice(-3).map(([p, v]) => `${money(v, 2, cur)} (${p.from}~${p.to})`).join(", "));
    add("기간", `종료일 없음 · ${pt}`);
  } else if (o.channelGroup) {
    const bits = [];
    if (o.upfront != null) bits.push(`기기값 ${money(o.upfront, 2, cur)}`);
    if (o.credit != null) bits.push(`할인 ${money(o.credit, 0, cur)}`);
    if (o.monthly != null) bits.push(`기기 월 ${money(o.monthly, 2, cur)}${termTxt ? ` × ${termTxt}` : ""}`);
    if (o.retail != null) bits.push(`RRP ${money(o.retail, 2, cur)}`);
    add("혜택", bits.length ? bits.join(" · ") : null);
    if (o.channelGroup === "NR") add("요금제", "포함 안 됨 (원하는 통신사 요금제를 따로 가입)");
    else if (o.upfront != null) {
      add("요금제", o.planMonthly != null
        ? `${o.planName} 월 ${money(o.planMonthly, 2, cur)} 가입 필수${o.carrier === "Tracfone" ? " (3개월 $50을 나눈 값)" : " (자동결제 기준)"}`
        : "가입 필수, 요금제 이름은 미확인");
      if (o.prepayTotal != null) add("개통일 결제", `기기 ${money(o.upfront, 2, cur)} + 요금제 ${o.prepayMonths}개월 ${money(o.prepayTotal, 0, cur)} = ${money(o.upfront + o.prepayTotal, 2, cur)} (세금 별도)`);
    }
    const cond = [];
    if (o.planName && o.upfront == null) cond.push(`${o.planName}${o.planMonthly != null ? ` ${money(o.planMonthly, 1)}` : ""} 요금제 신규 회선`);
    if (o.parentCarrier) cond.push(`${o.parentCarrier} 하위`);
    const pc = o.planCondition || "";
    if (/switch|port/i.test(pc)) cond.push("Port-in 필수");
    if (/trade-in/i.test(pc) && !o.requiresBroadband) cond.push("T/I 필수");
    if (/any condition/i.test(pc)) cond.push("AC (Any Condition)");
    const prepay = pc.match(/prepay for (\d+) months/i);
    if (prepay) cond.push(`요금제 ${prepay[1]}개월 선납`);
    const planName = pc.match(/on (?:a |our )?([A-Z][A-Za-z ]*?(?:Unlimited|Plan)[A-Za-z ]*?)(?: plan)?(?:\.| when| Find|$)/)
      || pc.match(/of our ([A-Z][A-Za-z ]*?Plan)\b/);
    if (planName && !o.planName) cond.push(`${planName[1].trim()} 요금제`);
    const months = pc.match(/(\d+)-month .*?\(\$(\d+)\)/i) || pc.match(/(\d+)-month \$(\d+)/i);
    if (months && !o.planName) cond.push(`${months[1]}개월 $${months[2]} 요금제`);
    if (!cond.length && pc) cond.push(pc);
    if (o.requiresBroadband) cond.unshift(`${o.category === "T/I" ? "T/I + " : ""}휴대폰 회선 개통 (자사 인터넷 가입자만 가능)`);
    add("조건", cond.join(" · "));
    add("출처", o.sourceNote);
    add("기간", o.statedEndDate ? `종료 ${o.statedEndDate}` : `종료일 없음 · ${pt}`);
  } else if (o.store) {
    const { msrp, price } = o.store;
    if (o.moves?.length) add("RRP 변동", o.moves.map((m) => `${m.storage} ${moveText(m)}`).join(" · "));
    add("할인", msrp > price ? `RRP ${money(msrp, 2)}에서 ${money(msrp - price, 0)} 인하해 ${money(price, 2)} · 반납 없이 적용` : "RRP 그대로 판매");
    if (o.tradeMax && o.tradeDevice) add("T/I", `${o.tradeDevice} 정상 상태 T/I 시 예상 ${money(o.tradeMax, 0)} · 다른 기종은 로그인해야 보임`);
    else if (o.tradeMax) add("T/I", `최대 ${money(o.tradeMax, 0)}${o.brand === "Samsung" ? " · RRP 인하와 함께 적용되는지는 페이지에 없음" : ""}`);
    add("기간", pt);
  } else if (o.category === "참고") {
    add("실구매가", o.netPrice != null
      ? `RRP ${money(o.retail, 2, cur)} − TIV 최대 ${money(o.credit, 0, cur)}${o.tradeDevice ? ` (${o.tradeDevice} 반납)` : ""} = ${money(o.netPrice, 2, cur)} · 24개월 월 ${money(o.monthly, 2, cur)}`
      : `TIV 최대 ${creditTxt || "미확인"} · RRP 미확인이라 실구매가 미확인`);
    add("기간", pt);
  } else {
    // Ended history entities and anything else without a live record.
    add("혜택", `${CATEGORY_KO[o.category] || o.category}${creditTxt ? ` ${creditTxt}` : ""}`);
    add("기간", pt);
  }

  const summary = o.isBundle
    ? `${o.carrier} ${displayModel(o.model)} 개통 시 번들 ${o.benefitModel || "기기"} 최대 ${o.credit != null ? money(o.credit, 0, cur) : "미확인"} 할인${termTxt ? ` · ${termTxt}` : ""}`
    : o.isByod
      ? `${o.carrier} BYOD · Simplicity ${o.monthly != null ? `${money(o.monthly, 0, cur)}/mo` : "미확인"} · Port-in 할인`
      : `${o.carrier} ${vendorLabel(o.brand)} ${displayModel(o.model)} · ${categoryLabel(o.category)}`
    + `${creditTxt ? ` ${creditTxt}` : o.monthly != null ? ` 월 ${money(o.monthly, 2, cur)}` : o.upfront != null ? ` 기기값 ${money(o.upfront, 2, cur)}` : ""}`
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
  const fields = sourceFields(o);
  // Explanation first (what to do, benefit, conditions), then the crawl
  // evidence it came from (screenshot + raw terms text).
  const { rows, summary } = explainOffer(o, country);
  return <div className="cal-offer-detail">
    <p className="cal-evidence-summary">{summary}</p>
    <details className="cal-dropdown cal-offer-conditions" open>
      <summary>프로모션 설명</summary>
      {rows.length
        ? <dl className="cal-explain">{rows.map(([label, text], i) =>
            <div key={i}><dt>{label}</dt><dd>{text}</dd></div>)}</dl>
         : <p>미확인</p>}
    </details>
    <div className="cal-offer-evidence-wrap">
    <details className="cal-dropdown cal-offer-evidence" open>
      <summary>크롤링 증거 {observed && <small>· 수집 {observed}</small>}</summary>
      {sourceUrl && <p><a href={sourceUrl} target="_blank" rel="noreferrer">출처 원본 페이지 ↗</a>
        {r?.source?.label && <span> {r.source.label}</span>}</p>}
      {img
        ? <a href={img.src} target="_blank" rel="noreferrer">
            <small className="cal-evidence-label">{img.label}</small>
            <img src={img.src} alt="수집 시점 오퍼 상세 캡처" loading="lazy"
              onError={() => setImgIdx(imgIdx + 1)} /></a>
        : <p className="cal-evidence-none">캡처 이미지 없음 — 아래 수집 원본이 증거</p>}
      {fields.length > 0 && <dl className="cal-explain cal-source-fields">{fields.map(([label, text]) =>
        <div key={label}><dt>{label}</dt><dd>{text}</dd></div>)}</dl>}
      {raw && <pre className="cal-raw-text">{raw.slice(0, 1200)}</pre>}
    </details>
    </div>
  </div>;
}

// Up to four findings about the shown account(s), computed from its own
// offers only. Each says something actionable or is left out.
const PAIRS = [
  ["S", /^galaxy s26 ultra$/i, /^iphone 18 pro max$/i],
  ["Z", /^galaxy z fold8$/i, /^iphone duo$/i],
  ["FE", /^galaxy s26 fe$/i, /^iphone 17e$/i],
  ["S 기본", /^galaxy s26$/i, /^iphone 18 pro$/i],
];
const moveText = (m) => `${money(m.from, 0)} → ${money(m.to, 0)} (${mmdd(parseDate(m.date))})`;
const PRICE_KEYS = [["mrcHigh", "월", "/mo"], ["netPrice", "실구매가", ""], ["upfront", "기기값", ""], ["monthly", "기기 월", "/mo"], ["credit", "크레딧", ""]];
export function buildInsights(all, today) {
  const offers = all;
  const live = offers.filter((o) => o.status === "ongoing");
  const phones = live.filter((o) => !o.isCommon && !o.isBundle && !o.isByod && !o.isSimple
    && (o.brand === "Samsung" || o.brand === "Apple"));
  const cur = offers[0]?.currency || "USD";
  const usd = (v, d = 2) => money(v, d, cur);
  const name = (o) => displayModel(o.model);
  const cards = [];

  // A maker's own store: what is marked down today.
  const store = live.filter((o) => o.store);
  if (store.length && store.length === live.length && new Set(live.map((o) => o.carrier)).size === 1) {
    const cut = store.filter((o) => o.credit).sort((a, b) => b.credit - a.credit);
    // List prices that moved in the last two weeks come first: they are news, a markdown may be old.
    const moved = [...new Map(store.filter((o) => o.moves?.some((m) => parseDate(m.date) > today - 14 * DAY)).map((o) => [o.model, o])).values()]
      .sort((a, b) => b.moves[0].to - a.moves[0].to);
    return [...(moved.length ? [{ tag: "RRP 변동", title: `${moved.length}개 모델 ${moved.every((o) => o.moves.every((m) => m.to > m.from)) ? "인상" : "변동"}`,
      lines: moved.slice(0, 4).map((o) => `${name(o)} ${o.moves[0].storage} ${moveText(o.moves[0])}`) }] : []), { tag: "RRP 인하", title: cut.length ? `${store.length}개 모델 중 ${cut.length}개 인하` : "인하 없음",
      lines: cut.slice(0, 3).map((o) => `${name(o)} ${usd(o.store.msrp, 0)} → ${usd(o.store.price, 0)}`) }];
  }

  // Several accounts on screen: who is cheapest for each flagship.
  const accounts = [...new Set(live.map((o) => o.carrier))];
  if (accounts.length > 1) {
    for (const re of [PAIRS[0][1], PAIRS[0][2], PAIRS[1][1], PAIRS[1][2]]) {
      const rows = accounts.map((a) => phones.filter((o) => o.carrier === a && re.test(o.model) && o.mrcHigh != null && o.upfront == null)
        .sort((x, y) => x.mrcHigh - y.mrcHigh)[0]).filter(Boolean).sort((x, y) => x.mrcHigh - y.mrcHigh);
      if (rows.length > 1) cards.push({ tag: `${name(rows[0])} MRC 비교 (상위 요금제)`,
        title: `${rows[0].carrier} ${usd(rows[0].mrcHigh)} 최저`,
        lines: [rows.slice(1).map((o) => `${o.carrier} ${usd(o.mrcHigh)}`).join(" · ")] });
    }
    if (cards.length) return cards;
  }

  // 1. Same-segment price gap, SS against its Co.A counterpart.
  const gaps = PAIRS.flatMap(([, ss, coa]) => {
    for (const [key, label, unit] of PRICE_KEYS) {
      // Prepaid MRC is just the plan, equal for every phone: compare device price.
      const best = (re) => phones.filter((o) => re.test(o.model) && o[key] != null && !(key === "mrcHigh" && o.upfront != null))
        .sort((a, b) => key === "credit" ? b[key] - a[key] : a[key] - b[key])[0];
      const s = best(ss), c = best(coa);
      if (s && c) return [{ s, c, key, label, unit, d: Math.round((s[key] - c[key]) * 100) / 100 }];
    }
    return [];
  });
  if (gaps.length) {
    const say = (g) => g.d === 0 ? "동일" : g.key === "credit"
      ? `SS ${usd(Math.abs(g.d), 0)} ${g.d > 0 ? "많음" : "적음"}` : `SS ${usd(Math.abs(g.d))} ${g.d > 0 ? "비쌈" : "저렴"}`;
    cards.push({ tag: `SS vs Co.A (${gaps[0].label}${gaps[0].key === "mrcHigh" && gaps[0].s.econ?.length ? ", High" : ""})`,
      title: `${name(gaps[0].s)} ${say(gaps[0])}`,
      lines: [`${usd(gaps[0].s[gaps[0].key])} vs ${name(gaps[0].c)} ${usd(gaps[0].c[gaps[0].key])}`,
        gaps.slice(1, 3).map((g) => `${name(g.s)}↔${name(g.c)} ${say(g)}`).join(" · ")].filter(Boolean) });
  } else {
    const count = (b) => phones.filter((o) => o.brand === b).length;
    cards.push({ tag: "SS vs Co.A 오퍼 수", title: `SS ${count("Samsung")} · Co.A ${count("Apple")}`,
      lines: ["같은 급끼리 비교할 가격은 아직 없음"] });
  }

  // 2. What the plan ladder pushes customers towards.
  const ladders = phones.filter((o) => !o.isPlain).map((o) => {
    const t = (l) => (o.econ || []).find((e) => e.label === l && e.totalMonthly != null);
    return { o, h: t("High"), m: t("Mid"), l: t("Low") };
  }).filter((r) => r.h && (r.m || r.l));
  if (ladders.length) {
    const plan = (e) => shortPlan(e.plan?.name || e.label);
    const flipped = ladders.filter((r) => r.m && r.m.totalMonthly > r.h.totalMonthly)
      .sort((a, b) => (b.m.totalMonthly - b.h.totalMonthly) - (a.m.totalMonthly - a.h.totalMonthly));
    if (flipped.length) {
      const { o, h, m } = flipped[0];
      cards.push({ tag: "요금제 유도", title: `${plan(m)}가 ${plan(h)}보다 비싼 오퍼 ${flipped.length}건`,
        lines: [`${name(o)}: ${plan(m)} ${usd(m.totalMonthly)} > ${plan(h)} ${usd(h.totalMonthly)}`,
          `크레딧 차이 ${usd(h.creditTotal - (m.creditTotal ?? 0), 0)} 때문에 상위 요금제가 유리`] });
    } else {
      const r = ladders.find((x) => x.l && PAIRS[0][1].test(x.o.model)) || ladders.find((x) => x.l);
      if (r) cards.push({ tag: "요금제 유도", title: `${plan(r.h)} 선택 시 월 +${usd(r.h.totalMonthly - r.l.totalMonthly)}`,
        lines: [`${name(r.o)}: ${plan(r.l)} ${usd(r.l.totalMonthly)} → ${plan(r.h)} ${usd(r.h.totalMonthly)}`,
          `크레딧은 ${usd((r.h.creditTotal ?? 0) - (r.l.creditTotal ?? 0), 0)} 더 줌`] });
    }
  }

  const prepaid = phones.filter((o) => o.upfront != null && o.planMonthly != null);
  if (prepaid.length) {
    const o = [...prepaid].sort((a, b) => a.upfront - b.upfront)[0];
    cards.push({ tag: "요금제 필수", title: `기기값 ${usd(o.upfront, 0)}여도 월 ${usd(o.planMonthly)}`,
      lines: [`${name(o)}: ${o.planName} 가입 필수`,
        o.prepayTotal != null ? `개통일 결제 ${usd(o.upfront + o.prepayTotal)}` : null].filter(Boolean) });
  }

  // 3. How much depends on handing a phone back.
  const back = phones.filter((o) => o.category === "T/I" || o.category === "RV");
  const keep = phones.filter((o) => o.category === "EIP" && !o.isPlain);
  if (back.length || keep.length) {
    const rv = back.some((o) => o.category === "RV");
    const top = (list) => rv
      ? list.filter((o) => o.monthly != null).sort((a, b) => a.monthly - b.monthly)[0]
      : list.filter((o) => o.credit != null).sort((a, b) => b.credit - a.credit)[0];
    const val = (o) => rv ? `최저 월 ${usd(o.monthly)}` : `최대 ${usd(o.credit, 0)}`;
    const b = top(back), k = top(keep);
    cards.push({ tag: rv ? "RV vs EIP" : "T/I vs EIP",
      title: rv ? `RV ${back.length} · EIP ${keep.length}` : `T/I ${back.length} · EIP ${keep.length}`,
      lines: [b && `${rv ? "RV" : "T/I"} ${val(b)} (${name(b)})`, k && `EIP ${val(k)} (${name(k)})`].filter(Boolean) });
  }

  // 4. What moved in the last week, by name.
  const recent = (t) => t != null && t >= today - 6 * DAY && t <= today;
  const names = (list) => [...new Set(list.map((o) => name(o)))];
  const fresh = names(offers.filter((o) => !o.isPlain && !o.seeded && o.status === "ongoing" && recent(o.first)));
  // "Ended" is a phone whose offers of that kind are all gone; one of several
  // ending is listed apart, and new terms on the same offer are a change.
  const gone = offers.filter((o) => !o.isPlain && o.status === "ended_observed" && recent(o.last));
  const kinds = (list) => [...new Set(list.map((o) => `${name(o)} ${categoryLabel(o.category)}`))];
  const ended = kinds(gone.filter((o) => !o.sameKindLive));
  const partly = kinds(gone.filter((o) => o.sameKindLive));
  const moved = [...new Set([
    ...offers.filter((o) => o.status === "replaced" && recent(o.last) && o.credit != null && o.newCredit != null && o.newCredit !== o.credit)
      .map((o) => `${name(o)} ${o.category} ${usd(o.credit, 0)} → ${usd(o.newCredit, 0)}`),
    ...live.flatMap((o) => (o.changes || []).filter((c) => recent(parseDate(c.date)) && c.from.length === 1 && c.to.length === 1)
      .map((c) => `${name(o)} ${o.category} ${usd(c.from[0], 0)} → ${usd(c.to[0], 0)}`))])];
  const some = (list) => list.slice(0, 3).join(", ") + (list.length > 3 ? ` 외 ${list.length - 3}` : "");
  const ends = live.map((o) => o.statedEndDate || o.record?.endDate).filter((d) => d && parseDate(d) >= today).sort()[0];
  cards.push({ tag: "최근 7일", title: fresh.length || ended.length || partly.length || moved.length
    ? [`새로 수집 ${fresh.length}`, moved.length ? `변경 ${moved.length}` : null, `종료 ${ended.length}`].filter(Boolean).join(" · ") : "변동 없음",
    lines: [fresh.length ? `새로 수집: ${some(fresh)}` : null, moved.length ? `크레딧 변경: ${some(moved)}` : null,
      ended.length ? `종료: ${some(ended)}` : null, partly.length ? `일부 종료 (같은 유형 진행 중): ${some(partly)}` : null,
      ends ? `다음 종료 예정 ${ends}` : null].filter(Boolean) });
  return cards;
}

export function CalendarView({ deep, freshness, status, catalog, manufacturer, canada, channels, history, country, onCountryChange }) {
  const [carriers, setCarriers] = useState(() => [country === "CA" ? "Bell" : "AT&T"]); // default: one account only (AT&T first), null = all
  const [brand, setBrand] = useState("삼성+애플"); // default: AT&T account, Samsung+Apple side by side by price
  const [category, setCategory] = useState("All");
  // Both country switches (page header and filter panel) land here: the other
  // country's account or category would leave an empty calendar.
  useEffect(() => {
    setCarriers([country === "CA" ? "Bell" : "AT&T"]);
    setCategory("All");
    setSelected(null);
  }, [country]);
  const [statusFilter, setStatusFilter] = useState("ongoing");
  // Days shown before today: "14" (default), "28", "all" or a start date.
  const [range, setRangeState] = useState(loadRange);
  // Insights start as one line; the web remembers the reader's choice.
  const [insightOpen, setInsightOpen] = useState(() => { try { return !window.matchMedia(PHONE).matches && localStorage.getItem("cal-insights") === "open"; } catch { return false; } });
  const toggleInsights = (open) => { setInsightOpen(open); if (!phone) try { localStorage.setItem("cal-insights", open ? "open" : "closed"); } catch { /* private mode */ } };
  const setRange = (v) => { setRangeState(v); try { localStorage.setItem("cal-range", v); } catch { /* private mode */ } };
  const [majorOnly, setMajorOnly] = useState(false); // default: every model shown (A series included)
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(null);
  const [planPanel, setPlanPanel] = useState(null); // tier econ whose plan benefits show in the right panel
  const [panelOpen, setPanelOpen] = useState(() => window.innerWidth > 760); // phone: bars first, filters on demand
  // left panel: open by default at narrow 188px, toggle to collapse
  const [zoom, setZoom] = useState("day");
  const [tivOpen, setTivOpen] = useState(true);
  const [phone, setPhone] = useState(() => matchMedia(PHONE).matches);
  useEffect(() => {
    const mq = matchMedia(PHONE), on = () => setPhone(mq.matches);
    mq.addEventListener("change", on);
    return () => mq.removeEventListener("change", on);
  }, []);
  const [phoneView, setPhoneView] = useState("bars"); // "bars" | "cards"
  const cards = phone && phoneView === "cards";
  const [colW, setColW] = useState(DEFAULT_COL_W); // drag header edges to resize each column
  const laneH = phone ? PHONE_LANE_H : LANE_H, labelH = phone ? PHONE_LABEL_H : 0;
  // Phone: the detail fills the screen, so the back button closes it.
  const detailOpen = phone && !!selected;
  useEffect(() => {
    if (!detailOpen) return;
    const back = () => setSelected(null);
    window.history.pushState({ detail: true }, "");
    window.addEventListener("popstate", back);
    return () => { window.removeEventListener("popstate", back); if (window.history.state?.detail) window.history.back(); };
  }, [detailOpen]);
  // Laptop width with the detail column open: drop Acct (one account shown) and
  // Category (bar color says it) so the bars stay in view.
  const compact = !!selected && window.innerWidth > 1100 && window.innerWidth < 1700;
  const [detailW, setDetailW] = useState(460); // docked detail column, drag its left edge
  const resizeDetail = (e) => {
    e.preventDefault();
    const x0 = e.clientX;
    const move = (ev) => setDetailW(Math.max(340, Math.min(window.innerWidth * 0.6, detailW + x0 - ev.clientX)));
    const up = () => { window.removeEventListener("pointermove", move); window.removeEventListener("pointerup", up); };
    window.addEventListener("pointermove", move);
    window.addEventListener("pointerup", up);
  };
  const openDetail = (o) => {
    setSelected(o); setPlanPanel(null);
    if (window.innerWidth < 1700) setPanelOpen(false); // filters fold to make room; ☰ reopens
  };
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
  const brands = useMemo(() => ["삼성+애플", "All", ...new Set(allOffers.map((o) => o.brand)
    .sort((a, b) => brandRank(a) - brandRank(b)).map(vendorLabel))], [allOffers]);

  const filtered = allOffers.filter((o) => {
    const q = query.trim().toLowerCase();
    const major = /s26|z fold8|z flip8|galaxy a\d+|iphone 1[78]|iphone air|iphone duo|pixel 11|razr/i.test(o.model);
    return (!majorOnly || major)
      && (!carriers || carriers.includes(o.carrier))
      // Carrier-wide offers have no device brand; they must not vanish
      // under the default SS+Co.A filter.
      && (brand === "All" || (brand === "삼성+애플" ? (o.brand === "Samsung" || o.brand === "Apple" || o.brand === COMMON
        // A maker's own store picked by name shows that maker's phones.
        || (carriers && o.store)) : vendorLabel(o.brand) === brand))
      && (category === "All" || o.category === category)
      && (statusFilter === "all" || o.status === "ongoing")
      && (!q || `${o.carrier} ${o.brand} ${o.model} ${o.category} ${o.title || ""}`.toLowerCase().includes(q));
  });

  // A maker's own store: its trade-in values run under its promotions, same dates.
  const tiv = useMemo(() => country !== "US" ? [] : ["Apple", "Samsung"]
    .filter((b) => carriers?.includes(`${b}닷컴`))
    .map((b) => ({ brand: b, ...tivTrend(manufacturer, b) })).filter((t) => t.rows.length), [country, carriers, manufacturer]);
  const hasTiv = tiv.length > 0;

  const hasTiers = filtered.some((o) => tierLanes(o)[0]);
  const shownCols = Object.keys(colW).filter((k) => !phone
    && (k !== "tier" || hasTiers) && (!compact || (k !== "act" && k !== "cat")));
  const has = (k) => shownCols.includes(k);
  const LEFT_W = shownCols.reduce((a, k) => a + colW[k], 0);

  // Timeline window: the chosen look-back up to today, never before the first
  // regular observation day unless asked for ("전체" or a picked date).
  const { start, baseDays, viewDays, today } = useMemo(() => {
    const shown = allOffers.filter((o) => !carriers || carriers.includes(o.carrier));
    const lasts = shown.map((o) => o.last).filter(Boolean);
    const firsts = allOffers.map((o) => o.first).filter(Boolean);
    const now = parseDate(new Intl.DateTimeFormat("en-CA", { timeZone: "America/New_York" }).format(new Date()));
    const anchor = Math.max(now, ...lasts);
    // Modal firstSeen = first regular collection day; older seeded snapshots
    // must not drag in empty pre-observation weeks.
    const freq = new Map();
    for (const t of firsts) freq.set(t, (freq.get(t) || 0) + 1);
    const modeFirst = firsts.length
      ? [...freq.entries()].sort((a, b) => b[1] - a[1])[0][0] : anchor;
    const begin = range === "all" ? Math.min(anchor, ...shown.map((o) => o.first).filter(Boolean))
      : /^\d+$/.test(range) ? Math.max(Math.min(modeFirst, anchor), anchor - +range * DAY)
      : Math.min(parseDate(range) || anchor, anchor);
    // With TIV rows the chosen range fills the screen and a year lies to the left.
    const from = hasTiv ? Math.min(begin, anchor - 365 * DAY) : begin;
    return { start: from, baseDays: (anchor - from) / DAY + 1, viewDays: (anchor - begin) / DAY + 1, today: anchor };
  }, [allOffers, carriers, range, hasTiv]);
  // Element in state, not a ref: the grid mounts only after data loads, and a
  // mount-time effect on a ref measured nothing and left the axis at min width.
  const [scrollEl, setScrollEl] = useState(null);
  const [scrollW, setScrollW] = useState(0);
  useEffect(() => {
    const el = scrollEl;
    if (!el) return;
    const ro = new ResizeObserver(() => setScrollW(el.clientWidth));
    ro.observe(el); setScrollW(el.clientWidth);
    return () => ro.disconnect();
  }, [scrollEl]);
  const scale = hasTiv ? ZOOMS.find(([k]) => k === zoom)[2] : null;
  const dayW = scale ? Math.max(scale, (scrollW - LEFT_W) / baseDays)
    : phone ? Math.max(5, scrollW / viewDays) // the chosen range always fills the screen
    : Math.min(DAY_W_MAX, Math.max(DAY_W, Math.floor((scrollW - LEFT_W) / viewDays)));
  // Days after today only fill the leftover width; no bar ever enters them.
  const totalDays = Math.max(baseDays, Math.floor((scrollW - LEFT_W) / dayW));
  const weeks = [];
  for (let t = start; t < start + totalDays * DAY;) {
    const next = Math.min(start + totalDays * DAY, mondayOf(t) + 7 * DAY);
    weeks.push({ t, days: (next - t) / DAY });
    t = next;
  }
  // Header cells of a zoomed-out scale: runs of days sharing a label.
  const spans = (labelOf) => {
    const out = [];
    for (let t = start; t < start + totalDays * DAY; t += DAY) {
      const label = labelOf(fmtDate(t));
      if (out.at(-1)?.label === label) out.at(-1).days++; else out.push({ t, label, days: 1 });
    }
    return out;
  };
  const monthOf = (d) => `${+d.slice(0, 4)}년 ${+d.slice(5, 7)}월`;
  const topSpans = scale ? spans(zoom === "week" ? monthOf : (d) => `${d.slice(0, 4)}년`) : [];
  const noGrid = scale && zoom === "month"; // week lines would be a few px apart
  const monthSpans = scale && zoom === "month" ? spans(monthOf) : [];
  const isNow = ({ t, days }) => t <= today && today < t + days * DAY;
  // Long ranges scroll: open them at today, not at the oldest day.
  useEffect(() => { if (scrollEl) scrollEl.scrollLeft = scrollEl.scrollWidth; }, [scrollEl, start, dayW]);
  const x = (t) => Math.max(0, Math.min(totalDays, (t - start) / DAY)) * dayW;
  // Launch dates inside the visible dates; labels that would touch go one line down.
  const ends = [];
  const shownBrands = new Set(filtered.map((o) => o.brand));
  const launches = country !== "US" ? [] : LAUNCHES.filter((l) => shownBrands.has(l.brand)).map((l) => ({ ...l, t: parseDate(l.date) }))
    .filter((l) => l.t >= start && l.t <= today).sort((a, b) => a.t - b.t).map((l) => {
      const text = `${l.label} ${mmdd(l.t)}`, left = x(l.t), width = text.length * 7 + 18;
      const at = Math.max(0, Math.min(left, totalDays * dayW - width)); // near the right edge the label sits left of its line
      let lane = ends.findIndex((e) => e <= at);
      if (lane < 0) lane = ends.length;
      ends[lane] = at + width;
      return { ...l, text, left, at, lane };
    });

  // Group into carrier x brand x model x category rows with lane packing.
  const rows = useMemo(() => {
    const map = new Map();
    for (const o of filtered) {
      if (/^(iphone|galaxy|samsung|apple)$/i.test(o.model.trim())) continue;
      const condition = o.line || "미확인";
      const key = `${o.carrier}|${o.brand}|${o.model}|${o.category}|${condition}`;
      if (!map.has(key)) map.set(key, { key, carrier: o.carrier, brand: o.brand, model: o.model, category: o.category, categoryLabel: o.categoryLabel, condition, offers: [] });
      map.get(key).offers.push(o);
    }
    const carrierRank = (c) => { const i = [...US_CARRIERS, ...STR_ACCOUNTS, ...NR_ACCOUNTS, ...CA_CARRIERS].indexOf(c); return i < 0 ? 9 : i; };
    const catRank = (c) => CATEGORIES.indexOf(c);
    // Model retail price (max observed across carriers/offers) drives the
    // price-descending order; models without a known retail sink to the
    // bottom of their group, never sorted by an invented price.
    for (const row of map.values()) {
      // Row retail is this carrier's own price, never the max across
      // carriers/manufacturer-direct (Samsung.com 1TB $1,650 must not
      // label the AT&T row whose detail says $1,400.04).
      const own = row.offers.map((o) => o.retail).filter((v) => v != null);
      row.retail = own.length ? Math.min(...own) : null;
      row.seg = segOf(row.brand, row.model);
    }
    // Same model, one position across carriers even when retail differs.
    const modelRetail = {};
    const priceKey = (row) => row.model;
    for (const row of map.values())
      modelRetail[priceKey(row)] = Math.max(modelRetail[priceKey(row)] ?? -1, row.retail ?? -1);
    const condRank = (c) => {
      const order = ["NEW", "AAL", "UPG", "BYOD+"];
      const i = order.findIndex((k) => c.startsWith(k));
      return i < 0 ? 99 : i;
    };
    const list = [...map.values()].sort((a, b) =>
      a.seg.rank - b.seg.rank
      || brandRank(a.brand) - brandRank(b.brand) || a.brand.localeCompare(b.brand)
      || generationCohort(b.model) - generationCohort(a.model)
      || modelRetail[priceKey(b)] - modelRetail[priceKey(a)]
      || a.model.localeCompare(b.model)
      || carrierRank(a.carrier) - carrierRank(b.carrier)
      || catRank(a.category) - catRank(b.category)
      || condRank(a.condition) - condRank(b.condition)
      || a.condition.localeCompare(b.condition));
    for (const row of list) {
      const kept = new Map();
      // Twin campaigns with the same top credit: one line, unless a plan amount differs.
      const stated = (o) => (o.tierCredits || []).filter((c) => c != null).length;
      row.offers = [...row.offers].sort((a, b) => stated(b) - stated(a)).filter((o) => {
        const k = `${o.credit}|${o.monthly}|${o.line}|${o.first}|${o.last}|${o.status}`;
        const same = (x) => (o.tierCredits || []).every((c, i) => c == null || c === x.tierCredits?.[i]);
        if (kept.get(k)?.some(same)) return false;
        kept.set(k, [...(kept.get(k) || []), o]); return true;
      });
      row.offers.sort((a, b) => (b.credit || 0) - (a.credit || 0));
      // One line per offer, so its amounts sit on the same line as its bar.
      row.lines = row.offers.flatMap((o) => tierLanes(o).map((tier) => ({ o, tier })));
      row.tiered = row.lines.some((l) => l.tier);
    }
    list.forEach((row, i) => { row.groupStart = i > 0 && list[i - 1].seg.rank !== row.seg.rank; });
    return list;
  }, [filtered, allOffers, start, today]);

  const insights = useMemo(() => buildInsights(
    allOffers.filter((o) => !carriers || carriers.includes(o.carrier)), today), [allOffers, carriers, today]);

  // Click shows that account only; Ctrl/Cmd+click adds or removes one.
  const pickCarrier = (c, e) => {
    const next = !(e.ctrlKey || e.metaKey) || !carriers ? [c]
      : carriers.includes(c) ? carriers.filter((x) => x !== c) : [...carriers, c];
    if (next.length) setCarriers(next);
    setSelected(null);
  };
  const staleCarriers = country === "US"
    ? [...new Set([...US_CARRIERS.filter((c) => deep?.[c]?.meta?.stale && parseDate(deep[c].meta.snapshotDate) < today - DAY),
      ...allOffers.filter((o) => o.stale).map((o) => o.carrier)])].filter((c) => !carriers || carriers.includes(c)) : [];
  // Counted in the browser, so it also shows when the collection itself stopped.
  const stopped = Object.entries(freshness?.sources || {}).flatMap(([source, s]) => {
    const account = FRESH_ACCOUNT[source] || source;
    if (source.startsWith("캐나다") !== (country === "CA") || (carriers && !carriers.some((c) => c.toLowerCase() === account.toLowerCase()))) return [];
    const days = s.readDate ? Math.round((today - parseDate(s.readDate)) / DAY) : null;
    if (days == null || days >= 3) return [`${source} ${days == null ? "수집 기록 없음" : `${days}일째 새 수집 없음`}`];
    return s.problem === "unchanged" ? [`${source} ${s.unchangedDays}일째 값이 그대로, 확인 필요`] : [];
  });
  const carried = country === "US" && (!carriers || carriers.includes("Verizon"))
    ? (deep?.Verizon?.promotions || []).filter((r) => r.carriedFrom && r.carriedFrom !== r.observedDate) : [];
  const carriedDays = carried.map((r) => r.carriedFrom).sort();
  const older = carried.length ? `Verizon ${deep.Verizon.promotions.length}건 중 ${carried.length}건은 Mid·Low가 이전 확인값 (${
    [...new Set([carriedDays[0], carriedDays.at(-1)])].map((d) => mmdd(parseDate(d))).join("~")})` : null;
  const snapshotDates = country === "US"
    ? US_CARRIERS.map((c) => `${c} ${deep?.[c]?.meta?.snapshotDate || "미확인"}`).join(" · ")
    : `캐나다 ${canada?.observedDate || "미확인"} · CAD · 24개월 RV 기준`;

  if (country === "US" && !deep) return <div className="overview-loading">딥 데이터 로딩 중…</div>;
  if (country === "CA" && !canada) return <div className="overview-loading">캐나다 데이터 로딩 중… (다음 수집 후 표시)</div>;

  return <section className={`cal-shell ${panelOpen ? "panel-open" : "panel-closed"} ${selected ? "detail-open" : ""}`}
    style={{ "--detail-w": `${detailW}px` }}>
    <aside className="cal-filters">
      <button className="cal-panel-toggle" onClick={() => setPanelOpen(!panelOpen)}
        aria-expanded={panelOpen} title={panelOpen ? "필터 패널 접기" : "필터 패널 펼치기"}>
        {panelOpen ? "◀ 접기" : "☰ 필터"}
        {!panelOpen && <span className="cal-picked"> {[carriers ? carriers.join(", ") : "전체",
          brand === "삼성+애플" ? "SS+Co.A" : brand, category === "All" ? null : category, query || null].filter(Boolean).join(" · ")}</span>}</button>
      <div className="cal-country" role="tablist" aria-label="국가">
        <button className={country === "US" ? "active" : ""} onClick={() => { onCountryChange("US"); }}>{panelOpen ? "🇺🇸 미국" : "US"}</button>
        <button className={country === "CA" ? "active" : ""} onClick={() => { onCountryChange("CA"); }}>{panelOpen ? "🇨🇦 캐나다" : "CA"}</button>
      </div>
      {phone && !panelOpen && <>
        <div className="cal-strip" aria-label="어카운트">{(country === "US" ? ACCOUNT_GROUPS.flatMap((g) => g.accounts) : carrierNames)
          .filter((c) => allOffers.some((o) => o.carrier === c)).map((c) => <button key={c} aria-pressed={!!carriers?.includes(c)}
            className={carriers?.includes(c) ? "active" : ""} onClick={(e) => pickCarrier(c, e)}>{c}</button>)}</div>
        <div className="cal-strip" aria-label="브랜드">{brands.map((b) => <button key={b} aria-pressed={brand === b}
          className={brand === b ? "active" : ""} onClick={() => setBrand(b)}>{b === "삼성+애플" ? "SS+Co.A" : b === "All" ? "전체" : b}</button>)}</div>
      </>}
      {panelOpen && <>
      <h3>FILTERS</h3>
      <p className="cal-filter-label">어카운트{phone ? "" : " (Ctrl+클릭: 여러 개)"}</p>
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
                aria-pressed={!!carriers?.includes(c)}
                className={`${carriers?.includes(c) ? "active" : ""} ${n ? "" : "cal-chip-empty"}`}
                title={n ? c : `${c} 수집 대기 (다음 수집 후 표시)`}
                onClick={(e) => pickCarrier(c, e)}>{c} <small>{n || "수집 대기"}</small></button>;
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
        className={brand === b ? "active" : ""} onClick={() => setBrand(b)}>{b === "삼성+애플" ? "SS+Co.A" : b}</button>)}</div>
      <p className="cal-filter-label">카테고리</p>
      <div className="cal-chip-row">{["All", ...(country === "CA" ? CA_CATEGORIES : CATEGORIES)].map((c) => <button key={c}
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
      <p className="cal-filter-label">기간 (오늘까지)</p>
      <div className="cal-chip-row">{RANGES.map(([v, label]) => <button key={v}
        className={range === v ? "active" : ""} onClick={() => setRange(v)}>{label}</button>)}</div>
      <label className="cal-range-date">시작일
        <input type="date" value={fmtDate(today - (viewDays - 1) * DAY)} max={fmtDate(today)}
          onChange={(e) => e.target.value && setRange(e.target.value)} /></label>
      <label className="cal-search"><Search size={13} />
        <input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="모델 검색" /></label>
      <div className="cal-row-count"><strong>{rows.length}</strong> ROWS · 오퍼 {filtered.length}건</div>
      <div className="cal-legend">
        {(country === "CA" ? CA_CATEGORIES : [...CATEGORIES, PLAIN]).map((c) => <span key={c}><i className={`cal-swatch cat-${c.replace("/", "")}`} />{c === PLAIN ? "RRP (할인 없음)" : c}</span>)}
      </div>
      </>}
    </aside>

    <div className="cal-main">
      <div className="cal-titlebar">
        <strong>{country === "US" ? "North America Promotion Calendar" : "Canada Promotion Calendar"}</strong>
        <span>{snapshotDates}</span>
        {phone && <span className="cal-zoom" role="group" aria-label="보기 방식">{[["bars", "캘린더"], ["cards", "목록"]].map(([k, label]) =>
          <button key={k} aria-pressed={phoneView === k} className={phoneView === k ? "active" : ""} onClick={() => setPhoneView(k)}>{label}</button>)}</span>}
        {hasTiv && !cards && <span className="cal-zoom" role="group" aria-label="날짜 간격">{ZOOMS.map(([k, label]) =>
          <button key={k} aria-pressed={zoom === k} className={zoom === k ? "active" : ""} onClick={() => setZoom(k)}>{label}</button>)}</span>}
        {staleCarriers.length > 0 && <span className="cal-stale">{staleCarriers.join(", ")} 이전 수집본</span>}
        {stopped.map((t) => <span key={t} className="cal-stale">{t}</span>)}
        {older && <span className="cal-older" title="High 크레딧은 매일 새로 확인합니다. Mid·Low 금액은 버라이즌이 조회를 거절한 날 마지막 확인값을 씁니다.">{older}</span>}
      </div>

      <details className="cal-insights" open={insightOpen} onToggle={(e) => toggleInsights(e.currentTarget.open)}>
      <summary><strong>{carriers?.length === 1 ? `${carriers[0]} ` : ""}인사이트</strong>
        {insights.map((c) => <span key={c.tag} title={`${c.tag}: ${c.title}`}><small>{c.tag}</small><b>{c.title}</b></span>)}
        <em>{insightOpen ? "접기 ▴" : "펼치기 ▾"}</em></summary>
      <div className="cal-summary" aria-label="어카운트 인사이트">
        {insights.map((c, i) => <div key={c.tag} className={`cal-summary-card ${i ? "" : "hero"}`}>
          <small>{c.tag}</small>
          <strong>{c.title}</strong>
          {c.lines.map((l) => <span key={l}>{l}</span>)}
        </div>)}
      </div></details>

      {cards ? <>
        <OfferCards rows={rows} showCarrier={carriers?.length !== 1} onOpen={openDetail} />
        {!rows.length && <p className="empty">조건에 맞는 프로모션이 없습니다. 필터를 넓혀보세요.</p>}
        {hasTiv && <button className="cal-more" onClick={() => setPhoneView("bars")}>캘린더에서 TIV 추이 보기</button>}
      </> : <div className={`cal-scroll ${!phone && scrollW && scrollW < LEFT_W + 200 ? "cal-narrow" : ""} ${phone && totalDays * dayW <= scrollW + 1 ? "cal-fit" : ""} ${dayW < 11 ? "cal-tight" : ""}`} ref={setScrollEl}>
        <div className="cal-grid" style={{ width: LEFT_W + totalDays * dayW, "--left-w": `${LEFT_W}px`, "--screen-w": `${scrollW}px` }}>
          {/* gantt header */}
          <div className="cal-gantt-head cal-rowline">
            {!phone && <div className="cal-left cal-colheads">
              {has("act") && colHead("act", "Acct")}{colHead("vendor", "Vendor")}{has("seg") && colHead("seg", "Seg")}{colHead("model", "Model")}
              {has("cat") && colHead("cat", "Category")}{has("tier") && colHead("tier", "Tier")}{has("cond") && colHead("cond", country === "CA" ? "월 납부금" : "Condition")}
            </div>}
            {scale ? topSpans.map((g) => <div key={g.t} className="cal-week cal-span" style={{ width: g.days * dayW }}><span>{g.days * dayW < 30 ? "" : g.days * dayW < 72 ? g.label.split(" ").at(-1) : g.label}</span></div>)
              : weeks.map(({ t, days }) => <div key={t} className={`cal-week ${isNow({ t, days }) ? "current" : ""}`}
              style={{ width: days * dayW }}>W{isoWeek(t)}<small>{fmtDate(t).slice(5)}</small></div>)}
          </div>
          <div className="cal-day-head cal-rowline">
            {!phone && <div className="cal-left" />}
            {scale && (zoom === "week" ? weeks : monthSpans).map((g) => <div key={g.t} className={`cal-day mon ${isNow(g) ? "today" : ""}`}
              style={{ width: g.days * dayW }}>{zoom === "week" ? g.days * dayW < 40 ? null : <><small>{mmdd(g.t)}</small>W{isoWeek(g.t)}</> : g.days * dayW < 30 ? null : g.label.split(" ")[1]}</div>)}
            {!scale && Array.from({ length: totalDays }, (_, i) => {
              const t = start + i * DAY;
              const dow = new Date(t).getUTCDay();
              return <div key={i} title={fmtDate(t)}
                className={`cal-day ${dow === 1 ? "mon" : ""} ${dow === 0 || dow === 6 ? "weekend" : ""} ${t === today ? "today" : ""} ${t > today ? "future" : ""}`}
                style={{ width: dayW }}>
                <small>{t === today ? "오늘" : "일월화수목금토"[dow]}</small>{new Date(t).getUTCDate()}
              </div>;
            })}
          </div>

          <div className="cal-body">
            <div className="cal-today" style={{ left: LEFT_W + x(today) + dayW / 2 }} title={`오늘 ${fmtDate(today)} (미국 동부)`} />
            {launches.map((l) => <div key={l.label} className={`cal-launch ${l.brand}`} style={{ left: LEFT_W + l.left }} />)}
            {launches.length > 0 && <div className="cal-row cal-rowline cal-launch-row" style={{ height: ends.length * 18 + 8 }}>
              {!phone && <div className="cal-left"><b>출시일</b></div>}
              <div className="cal-timeline" style={{ width: totalDays * dayW, backgroundImage: "none" }}>
                {launches.map((l) => <a key={l.label} className={`cal-launch-tag ${l.brand}`} style={{ left: l.at, top: 4 + l.lane * 18 }}
                  href={l.url} target="_blank" rel="noreferrer" title={`${l.label} 출시 ${l.date} (출처 열기)`}>{l.text}</a>)}
              </div>
            </div>}
            {rows.map((row) => (
              <div key={row.key}
              className={`cal-row cal-rowline brand-${row.brand} ${row.groupStart ? "group-start" : ""}`}
              style={{ height: labelH + row.lines.length * laneH + 7 }}>
              {phone ? <div className="cal-left cal-phone-label" onClick={() => openDetail(row.offers[0])}>
                <span className={`cal-vendor vendor-${row.brand}`}><b>{vendorLabel(row.brand)}</b></span>
                <strong>{displayModel(row.model)}</strong><em className={`cal-cat cat-${row.category.replace("/", "")}`}>{row.categoryLabel || categoryLabel(row.category)}</em>
                <small>{[carriers?.length !== 1 && row.carrier, row.seg.label, row.condition, row.retail != null && `RRP ${money(row.retail, 0, row.offers[0].currency)}`].filter(Boolean).join(" · ")}{row.offers.some(checkNote) && <i className="cal-verify">확인 필요</i>}</small>
              </div> : <div className="cal-left cal-rowlabel" data-offer={row.offers[0].id} onClick={() => openDetail(row.offers[0])}>
                {has("act") && <span className={`cal-act act-${row.carrier.replace(/[^a-z]/gi, "")}`} style={{ width: colW.act }}>{row.carrier}</span>}
                <span className={`cal-vendor vendor-${row.brand}`} style={{ width: colW.vendor }}><b>{vendorLabel(row.brand)}</b></span>
                {has("seg") && <span className={`cal-seg seg-${row.brand}`} style={{ width: colW.seg }}>{row.seg.label}</span>}
                <span className="cal-model" style={{ width: colW.model }}><b>{displayModel(row.model)}</b>{(row.retail != null || launchNote(row, country)) && <small>{row.retail != null && ((s) => s && s.price < s.msrp ? <><s>{money(s.msrp, 0)}</s> <b className="cal-cut">{money(s.price, 0)}</b></> : `${row.offers[0]?.currency === "CAD" ? "CA" : ""}${money(row.retail, 0)}`)(row.offers.find((o) => o.store && o.status === "ongoing")?.store)}{launchNote(row, country) && <i className="cal-launched">{launchNote(row, country)}</i>}</small>}</span>
                {has("cat") && <span style={{ width: colW.cat }}><b className={`cal-cat cat-${row.category.replace("/", "")}`}>{row.categoryLabel || categoryLabel(row.category)}</b></span>}
                {has("tier") && <span className={`cal-tiercol ${row.tiered ? "split" : ""}`} style={{ width: colW.tier }}>
                  {row.tiered && row.lines.map(({ o, tier }, i) => <b key={i} data-offer={o.id}
                    className={tier?.n ? "lower" : i ? "next" : ""} onClick={(e) => { e.stopPropagation(); openDetail(o); }}>
                    {tier ? <>Tier{tier.n + 1}{tier.g.anyCondition ? <small>AC</small> : null}</> : "–"}</b>)}</span>}
                {has("cond") && <span className="cal-cond" style={{ width: colW.cond }} title={row.condition}>{country === "CA" && row.offers[0].card
                  ? <b className="cal-pay">{[...new Set(row.offers.map((o) => o.monthly == null ? "미확인" : money(o.monthly, 1, o.currency)))].join(" / ")}</b>
                  : row.condition}{row.offers.some(checkNote) && <em className="cal-verify">확인 필요</em>}</span>}
              </div>}
              <div className="cal-timeline" style={{ width: totalDays * dayW, "--week-w": `${7 * dayW}px`, "--mon": `${(weeks[0].days % 7) * dayW}px`, ...(noGrid && { backgroundImage: "none" }) }}>
                {row.lines.flatMap(({ o, tier }, li) => {
                  const segs = (o.segments?.length ? o.segments : [{ first: o.first, last: o.last }])
                    .filter((s, i, all) => i === all.length - 1 || !s.last || s.last >= start); // earlier runs before the visible dates
                  return segs.map((seg, si) => {
                    const single = seg.first === seg.last;
                    const left = x(seg.first ?? start);
                    // Observed period only: cap at the last observed day,
                    // never into the future.
                    const segEnd = Math.min((seg.last ?? today) + DAY, today + DAY);
                    const width = Math.max(dayW, x(segEnd) - left);
                    const from = seg.first != null && seg.first < start ? `${mmdd(seg.first)}~` : "";
                    return <button key={`${o.id}-${li}-${si}`}
                      className={`cal-bar cat-${o.category.replace("/", "")} ${single ? "single" : ""} ${tier?.n ? "lower" : ""} ${seg.move ? seg.down ? "down" : "up" : ""} ${o.status !== "ongoing" ? "ended" : ""} ${selected?.id === o.id ? "selected" : ""}`}
                      style={{ left, width, top: (phone ? 2 : 6) + li * laneH }}
                      data-offer={o.id}
                      aria-label={`${row.carrier} ${displayModel(row.model)} ${row.categoryLabel || categoryLabel(o.category)}${tier ? ` Tier${tier.n + 1}` : ""} 상세`}
                      onClick={() => openDetail(o)}>
                      {si === segs.length - 1 && (phone ? <PhoneBarText offer={o} width={width} tier={tier} /> : <BarText offer={o} width={width} tier={tier} />)}
                      {!phone && from && width > (tier?.g.tivMin != null ? BAR_TIV_W + 80 : BAR_FULL_W + 60) && <span className="cal-bar-from">{from}</span>}
                    </button>;
                  });
                })}
              </div>
            </div>))}
            {!rows.length && <p className="empty">조건에 맞는 프로모션이 없습니다. 필터를 넓혀보세요.</p>}
            {hasTiv && <div className="cal-row cal-rowline cal-tiv-head">
              <div className="cal-left"><button aria-expanded={tivOpen} onClick={() => setTivOpen(!tivOpen)}>{tivOpen ? "▼" : "▶"} TIV 추이 <small>{tivOpen ? "접기" : "펼치기"}</small></button></div>
              <div className="cal-timeline" style={{ width: totalDays * dayW, backgroundImage: "none" }} />
            </div>}
            {hasTiv && tivOpen && tiv.flatMap(({ brand: b, points, rows: devices, today: seen }) => devices
              .filter((r) => !query.trim() || `${b}닷컴 ${r.device}`.toLowerCase().includes(query.trim().toLowerCase()))
              .map((r, n, all) => {
                const steps = [];
                r.values.forEach((v, i) => {
                  const first = parseDate(points[i].date), prev = steps.at(-1);
                  if (v == null || prev?.v === v) return;
                  if (prev) prev.end = first;
                  steps.push({ v, first, end: parseDate(seen) + DAY, move: prev ? v - prev.v : 0 });
                });
                return <div key={`tiv-${r.device}`} className={`cal-row cal-rowline brand-${b} ${n && all[n - 1].seg.rank !== r.seg.rank ? "group-start" : ""}`} style={{ height: (phone ? 26 : 0) + LANE_H + 7 }}>
                  {phone ? <div className="cal-left cal-phone-label tiv"><span className={`cal-vendor vendor-${b}`}><b>{vendorLabel(b)}</b></span><strong>{displayModel(r.device)}</strong>
                    <em className={r.total < 0 ? "cal-down" : r.total > 0 ? "cal-up" : ""}>{r.total ? `누적 ${r.total < 0 ? "▼" : "▲"}${money(Math.abs(r.total), 0)}` : "변동 없음"}</em></div> : <div className="cal-left cal-rowlabel">
                    {has("act") && <span className="cal-act" style={{ width: colW.act }}>{b}닷컴</span>}
                    <span className={`cal-vendor vendor-${b}`} style={{ width: colW.vendor }}><b>{vendorLabel(b)}</b></span>
                    {has("seg") && <span className={`cal-seg seg-${b}`} style={{ width: colW.seg }}>{r.seg.label}</span>}
                    <span className="cal-model" style={{ width: colW.model }}><b>{displayModel(r.device)}</b><small>{money(r.now, 0)}</small></span>
                    {has("cat") && <span style={{ width: colW.cat }}>TIV</span>}
                    {has("tier") && <span style={{ width: colW.tier }} />}
                    {has("cond") && <span className="cal-cond" style={{ width: colW.cond }}>{r.total ? <b className={r.total < 0 ? "cal-down" : "cal-up"}>누적 {r.total < 0 ? "▼" : "▲"}{money(Math.abs(r.total), 0)}</b> : r.moves.some(Boolean) ? "누적 동일" : "변동 없음"}</span>}
                  </div>}
                  <div className="cal-timeline" style={{ width: totalDays * dayW, "--week-w": `${7 * dayW}px`, "--mon": `${(weeks[0].days % 7) * dayW}px`, ...(noGrid && { backgroundImage: "none" }) }}>
                    {steps.filter((p) => p.end > start).map((p) => {
                      const left = x(p.first), width = x(p.end) - left;
                      const moved = p.move ? `${p.move < 0 ? "▼" : "▲"}${money(Math.abs(p.move), 0)}` : "";
                      const text = [`${money(p.v, 0)} ${moved}`.trim(), money(p.v, 0)].find((v) => width >= v.length * 7 + 14);
                      return <div key={p.first} className={`cal-bar cat-TIV ${p.move < 0 ? "down" : p.move > 0 ? "up" : ""}`} style={{ left, width: Math.max(2, width - 1), top: 6 }}
                        title={`${displayModel(r.device)} ${money(p.v, 0)}${moved ? ` (${moved})` : ""} · ${fmtDate(p.first)}부터`}>
                        {text && <span className="cal-bt cal-bt-line">{text}</span>}</div>;
                    })}
                  </div>
                </div>;
              }))}
          </div>
        </div>
      </div>}

    </div>

    {!phone && <HoverCard root={scrollEl} offers={filtered} country={country} />}
    {selected && <aside className="cal-detail cal-right-panel" aria-label="프로모션 상세">
      <i className="cal-detail-resize" onPointerDown={resizeDetail} title="드래그로 너비 조절" />
      <div className="cal-detail-scroll">
        <div className="cal-detail-head">
          <strong>{selected.carrier} · {vendorLabel(selected.brand)} {displayModel(selected.model)} · {selected.categoryLabel || categoryLabel(selected.category)}</strong>
          <span>{selected.line} · {selected.periodText}</span>
          {launchOf(selected.model) && <span>미국 출시일 <a href={launchOf(selected.model).url} target="_blank" rel="noreferrer">{launchOf(selected.model).date}</a></span>}
          {checkNote(selected) && <span className="cal-verify-note">{checkNote(selected)}</span>}
          {readNote(selected) && <span>{readNote(selected)}</span>}
          {termsNote(selected) && <span>{termsNote(selected)}</span>}
          <button onClick={() => setSelected(null)}>닫기</button>
        </div>
        <div className="cal-detail-layout">
        <div className="cal-detail-body">
          {selected.store ? <StoreTables offer={selected} /> : tierCells(selected) ? <><TierTable offer={selected} planPanel={planPanel} onPlan={setPlanPanel} /><TradeTable offer={selected} /></>
          : <div className="cal-detail-mrc">
            <small>{selected.isBundle ? `번들 기기 할인 (폰 MRC 아님)` : selected.isByod ? "BYOD 요금 (기기값 없음)" : selected.card ? "월 납부금 (기기, CAD)" : selected.isSimple ? `MRC (Simplicity ${money(selected.simplePrice)} + 기기)` : selected.isCommon ? "혜택 금액" : selected.category === "참고" ? "실구매가 (RRP − TIV)" : selected.upfront != null && selected.mrcHigh == null ? "기기값 (요금제 별도)" : "MRC"}</small>
            <strong>{selected.isBundle ? `${selected.benefitModel || "번들 기기"} 최대 ${selected.credit != null ? money(selected.credit, 0, selected.currency) : "미확인"}`
              : selected.isByod ? `${selected.monthly != null ? `${money(selected.monthly, 0, selected.currency)}/mo` : "미확인"}${selected.multiLine ? ` · ${multiLineText(selected.multiLine, selected.currency)}` : ""}`
              : selected.isSimple ? `${money(selected.mrcSimple, 2)}/mo`
              : selected.isCommon ? amountText(selected)
              : selected.card ? (selected.monthly != null ? `${money(selected.monthly, 2, selected.currency)}/mo` : "미확인")
              : selected.mrcHigh != null ? `${money(selected.mrcHigh, 2, selected.currency)}/mo${selected.under ? " 미만" : ""}`
              : selected.netPrice != null ? money(selected.netPrice, 2, selected.currency)
              : selected.upfront != null ? money(selected.upfront, 2, selected.currency)
              : selected.monthly != null ? `기기 ${money(selected.monthly, 2, selected.currency)}/mo` : "미확인"}</strong>
            <span>{selected.isBundle ? "폰 개통 시 번들 기기 동시구매 · T/I 없음" : selected.isByod ? "내 기기 그대로 · Port-in + Simplicity · T/I·구매 없음" : ""}{!selected.isBundle && !selected.isByod && selected.upfront != null ? `${selected.planMonthly != null ? `${selected.planName} ${money(selected.planMonthly, 1)} + ` : ""}기기값 ${money(selected.upfront, 2, selected.currency)} (1회)` : ""}{selected.upfront != null && selected.credit != null && !selected.isBundle ? " · " : ""}{!selected.isBundle && !selected.isByod && selected.credit != null ? `크레딧 ${money(selected.credit, 0, selected.currency)}` : !selected.isBundle && !selected.isByod && selected.saveOverTerm != null ? `24개월 절감 ${money(selected.saveOverTerm, 2, selected.currency)}` : selected.upfront != null || selected.isBundle || selected.isByod ? "" : selected.planMonthly != null ? `${selected.planName} ${money(selected.planMonthly, 1)} + 기기값 (크레딧 총액은 비공개)` : "크레딧 해당 없음"}
              {selected.card && selected.mrcHigh != null ? ` · 요금제 포함 ${money(selected.mrcHigh, 2, selected.currency)}+/mo` : ""}
              {!selected.isByod && !selected.card && selected.monthly != null ? ` · 기기 ${money(selected.monthly, 2, selected.currency)}/mo` : ""}
              {selected.buyout != null ? ` · buyout ${money(selected.buyout, 2, selected.currency)}` : ""}
              {selected.planFrom != null ? ` · 요금제 ${money(selected.planFrom, 0, selected.currency)}+/mo` : ""}
              {selected.retail != null ? ` · RRP ${money(selected.retail, 2, selected.currency)}` : ""}
              {selected.termMonths ? ` · ${selected.termMonths}개월` : ""}</span>
          </div>}
        </div>
        </div>
        <OfferDetail key={selected.id} offer={selected} country={country} />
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
    </aside>}
  </section>;
}
