import React, { useEffect, useMemo, useState } from "react";
import { AlertTriangle, Check, Clock3, Database, ExternalLink, Search, ShieldCheck } from "lucide-react";
import { findPlan, tierEconomics } from "./plans.jsx";

// Deep-data dashboard: renders schema-conforming deep promotion records
// (public/data/*-deep-promotions*.json, mirrored under
// public/downloads/deep-promotions/). Unknown values stay 미확인;
// ineligible / not-applicable tier states are distinguished, never estimated.

const CATEGORIES = ["T/I", "EIP", "CRM", "ETC"];
const CARRIERS = ["Verizon", "T-Mobile", "AT&T"];
const LINE_LABELS = {
  NEW_PORT: "NEW Port", NEW_NON_PORT: "NEW Non-Port", NEW: "NEW",
  AAL_PORT: "AAL Port", AAL_NON_PORT: "AAL Non-Port", AAL: "AAL",
  UPG: "UPG", UPG_NON_HPU: "UPG (Non-HPU)", BYOD_PLUS: "BYOD+",
  PORT_IN: "Port-in", UNKNOWN: "미확인",
};

function money(v, digits = 0) {
  if (v === null || v === undefined) return "미확인";
  return new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: Math.min(digits, 1), minimumFractionDigits: 0 }).format(v);
}
function norm(s = "") { return s.toLowerCase().replace(/apple|samsung|google|motorola/g, "").replace(/[^a-z0-9]/g, ""); }

