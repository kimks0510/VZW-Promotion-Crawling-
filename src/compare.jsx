import React, { useMemo, useState } from "react";
import { ShieldCheck } from "lucide-react";
import { findPlan } from "./plans.jsx";
import { shortPlanName, tierCell } from "./deep.jsx";
import { vendorLabel } from "./calendar.jsx";

// Samsung (당사) vs same-tier competitors, Apple first. MRC (plan + device
// after bill credit, 1-line AutoPay, taxes/fees excluded) is the headline;
// credit alone never decides. Model tiers are role-based on the current
// lineup in the collected data, not price alone; candidate names are in
// priority order and the first one present in the carrier's deep data wins.

export const MODEL_TIERS = [
  { id: "ultra", label: "Ultra / Pro Max", desc: "최상위 바형 플래그십",
    models: { Samsung: ["Galaxy S26 Ultra"], Apple: ["iPhone 18 Pro Max"],
      Google: ["Pixel 11 Pro XL"], Motorola: [] } },
  { id: "pro", label: "Pro / Plus", desc: "상위 플래그십",
    models: { Samsung: ["Galaxy S26+"], Apple: ["iPhone 18 Pro"],
      Google: ["Pixel 11 Pro"], Motorola: [] } },
  { id: "base", label: "기본형", desc: "표준 플래그십 (Co.A는 현행 기본형 iPhone 17)",
    models: { Samsung: ["Galaxy S26"], Apple: ["iPhone 17"],
      Google: ["Pixel 11"], Motorola: ["Motorola edge - 2026", "edge 2026"] } },
  { id: "fold", label: "폴더블 (북형)", desc: "대화면 폴더블",
    models: { Samsung: ["Galaxy Z Fold8"], Apple: ["iPhone Duo"],
      Google: ["Pixel 11 Pro Fold"], Motorola: ["Motorola razr fold 2026", "razr fold 2026"] } },
  { id: "flip", label: "플립형", desc: "클램셸 폴더블 (Co.A/Co.G 해당 모델 없음)",
    models: { Samsung: ["Galaxy Z Flip8", "Galaxy Z Flip7"], Apple: [],
      Google: [], Motorola: ["Motorola razr+ 2026", "razr ultra - 2025", "Motorola razr - 2026"] } },
  { id: "fe", label: "FE / 중급", desc: "보급형 플래그십·중급",
    models: { Samsung: ["Galaxy S26 FE"], Apple: ["iPhone 17e"],
      Google: ["Pixel 10a"], Motorola: ["Motorola moto g - 2026", "moto g - 2026"] } },
];

const CARRIERS = ["Verizon", "T-Mobile", "AT&T"];
const LINE_GROUPS = {
  NEW: ["NEW_PORT", "NEW_NON_PORT", "NEW", "PORT_IN"],
  AAL: ["AAL_PORT", "AAL_NON_PORT", "AAL"],
  UPG: ["UPG", "UPG_NON_HPU"],
};
const LINE_LABELS = {
  NEW_PORT: "NEW Port", NEW_NON_PORT: "NEW Non-Port", NEW: "NEW",
  AAL_PORT: "AAL Port", AAL_NON_PORT: "AAL Non-Port", AAL: "AAL",
  UPG: "UPG", UPG_NON_HPU: "UPG (Non-HPU)", PORT_IN: "Port-in",
};

function money(v, d = 0) {
  return v == null ? "미확인" : new Intl.NumberFormat("en-US",
    { style: "currency", currency: "USD", maximumFractionDigits: Math.min(d, 1), minimumFractionDigits: 0 }).format(v);
}
// Keep "+" significant so Galaxy S26 and S26+ never collapse.
export function normModel(s = "") {
  return s.toLowerCase().replace(/\+/g, "plus")
    .replace(/apple|samsung|google|motorola/g, "").replace(/[^a-z0-9]/g, "");
}

function variantFor(record, model) {
  return (record.legacy?.modelVariants || [])
    .find((v) => normModel(v.model) === normModel(model)) || null;
}