// Plan-tier absence taxonomy (from unknownFields reason suffixes):
// - ineligible-below-threshold (T-Mobile): terms require a $X+/mo plan;
//   this tier is below the threshold and no reduced amount is published.
// - entity-ineligible-sibling-unknown (Verizon UPG): this offer entity
//   does not apply at this tier; a sibling offer may exist, amount unknown.
// - not_applicable: ETC / wearable-accessory / Simplicity — outside or
//   unrelated to the High/Mid/Low voice-plan ladder.
// - unknown: amount not confirmed in public sources; NOT proof of
//   non-applicability. Reasons are shown only where the record supports them.
function tierReasonCode(record, label) {
  const key = `planTiers.${(label || "").toLowerCase()}`;
  const hit = (record.unknownFields || []).find((u) => u.startsWith(key));
  if (hit) {
    const m = hit.match(/\(([^)]+)\)/);
    if (m) return m[1];
    return "unknown";
  }
  const global = (record.unknownFields || []).find((u) => u.startsWith("planTiers("));
  if (global) return global.match(/\(([^)]+)\)/)?.[1] || "not_applicable";
  return null;
}
// Picks a T-Mix plan gives on one line (plan catalog). An offer needing more
// than the plan has is not available there, whatever its price threshold says.
export const T_MIX_PICKS = { High: 3, Mid: 2, Low: 1 };
export function applyPicks(data) {
  return data && { ...data, promotions: (data.promotions || []).map((r) => {
    const need = r.legacy?.picksRequired;
    const short = (t) => !t.picks && need > T_MIX_PICKS[t.label]; // t.picks: that plan's own amount is known
    if (!need || !(r.planTiers || []).some(short)) return r;
    const tierStatus = { ...r.legacy.tierStatus };
    const planTiers = r.planTiers.map((t) => {
      if (!short(t)) return t;
      tierStatus[t.label.toLowerCase()] = "ineligible";
      return { ...t, credit: null, monthly: null, picksShort: need };
    });
    return { ...r, planTiers, legacy: { ...r.legacy, tierStatus } };
  }) };
}
export function tierCell(record, tier) {
  const plans = (tier?.planNames || []).join(", ");
  // T-Mobile's card states one amount for one Pick count / plan price. Lower
  // plans can get a smaller credit it does not list, so this is unknown, not none.
  if (tier?.picksShort) return { text: "미확인", cls: "unknown",
    reason: `공개 금액은 Pick ${tier.picksShort}개 기준 · ${plans}(1회선 ${T_MIX_PICKS[tier.label]}개) 금액은 티모바일 기기 페이지에만 있어 자동 수집이 안 됨` };
  if (tier && tier.monthly === 0) return { text: "ON US", cls: "free", reason: `${plans} 적용 시 월 기기값 $0 (bill credits 후)` };
  if (tier && tier.credit !== null && tier.credit !== undefined) {
    return { text: money(tier.credit), cls: "paid", reason: `${plans} 적용 지원금 ${money(tier.credit)}${tier.monthly != null ? ` · ${money(tier.monthly, 2)}/mo` : ""}` };
  }
  const code = tierReasonCode(record, tier?.label);
  const notes = (record.eligibilityNotes || []).join(" ");
  if (code === "ineligible-below-threshold") {
    const th = notes.match(/\$(\d+)\+\/mo/)?.[1];
    return { text: "미확인", cls: "unknown",
      reason: `공개 금액은 ${th ? `$${th}+/mo` : "상위"} 요금제 기준 · ${plans} 금액은 티모바일 기기 페이지에만 있어 자동 수집이 안 됨` };
  }
  if (code === "entity-ineligible-sibling-unknown") {
    const req = (record.eligibilityNotes || []).find((n) => /plan required/i.test(n));
    return { text: "비공개", cls: "unknown",
      reason: `공개된 이 오퍼는 ${plans} 대상이 아님${req ? ` (${req.replace(/\.$/, "")})` : ""}. 버라이즌은 요금제별로 오퍼를 나눠 두며, 이 요금제의 금액은 공개되지 않음` };
  }
  if (code && code.includes("ineligible")) {
    return { text: "미적용", cls: "ineligible", reason: `해당 요금제(${plans})에는 이 오퍼가 적용되지 않음` };
  }
  if (code === "simplicity-outside-high-mid-low") {
    return { text: "Simplicity 전용", cls: "na", reason: "Simplicity Plan 전용 오퍼로 High/Mid/Low 티어 외" };
  }
  if (code === "not_applicable-wearable-accessory") {
    return { text: "해당 없음", cls: "na", reason: "웨어러블/액세서리 오퍼로 음성 요금제 티어(High/Mid/Low) 해당 없음" };
  }
  if (code && code.includes("not_applicable")) {
    return { text: "해당 없음", cls: "na", reason: "요금제 티어와 무관한 혜택으로 High/Mid/Low 해당 없음" };
  }
  return { text: "미확인", cls: "unknown",
    reason: `금액 미확인: ${plans || "해당 요금제"} 적용 금액이 공개 소스에서 확인되지 않음 (미적용이라는 뜻은 아님)` };
}
// Records with no planTiers at all (ETC, Simplicity): one explanatory chip
// instead of an empty ladder.
export function noTierCell(record) {
  const code = tierReasonCode(record, "");
  if (code === "simplicity-outside-high-mid-low") return { text: "Simplicity 전용", cls: "na", reason: "Simplicity Plan 전용 오퍼로 High/Mid/Low 티어 외" };
  return { text: "티어 해당 없음", cls: "na", reason: "요금제 티어와 무관한 혜택으로 High/Mid/Low 해당 없음" };
}

// Expand entity records to per-model rows (by-model view) using queryModels;
// per-model amounts come from legacy.modelVariants when present.
function expand(records) {
  const rows = [];
  for (const r of records || []) {
    const models = r.queryModels?.length ? r.queryModels : [r.headlineModel || r.benefitModel || "미확인"];
    for (const model of models) {
      const variant = (r.legacy?.modelVariants || []).find((v) => norm(v.model) === norm(model) || norm(v.model).endsWith(norm(model)));
      rows.push({
        ...r,
        _model: model,
        _credit: variant?.credit ?? r.headlineCredit,
        _monthly: variant?.monthly ?? r.headlineMonthly,
        _retail: variant?.retail ?? r.retail,
        _rowId: `${r.id}::${model}`,
      });
    }
  }
  return rows;
}

// Compact plan name for tier chips: "AT&T Premium 2.0" -> "Premium 2.0",
// "Unlimited Ultimate" -> "Ultimate"; T-Mix names stay as-is.
export function shortPlanName(name = "") {
  return name.replace(/^AT&T\s+/, "").replace(/^Unlimited\s+/, "").trim() || "요금제명 미확인";
}

// One-line briefing for a tier: plan price, core support, difference vs
// adjacent tier, credit structure and net economics vs Low. Only fields
// present in catalog/record are shown; unknowns stay 미확인.
export function tierBriefing(record, tier, econ) {
  const cell = tierCell(record, tier);
  const plan = econ?.plan;
  const lines = [];
  const head = [`${(tier.planNames || []).join(", ") || "요금제명 미확인"}${econ?.planMonthly != null ? ` ${money(econ.planMonthly)}/mo (1회선 AutoPay)` : " 요금제 가격 미확인"}`];
  if (tier.credit != null) head.push(`크레딧 ${money(tier.credit)}${econ?.monthlyCredit != null ? ` (${money(econ.monthlyCredit, 2)}/mo × ${econ.termMonths}개월)` : ""}`);
  else head.push(cell.text);
  if (econ?.deviceMonthly != null) head.push(`기기 ${money(econ.deviceMonthly, 2)}/mo`);
  if (econ?.totalMonthly != null) head.push(`MRC ${money(econ.totalMonthly, 2)}/mo (세금·수수료 제외)`);
  lines.push(head.join(" · "));
  if (tier.credit == null && tier.monthly !== 0) lines.push(cell.reason);
  const core = [plan?.premiumData, plan?.hotspot && `핫스팟 ${plan.hotspot}`,
    plan?.streaming, plan?.perks].filter(Boolean);
  if (core.length) lines.push(`핵심: ${core.join(" · ")}`);
  if (plan?.differentiator) lines.push(`차이: ${plan.differentiator}`);
  if (econ?.vsLow) lines.push(`Low 대비 요금제 +${money(econ.vsLow.planDeltaMonthly)}/mo (기간 +${money(econ.vsLow.planDeltaTerm)}), 크레딧 이득 +${money(econ.vsLow.creditGain)}, 순차이 ${econ.vsLow.netDeltaTerm >= 0 ? "+" : ""}${money(econ.vsLow.netDeltaTerm)}`);
  return lines;
}

function periodText(r) {
  const p = r.observedPeriod;
  if (!p) return "미확인";
  const end = p.status === "ongoing" ? "진행중" : p.status === "stale_source" ? "보존본" : `종료 ${p.lastSeenDate}`;
  return `${p.firstSeenDate} ~ ${end}`;
}