// Best comparable offer for one model under the selected conditions:
// lowest device monthly (=> lowest MRC on the same plan tier), then
// highest credit. Returns null when nothing comparable is collected;
// the UI shows that state instead of estimating.
export function pickOffer(records, model, { category, lineGroup, planTier, catalog, carrier }) {
  const cats = category === "BEST" ? ["T/I", "EIP"] : [category];
  const lines = lineGroup === "ALL" ? null : LINE_GROUPS[lineGroup];
  const candidates = [];
  for (const r of records || []) {
    if (!cats.includes(r.category)) continue;
    if (!(r.queryModels || []).some((q) => normModel(q) === normModel(model))) continue;
    if (lines && !(r.lineActions || []).some((a) => lines.includes(a))) continue;
    const tier = (r.planTiers || []).find((t) => t.label === planTier);
    if (!tier || (tier.credit == null && tier.monthly == null)) continue;
    const variant = variantFor(r, model);
    const retail = variant?.retail ?? r.retail ?? null;
    const term = r.termMonths || null;
    let device = tier.monthly;
    if (device == null && retail != null && tier.credit != null && term)
      device = Math.round(Math.max(retail - tier.credit, 0) / term * 100) / 100;
    if (device == null) continue;
    const plan = findPlan(catalog, carrier, (tier.planNames || [])[0]);
    const planMonthly = plan?.monthlyPrice ?? null;
    candidates.push({
      record: r, tier, retail, term, deviceMonthly: device,
      credit: tier.credit, planName: (tier.planNames || [])[0] || null,
      planMonthly,
      mrc: planMonthly != null ? Math.round((planMonthly + device) * 100) / 100 : null,
      actions: (r.lineActions || []).filter((a) => !lines || lines.includes(a)),
    });
  }
  candidates.sort((a, b) => a.deviceMonthly - b.deviceMonthly
    || (b.credit || 0) - (a.credit || 0));
  return candidates[0] || null;
}

function resolveModel(records, candidates) {
  for (const name of candidates || []) {
    const hit = (records || []).some((r) =>
      (r.queryModels || []).some((q) => normModel(q) === normModel(name)));
    if (hit) return name;
  }
  return (candidates || [])[0] || null;
}

export function compareTier(records, tierDef, opts) {
  const out = {};
  for (const brand of ["Samsung", "Apple", "Google", "Motorola"]) {
    const model = resolveModel(records, tierDef.models[brand]);
    out[brand] = model
      ? { brand, model, offer: pickOffer(records, model, opts) }
      : { brand, model: null, offer: null };
  }
  const s = out.Samsung.offer?.mrc, a = out.Apple.offer?.mrc;
  out.delta = s != null && a != null ? Math.round((s - a) * 100) / 100 : null;
  return out;
}

export function findForwardProgram(forward, carrier, brand) {
  const programs = forward?.carriers?.[carrier]?.programs || [];
  return programs.find((p) => (p.primaryFor || []).includes(brand))
    || programs.find((p) => (p.eligibleBrands || []).includes(brand)) || null;
}
function forwardNote(forward, carrier, brand) {
  const entry = forward?.carriers?.[carrier];
  const prog = findForwardProgram(forward, carrier, brand);
  if (!prog) return "Forward(조기 업그레이드): 미확인";
  const fee = prog.monthlyFee == null ? "수수료 미확인" : prog.monthlyFee === 0 ? "수수료 $0" : `수수료 $${prog.monthlyFee}/mo (MRC 별도)`;
  const paid = prog.paidPercent != null ? `${prog.paidPercent}% 납부` : prog.note;
  return `Forward: ${prog.name} · ${paid} · ${fee}${entry?.stale ? " · STALE 보존본" : ""}`;
}
function OfferCard({ entry, primary, planTier, forward, carrier }) {
  const { brand, model, offer } = entry;
  if (!model) return <article className={`mrc-card empty ${primary ? "primary" : ""}`}>
    <header><span>{vendorLabel(brand)}</span><strong>해당 모델 없음</strong></header>
    <p>이 티어에 {vendorLabel(brand)} 모델이 없습니다.</p></article>;
  if (!offer) return <article className={`mrc-card empty ${primary ? "primary" : ""}`}>
    <header><span>{vendorLabel(brand)}</span><strong>{model}</strong></header>
    <p className="mrc-none">비교 가능한 오퍼 미확인</p>
    <small>선택한 분류·라인액션·{planTier} 요금제 조건으로 수집된 금액이 없습니다.
      미적용이라는 뜻은 아닙니다. 조건을 바꿔보세요.</small></article>;
  const cell = tierCell(offer.record, offer.tier);
  return <article className={`mrc-card ${primary ? "primary" : ""} ${brand === "Samsung" ? "samsung" : ""}`}>
    <header><span>{vendorLabel(brand)}{brand === "Samsung" ? " · 당사" : ""}</span><strong>{model}</strong></header>
    <p className="mrc-headline">{offer.mrc != null
      ? <>MRC {money(offer.mrc, 2)}<small>/mo</small></> : "MRC 미확인"}</p>
    <p className="mrc-break">요금제 {offer.planMonthly != null ? money(offer.planMonthly) : "미확인"}
      {" + "}기기 {money(offer.deviceMonthly, 2)}</p>
    <dl>
      <div><dt>요금제</dt><dd>{planTier} · {shortPlanName(offer.planName || "")}
        {offer.planMonthly != null ? ` ${money(offer.planMonthly)}/mo` : ""}</dd></div>
      <div><dt>크레딧</dt><dd>{offer.credit != null ? money(offer.credit) : cell.text}
        {offer.term ? ` · ${offer.term}개월` : ""}</dd></div>
      <div><dt>RRP</dt><dd>{money(offer.retail, 2)}</dd></div>
      <div><dt>조건</dt><dd>{offer.record.category} · {offer.actions.map((a) => LINE_LABELS[a] || a).join("·")}</dd></div>
    </dl>
    <p className="forward-note">{forwardNote(forward, carrier, brand)}</p>
  </article>;
}