// Carrier selection is owned by App (header switch + snapshot views share
// it); DeepView is controlled so header/body/cards/coverage/model groups
// always show the same carrier.
export function DeepView({ deep, status, catalog, lang, carrier, onCarrierChange }) {
  const [category, setCategory] = useState("All");
  const [brand, setBrand] = useState("All");
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState(null);
  const [expandedTier, setExpandedTier] = useState(null); // `${rowId}|${label}`

  useEffect(() => {
    setSelected(null); setExpandedTier(null); setCategory("All"); setBrand("All"); setQuery("");
  }, [carrier]);

  const payload = deep?.[carrier];
  const records = payload?.promotions || [];
  const rows = useMemo(() => expand(records), [records]);
  const brands = useMemo(() => ["All", ...new Set(rows.map((r) => r.brand).filter(Boolean))], [rows]);

  const filtered = rows.filter((r) => {
    const q = query.trim().toLowerCase();
    return (category === "All" || r.category === category)
      && (brand === "All" || r.brand === brand)
      && (!q || `${r._model} ${r.benefitModel || ""} ${r.title || ""} ${r.brand}`.toLowerCase().includes(q));
  });

  const byModel = useMemo(() => {
    const map = new Map();
    for (const r of filtered) {
      if (!map.has(r._model)) map.set(r._model, []);
      map.get(r._model).push(r);
    }
    const catRank = { "T/I": 0, EIP: 1, CRM: 2, ETC: 3 };
    for (const list of map.values()) list.sort((a, b) => (catRank[a.category] ?? 9) - (catRank[b.category] ?? 9) || (b._credit || 0) - (a._credit || 0));
    return [...map.entries()].sort((a, b) => b[1].length - a[1].length || a[0].localeCompare(b[0]));
  }, [filtered]);

  const catCounts = Object.fromEntries(CATEGORIES.map((c) => [c, records.filter((r) => r.category === c).length]));
  const stale = payload?.meta?.stale;
  const statusKey = { Verizon: "verizon", "T-Mobile": "tmobile", "AT&T": "at&t" }[carrier];
  // Fall back to coverage computed from the records themselves when the
  // status file is stale/missing a carrier, instead of showing 미확인.
  const cov = status?.[statusKey]?.coverage || status?.[statusKey]?.coverageEntities || (records.length ? {
    records: records.length,
    planTierCreditFilled: Object.fromEntries(["high", "mid", "low"].map((k) => [k,
      records.filter((r) => (r.planTiers || []).some((t) => t.label?.toLowerCase() === k && t.credit != null)).length])),
    generationTiersFilled: records.filter((r) => r.tradeIn?.generationTiers?.length).length,
    lineActionKnown: records.filter((r) => (r.lineActions || []).some((a) => a !== "UNKNOWN")).length,
    portSplitKnown: records.filter((r) => (r.lineActions || []).some((a) => /PORT/.test(a))).length,
    crmFilled: records.filter((r) => r.crm).length,
    followUpFilled: records.filter((r) => r.followUp).length,
    lineChargeFilled: records.filter((r) => r.lineCharge != null).length,
  } : null);

  if (!deep) return <div className="overview-loading">딥 데이터 로딩 중…</div>;
  if (!payload) return <div className="overview-loading">{carrier} 딥 데이터 파일이 아직 없습니다 (다음 수집 후 표시).</div>;

  return <>
    <section className="deep-carrier-strip">
      {CARRIERS.map((c) => {
        const p = deep[c];
        const recs = p?.promotions || [];
        return <button key={c} className={`deep-carrier-card ${carrier === c ? "active" : ""}`} onClick={() => onCarrierChange(c)}>
          <strong>{c}</strong>
          <span>{p ? `${p.meta?.snapshotDate || "미확인"} 수집` : "데이터 없음"}{p?.meta?.stale && <em className="stale-badge">STALE 보존본</em>}</span>
          <small>{CATEGORIES.map((cat) => `${cat} ${recs.filter((r) => r.category === cat).length}`).join(" · ")}</small>
          <small>실체 {recs.length}건{p?.meta?.byModelRecords ? ` · 모델별 ${p.meta.byModelRecords}건` : ""}</small>
        </button>;
      })}
      <div className="deep-coverage">
        <p>COVERAGE {status?.generatedDate ? `· ${status.generatedDate}` : ""}</p>
        {cov ? <ul>
          <li>티어 금액 H/M/L: {cov.planTierCreditFilled?.high}/{cov.planTierCreditFilled?.mid}/{cov.planTierCreditFilled?.low} of {cov.records}</li>
          <li>세대 티어 {cov.generationTiersFilled} · 라인액션 {cov.lineActionKnown} · Port 분리 {cov.portSplitKnown}</li>
          <li>CRM {cov.crmFilled} · 후속 {cov.followUpFilled} · Line Charge {cov.lineChargeFilled}</li>
        </ul> : <p>미확인</p>}
      </div>
    </section>

    {stale && <div className="deep-stale-banner"><AlertTriangle size={15} /> {carrier}는 {payload.meta.snapshotDate} 보존본입니다. 현재 데이터가 아닙니다{payload.meta.disclaimer ? ` — ${payload.meta.disclaimer}` : ""}</div>}

    <section className="deep-workspace">
      <div className="deep-list-pane">
        <div className="filters deep-filters">
          <div className="segmented">{["All", ...CATEGORIES].map((c) => <button key={c} className={category === c ? "active" : ""} onClick={() => setCategory(c)}>{c}{c !== "All" ? ` ${catCounts[c]}` : ""}</button>)}</div>
          <div className="segmented">{brands.map((b) => <button key={b} className={brand === b ? "active" : ""} onClick={() => setBrand(b)}>{b}</button>)}</div>
          <label className="global-search deep-search"><Search size={15} /><input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="모델 검색 (예: S26 Ultra)" /></label>
          <span className="deep-count">{filtered.length}건 · {byModel.length}개 모델</span>
          <span className="deep-legend">H/M/L 표기: <b className="ineligible">미적용</b> 해당 요금제에서 이 오퍼 적용 안 됨 · <b className="na">해당 없음</b> 티어 무관/티어 외 · <b className="unknown">비공개</b> 통신사가 이 요금제 금액을 공개하지 않음 (할인 없음이 아님) · <b className="unknown">미확인</b> 금액이 공개 소스에서 확인 안 됨 티어 칩을 누르면 요금제 가격·핵심 혜택·차이·순경제성 브리핑이 펼쳐짐 (MRC = 요금제+기기 월 청구액, Monthly Recurring Charge · 1회선 AutoPay · 세금·수수료 제외)</span>
        </div>
        <div className="deep-model-scroll">
          {byModel.slice(0, 80).map(([model, list]) => <section key={model} className="deep-model-group">
            <header>
              <strong>{model}</strong>
              <span>{list.length}건 · {CATEGORIES.map((c) => `${c} ${list.filter((r) => r.category === c).length}`).join(" · ")}</span>
              <small>출고가 {money(list.find((r) => r._retail != null)?._retail, 2)}</small>
            </header>
            {CATEGORIES.filter((c) => list.some((r) => r.category === c)).map((c) => <div key={c} className="deep-cat-block">
              <h4>□ {c}{c === "T/I" ? " (Trade-in)" : c === "EIP" ? " (월 할부)" : ""}</h4>
              {list.filter((r) => r.category === c).map((r) => {
                const econ = tierEconomics({ ...r, retail: r._retail ?? r.retail }, catalog, carrier);
                const openTier = (r.planTiers || []).find((t) => expandedTier === `${r._rowId}|${t.label}`);
                return <div key={r._rowId} className={`deep-offer ${selected?._rowId === r._rowId ? "selected" : ""}`}>
                  <button className="deep-offer-head" onClick={() => setSelected(r)}>
                    <span className="deep-line">{r.lineActions.map((a) => LINE_LABELS[a] || a).join("·")}</span>
                    <span className="deep-monthly">{r._monthly === 0 ? "$0/mo" : r._monthly != null ? `${money(r._monthly, 2)}/mo` : "미확인"}</span>
                    <span className="deep-benefit">{r.benefitModel && norm(r.benefitModel) !== norm(model) ? `→ ${r.benefitModel}` : r.title || ""}</span>
                    <span className="deep-period">{periodText(r)}</span>
                  </button>
                  {(r.planTiers || []).length ? <div className="deep-tier-chips">
                    {(r.planTiers || []).map((t, i) => { const cell = tierCell(r, t); const e = econ[i];
                      const key = `${r._rowId}|${t.label}`;
                      return <button key={t.label} className={`deep-tier-chip ${cell.cls} ${expandedTier === key ? "open" : ""}`}
                        aria-expanded={expandedTier === key}
                        title={`${t.label} (${(t.planNames || []).join(", ") || "요금제명 미확인"}): ${cell.reason}`}
                        onClick={() => { setSelected(r); setExpandedTier(expandedTier === key ? null : key); }}>
                        <b>{t.label[0]} · {shortPlanName((t.planNames || [])[0])}</b>
                        {e?.totalMonthly != null ? <>
                          <strong className="chip-total">MRC {money(e.totalMonthly, 2)}/mo</strong>
                          <small>요금제 {money(e.planMonthly)} + 기기 {money(e.deviceMonthly, 2)}</small>
                          <small>{cell.text === "ON US" ? "기기 ON US" : `크레딧 ${cell.text}`}</small>
                        </> : <>
                          <strong>{cell.text}</strong>
                          <small>{e?.planMonthly != null ? `요금제 ${money(e.planMonthly)}/mo` : "요금제 미확인"}</small>
                          <small>{e?.deviceMonthly != null ? `기기 ${money(e.deviceMonthly, 2)}/mo · MRC 미확인` : "MRC 미확인"}</small>
                        </>}
                      </button>; })}
                  </div> : (() => { const cell = noTierCell(r); return <div className="deep-tier-chips"><span className={`deep-tier-chip ${cell.cls} deep-no-tier`} title={cell.reason}><strong>{cell.text}</strong><small>{cell.reason}</small></span></div>; })()}
                  {openTier && <div className="deep-tier-briefing">
                    {tierBriefing(r, openTier, econ[(r.planTiers || []).indexOf(openTier)]).map((line, i) =>
                      <p key={i} className={i === 0 ? "brief-head" : ""}>{line}</p>)}
                  </div>}
                </div>;
              })}
            </div>)}
          </section>)}
          {byModel.length > 80 && <p className="empty">상위 80개 모델만 표시 중 — 검색으로 좁혀보세요. (전체 {byModel.length}개 모델)</p>}
          {!byModel.length && <p className="empty">조건에 맞는 프로모션이 없습니다.</p>}
        </div>
      </div>
      <DeepDetail record={selected} carrier={carrier} catalog={catalog} />
    </section>
  </>;
}

function DeepDetail({ record: r, carrier, catalog }) {
  if (!r) return <aside className="evidence-pane empty-evidence">프로모션을 선택하면 딥 상세가 표시됩니다.</aside>;
  const legacy = r.legacy || {};
  const feeEntries = Object.entries(legacy).filter(([k, v]) => /fee|charge/i.test(k) && v !== null && typeof v !== "object");
  return <aside className="evidence-pane deep-detail">
    <div className="evidence-header"><div><p>{carrier.toUpperCase()} · {r.category} · DEEP RECORD</p><h2>{r._model}</h2></div>
      {r.source?.url && <a href={r.source.url} target="_blank" rel="noreferrer" aria-label="Open source"><ExternalLink size={17} /></a>}</div>
    <div className="headline-block">
      <div className="headline-labels"><span className="brand-tag">{r.brand}</span>{r._monthly === 0 && <span className="on-us-badge">ON US</span>}</div>
      <strong>{r.title || `${money(r._credit)} off`}</strong>
      <p>{r.benefitModel && norm(r.benefitModel) !== norm(r._model) ? `혜택 모델: ${r.benefitModel}` : ""} {r.benefitType ? `· ${r.benefitType}` : ""}</p>
    </div>

    <section className="deep-section"><h3>매칭 요금제</h3>
      {(() => { const matched = (r.matchedPlans || []).length ? r.matchedPlans
        : (r.planTiers || []).filter((t) => t.credit != null || t.monthly != null)
            .map((t) => ({ name: (t.planNames || []).join(", "), tier: t.label }));
        return matched.length ? <ul className="deep-notes">{matched.map((m, i) => { const plan = findPlan(catalog, carrier, m.name); return <li key={i}><b>{m.name}</b>{m.tier ? ` (${m.tier})` : ""}{m.status && m.status !== "current" ? ` [${m.status}]` : ""}{plan?.monthlyPrice != null ? ` · ${money(plan.monthlyPrice)}/mo (1회선 AutoPay)` : ""}{plan?.differentiator ? <><br /><small>{plan.differentiator}</small></> : ""}{m.requirement && m.requirement !== m.name ? ` — ${m.requirement}` : ""}{m.planIds?.length ? ` · planId ${m.planIds.join(", ")}` : ""}</li>; })}</ul>
          : <p className="deep-note">요금제 조건 없는 혜택 (요금제 무관)</p>; })()}
    </section>

    <section className="deep-section"><h3>요금제 티어 (High/Mid/Low)</h3>
      {(r.planTiers || []).length ? <>
      <div className="deep-tier-table">
        {(r.planTiers || []).map((t) => { const cell = tierCell(r, t); return <article key={t.label} className={cell.cls} title={cell.reason}>
          <span>{t.label}</span><strong>{cell.text === "ON US" ? "$0/mo" : t.credit != null ? money(t.credit) : cell.text}</strong>
          <small>{(t.planNames || []).join(", ") || "요금제명 미확인"}{t.monthly != null ? ` · ${money(t.monthly, 2)}/mo` : ""}</small>
        </article>; })}
      </div>
      {(r.planTiers || []).filter((t) => t.credit == null && t.monthly !== 0).map((t) => <p key={t.label} className="deep-note deep-tier-reason"><b>{t.label} {tierCell(r, t).text}</b> — {tierCell(r, t).reason}</p>)}
      </> : <p className="deep-note"><b>{noTierCell(r).text}</b> — {noTierCell(r).reason}</p>}
    </section>

    {(r.planTiers || []).length > 0 && <section className="deep-section"><h3>순경제성 (요금제+기기, 1회선 AutoPay)</h3>
      <div className="deep-econ-table">
        {tierEconomics(r, catalog, carrier).map((e) => <article key={e.label}>
          <span>{e.label} · {e.planName || "미확인"}</span>
          <strong>{e.totalMonthly != null ? `MRC ${money(e.totalMonthly, 2)}/mo (세금·수수료 제외)` : "MRC 미확인"}</strong>
          <small>요금제 {e.planMonthly != null ? `${money(e.planMonthly)}/mo` : "미확인"} + 기기 {e.deviceMonthly != null ? `${money(e.deviceMonthly, 2)}/mo` : "미확인"}
            {e.creditTotal != null ? ` · 크레딧 ${money(e.creditTotal)}${e.monthlyCredit != null ? ` (${money(e.monthlyCredit, 2)}/mo × ${e.termMonths}개월)` : ""}` : ""}
            {e.totalCostTerm != null ? ` · 기간 총비용 ${money(e.totalCostTerm, 2)}` : ""}
            {e.vsLow ? ` · Low 대비 요금제 +${money(e.vsLow.planDeltaMonthly)}/mo (기간 +${money(e.vsLow.planDeltaTerm)}), 크레딧 이득 +${money(e.vsLow.creditGain)}, 순차이 ${e.vsLow.netDeltaTerm >= 0 ? "+" : ""}${money(e.vsLow.netDeltaTerm)}` : ""}</small>
        </article>)}
      </div>
      <p className="deep-note">순차이 양수 = Low 대비 기간 동안 더 내는 요금제가 추가 크레딧보다 큼. 세금·수수료 별도.</p>
    </section>}

    <dl className="evidence-facts">
      <div><dt>라인액션</dt><dd>{r.lineActions.map((a) => LINE_LABELS[a] || a).join(" · ")}{r.lineActionRaw ? ` (${r.lineActionRaw})` : ""}</dd></div>
      <div><dt>출고가 / 월액</dt><dd>{money(r._retail, 2)} / {r._monthly != null ? `${money(r._monthly, 2)}/mo` : "미확인"}</dd></div>
      <div><dt>지원금</dt><dd className="red">{money(r._credit, 2)}</dd></div>
      <div><dt>기간 (term)</dt><dd>{r.termMonths ? `${r.termMonths}개월` : "미확인"}</dd></div>
      <div><dt>기간</dt><dd>{periodText(r)}</dd></div>
      <div><dt>사이트 표기 기간</dt><dd>{r.startDate || r.endDate ? `${r.startDate || "?"} ~ ${r.endDate || (r.endDateUndetermined ? "미정" : "?")}` : "미확인 (사이트 미표기)"}</dd></div>
      <div><dt>Line Charge</dt><dd>{r.lineCharge != null ? `${money(r.lineCharge, 2)}/mo` : "미확인"}</dd></div>
      {feeEntries.map(([k, v]) => <div key={k}><dt>{k}</dt><dd>{String(v)}</dd></div>)}
      <div><dt>CRM</dt><dd>{r.crm ? JSON.stringify(r.crm) : "미확인 (비공개 · 내부 캘린더 import 대기)"}</dd></div>
      <div><dt>후속 계획</dt><dd>{r.followUp ? JSON.stringify(r.followUp) : "미확인 (비공개)"}</dd></div>
      <div><dt>수집일</dt><dd>{r.observedDate || "미확인"}</dd></div>
      <div><dt>출처</dt><dd>{r.source?.type || "미확인"}{r.source?.label ? ` · ${r.source.label}` : ""}</dd></div>
    </dl>

    {r.tradeIn?.required !== undefined && <section className="deep-section"><h3>Trade-in</h3>
      <p className="deep-note">필수 여부: {r.tradeIn.required ? "필수" : "불필요"} · Any Condition: {r.tradeIn.anyCondition === null || r.tradeIn.anyCondition === undefined ? "미확인" : r.tradeIn.anyCondition ? "예 (AC)" : r.tradeIn.required ? "약관 문구 없음" : "해당 없음"}</p>
      {(r.tradeIn.generationTiers || []).length ? <div className="deep-gen-table">
        {r.tradeIn.generationTiers.map((g, i) => <article key={i}>
          <strong>{g.label} <small>{g.generationRule || ""}</small></strong>
          <span>{(g.amountsByPlanTier || []).map((a, i) => a === null || a === undefined ? tierCell(r, (r.planTiers || [])[i] || { label: ["High", "Mid", "Low"][i] }).text : money(a)).join(" / ")} <small>(H/M/L)</small></span>
          <small>{(g.eligibleDevices || []).length}종: {(g.eligibleDevices || []).slice(0, 12).join(", ")}{(g.eligibleDevices || []).length > 12 ? ` 외 ${g.eligibleDevices.length - 12}종` : ""}</small>
        </article>)}
      </div> : <p className="deep-note">세대 티어: 미확인</p>}
    </section>}

    {(r.eligibilityNotes || []).length > 0 && <section className="deep-section"><h3>자격 조건</h3>
      <ul className="deep-notes">{r.eligibilityNotes.map((n, i) => <li key={i}>{n}</li>)}</ul></section>}

    {(r.queryModels || []).length > 1 && <section className="deep-section"><h3>적용 모델 ({r.queryModels.length}개)</h3>
      <p className="deep-note">{r.queryModels.slice(0, 30).join(", ")}{r.queryModels.length > 30 ? ` 외 ${r.queryModels.length - 30}개` : ""}</p></section>}

    {(r.unknownFields || []).length > 0 && <section className="deep-section"><h3>미확인 필드</h3>
      <div className="deep-unknown-chips">{r.unknownFields.map((u) => <span key={u}>{u}</span>)}</div></section>}

    {r.rawText && <section className="raw-evidence"><div><Database size={15} /><strong>수집 원문</strong></div><blockquote>{r.rawText}</blockquote></section>}
    <p className="deep-note"><ShieldCheck size={12} /> 공개 소스만 수집 · 미확인은 추정하지 않음 · <Clock3 size={12} /> 매일 1회 수집</p>
  </aside>;
}