export function MrcCompareView({ deep, catalog, forward, carrier, onCarrierChange }) {
  const [tierId, setTierId] = useState("ultra");
  const [category, setCategory] = useState("BEST");
  const [lineGroup, setLineGroup] = useState("NEW");
  const [planTier, setPlanTier] = useState("High");

  const payload = deep?.[carrier];
  const records = payload?.promotions || [];
  const opts = { category, lineGroup, planTier, catalog, carrier };
  const tierDef = MODEL_TIERS.find((t) => t.id === tierId) || MODEL_TIERS[0];
  const result = useMemo(() => compareTier(records, tierDef, opts),
    [records, tierDef, category, lineGroup, planTier, catalog, carrier]);
  const allTiers = useMemo(() => MODEL_TIERS.map((t) => ({ def: t, res: compareTier(records, t, opts) })),
    [records, category, lineGroup, planTier, catalog, carrier]);

  if (!deep) return <div className="overview-loading">딥 데이터 로딩 중…</div>;
  if (!payload) return <div className="overview-loading">{carrier} 딥 데이터 파일이 아직 없습니다.</div>;

  const s = result.Samsung, a = result.Apple;
  const condMismatch = s.offer && a.offer && (s.offer.record.category !== a.offer.record.category
    || s.offer.actions.join() !== a.offer.actions.join());

  return <section className="mrc-compare">
    <div className="section-heading"><div>
      <p>{carrier.toUpperCase()} · SAMSUNG vs APPLE MRC</p>
      <h2>당사 vs 동급 경쟁 MRC 비교</h2></div>
      <span>{payload.meta?.snapshotDate || "미확인"} 수집{payload.meta?.stale ? " · STALE 보존본" : ""}
        {" "}· 1회선 AutoPay · 세금·수수료 제외</span></div>
    <p className="holistic-note">같은 티어 모델끼리 MRC(요금제+기기 월 청구액)를 바로 대조한다.
      크레딧이 커도 RRP·요금제가 다르면 MRC는 달라진다. 조건이 다르면 카드에 그대로 표시하고,
      비교 가능한 오퍼가 없으면 미확인으로 둔다.</p>

    <div className="mrc-controls">
      <div className="segmented">{CARRIERS.map((c) =>
        <button key={c} className={carrier === c ? "active" : ""}
          onClick={() => onCarrierChange(c)}>{c}</button>)}</div>
      <div className="segmented mrc-tiers">{MODEL_TIERS.map((t) =>
        <button key={t.id} className={tierId === t.id ? "active" : ""}
          onClick={() => setTierId(t.id)}>{t.label}</button>)}</div>
      <div className="segmented">
        {[["BEST", "T/I·EIP 최저 MRC"], ["T/I", "T/I만"], ["EIP", "EIP만"]].map(([v, l]) =>
          <button key={v} className={category === v ? "active" : ""}
            onClick={() => setCategory(v)}>{l}</button>)}
      </div>
      <div className="segmented">
        {[["NEW", "NEW"], ["AAL", "AAL"], ["UPG", "UPG"], ["ALL", "라인 전체"]].map(([v, l]) =>
          <button key={v} className={lineGroup === v ? "active" : ""}
            onClick={() => setLineGroup(v)}>{l}</button>)}
      </div>
      <div className="segmented">
        {["High", "Mid", "Low"].map((v) =>
          <button key={v} className={planTier === v ? "active" : ""}
            onClick={() => setPlanTier(v)}>{v[0]} 요금제</button>)}
      </div>
    </div>

    <p className="mrc-tier-desc"><b>{tierDef.label}</b> — {tierDef.desc}
      {" "}· {carrier} · {category === "BEST" ? "T/I·EIP 중 최저 MRC" : category}
      {" "}· {lineGroup === "ALL" ? "라인 전체" : lineGroup} · {planTier} 요금제</p>

    <div className="mrc-pair">
      <OfferCard entry={s} primary planTier={planTier} forward={forward} carrier={carrier} />
      <div className="mrc-delta">
        <span>삼성 − 애플 MRC</span>
        <strong>{result.delta != null
          ? `${result.delta > 0 ? "+" : result.delta < 0 ? "−" : ""}${money(Math.abs(result.delta), 2)}/mo`
          : "비교 불가"}</strong>
        <small>{result.delta != null
          ? result.delta < 0 ? "삼성이 더 쌈" : result.delta > 0 ? "애플이 더 쌈" : "동일"
          : "한쪽 오퍼 미확인"}</small>
        {result.delta != null && s.offer?.term && a.offer?.term && s.offer.term === a.offer.term &&
          <small>기간 {s.offer.term}개월 총 {money(Math.abs(result.delta) * s.offer.term, 2)} 차이</small>}
        {condMismatch && <small className="mrc-warn">조건 상이: 삼성 {s.offer.record.category}·
          {s.offer.actions.map((x) => LINE_LABELS[x] || x).join("·")} vs 애플 {a.offer.record.category}·
          {a.offer.actions.map((x) => LINE_LABELS[x] || x).join("·")}</small>}
      </div>
      <OfferCard entry={a} primary planTier={planTier} forward={forward} carrier={carrier} />
    </div>

    <div className="mrc-others">
      <OfferCard entry={result.Google} planTier={planTier} forward={forward} carrier={carrier} />
      <OfferCard entry={result.Motorola} planTier={planTier} forward={forward} carrier={carrier} />
    </div>

    <section className="mrc-alltiers">
      <h3>전 티어 삼성 vs 애플 (같은 조건)</h3>
      <div className="mrc-table">
        <div className="mrc-table-head"><span>티어</span><span>삼성 MRC</span><span>애플 MRC</span><span>차이 (삼성−애플)</span></div>
        {allTiers.map(({ def, res }) => <button key={def.id}
          className={`mrc-table-row ${def.id === tierId ? "active" : ""}`}
          onClick={() => setTierId(def.id)}>
          <span><b>{def.label}</b><small>{res.Samsung.model || "—"} vs {res.Apple.model || "—"}</small></span>
          <span>{res.Samsung.offer?.mrc != null ? money(res.Samsung.offer.mrc, 2) : "미확인"}</span>
          <span>{res.Apple.offer?.mrc != null ? money(res.Apple.offer.mrc, 2) : "미확인"}</span>
          <b className={res.delta == null ? "" : res.delta < 0 ? "win" : res.delta > 0 ? "lose" : ""}>
            {res.delta != null ? `${res.delta > 0 ? "+" : res.delta < 0 ? "−" : ""}${money(Math.abs(res.delta), 2)}` : "—"}</b>
        </button>)}
      </div>
    </section>
    <p className="holistic-note"><ShieldCheck size={13} /> 모델 티어는 현행 라인업 역할 기준
      (Ultra/Pro Max · Pro/Plus · 기본형 · 폴더블 · 플립 · FE/중급). 세대·RRP가 다른 모델은
      RRP를 함께 표시한다. 미확인은 추정하지 않음.</p>
  </section>;
}
