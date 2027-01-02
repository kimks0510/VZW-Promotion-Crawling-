import React from "react";
import { ExternalLink, ShieldCheck } from "lucide-react";

// Holistic plan view: credit structure starts from the plan. Per plan:
// monthly price (1-line AutoPay), core support, differentiator vs the
// adjacent tier, and the promotion credit range actually observed on
// that tier in deep data + total monthly burden range. Catalog is a
// crawled dataset (plan-catalog.json, daily price check + changes).

export function catalogPlans(catalog, carrier) {
  return catalog?.carriers?.[carrier]?.plans || [];
}
export function findPlan(catalog, carrier, name) {
  const target = (name || "").toLowerCase().replace("at&t ", "").trim();
  return catalogPlans(catalog, carrier).find((p) => {
    const pname = p.name.toLowerCase().replace("at&t ", "");
    return target && (target === pname || target.includes(pname) || pname.includes(target));
  }) || null;
}
// Economics for one tier row; mirrors plan_economics.py. Unknown stays null.
// Bundle entities carry retail/credit per model in legacy.modelVariants
// (record.retail is null); pass the selected model's variant (or
// record._retail/_credit) so MRC computes instead of showing 미확인
// when every input is in fact collected.
export function tierEconomics(record, catalog, carrier, variant = null) {
  const term = record.termMonths;
  const retail = variant?.retail ?? record._retail ?? record.retail;
  const rows = (record.planTiers || []).map((tier) => {
    const plan = findPlan(catalog, carrier, (tier.planNames || [])[0]);
    const planMonthly = plan?.monthlyPrice ?? null;
    const tierState = record.legacy?.tierStatus?.[tier.label?.toLowerCase()];
    const credit = tier.credit
      ?? (tierState === "ineligible" || tierState === "not_applicable"
        ? null : variant?.credit ?? record._credit ?? null);
    let device = tier.monthly;
    if (device == null && credit != null && term && retail != null)
      device = Math.round(Math.max(retail - credit, 0) / term * 100) / 100;
    const totalMonthly = planMonthly != null && device != null
      ? Math.round((planMonthly + device) * 100) / 100 : null;
    return { label: tier.label, plan, planMonthly, deviceMonthly: device, tierState,
      creditTotal: credit,
      monthlyCredit: credit != null && term ? Math.round(credit / term * 100) / 100 : null,
      termMonths: term, totalMonthly,
      totalCostTerm: totalMonthly != null && term ? Math.round(totalMonthly * term * 100) / 100 : null };
  });
  const low = rows.find((r) => r.label === "Low");
  for (const row of rows) {
    row.vsLow = low && row !== low && row.planMonthly != null && low.planMonthly != null
      && row.creditTotal != null && low.creditTotal != null && term ? {
        planDeltaMonthly: row.planMonthly - low.planMonthly,
        planDeltaTerm: (row.planMonthly - low.planMonthly) * term,
        creditGain: row.creditTotal - low.creditTotal,
        netDeltaTerm: (row.planMonthly - low.planMonthly) * term - (row.creditTotal - low.creditTotal),
      } : null;
  }
  return rows;
}

function money(v, d = 0) {
  return v == null ? "미확인" : new Intl.NumberFormat("en-US",
    { style: "currency", currency: "USD", maximumFractionDigits: Math.min(d, 1), minimumFractionDigits: 0 }).format(v);
}

export function HolisticPlansView({ catalog, deep, carrier, lang }) {
  const plans = catalogPlans(catalog, carrier);
  const entry = catalog?.carriers?.[carrier];
  const records = deep?.[carrier]?.promotions || [];
  // Observed credit range per tier label from real deep data.
  const tierStats = {};
  for (const r of records) for (const t of r.planTiers || []) {
    if (t.credit == null) continue;
    const s = tierStats[t.label] ||= { n: 0, max: 0, onUs: 0 };
    s.n += 1; s.max = Math.max(s.max, t.credit); if (t.monthly === 0) s.onUs += 1;
  }
  if (!catalog) return <div className="overview-loading">요금제 카탈로그 로딩 중…</div>;
  return <section className="plans-view holistic-plans">
    <div className="mrc-meta">
      <strong>{carrier} · 요금제별 크레딧</strong>
      <span>{entry?.checkedDate ? `가격 확인 ${entry.checkedDate}` : `가격 확인 ${catalog.meta?.generatedDate || "미확인"}`}
        {entry?.stale ? " · 이전 수집본" : ""} · 1회선 AutoPay · 세금·수수료 제외</span></div>
    <div className="holistic-grid">
      {plans.map((plan) => {
        const stats = plan.tier ? tierStats[plan.tier] : null;
        return <article key={plan.id} className="holistic-card">
          <header><div><strong>{plan.name}</strong>
            <small className={`plan-tier ${plan.tier || ""}`}>{plan.tier || ({ "off-ladder": "등급 외", "current-above-high": "High보다 상위", legacy: "단종", segment: "대상 한정", current: "판매 중" }[plan.status] || plan.status)}</small></div>
            <b>{plan.monthlyPrice != null ? `${money(plan.monthlyPrice)}/mo` : "미확인"}
              {plan.priceWithoutAutopay != null && <small>AutoPay 없으면 {money(plan.priceWithoutAutopay)}</small>}</b></header>
          {plan.priceNote && <p className="holistic-price-note">{plan.priceNote}</p>}
          <dl>
            <div><dt>고속 데이터</dt><dd>{plan.premiumData || "미확인"}</dd></div>
            <div><dt>핫스팟</dt><dd>{plan.hotspot || "미확인"}</dd></div>
            <div><dt>스트리밍</dt><dd>{plan.streaming || "미확인"}</dd></div>
            <div><dt>핵심 혜택</dt><dd>{plan.perks || "미확인"}</dd></div>
            <div><dt>국제</dt><dd>{plan.international || "미확인"}</dd></div>
            <div><dt>연결기기</dt><dd>{plan.connectedDevice || "미확인"}</dd></div>
            <div><dt>프로모션 자격</dt><dd>{plan.promoEligibility || "미확인"}</dd></div>
            {stats && <div className="holistic-credit"><dt>크레딧</dt><dd>최대 {money(stats.max)} · {stats.n}건 중 기기 Free {stats.onUs}건
              {plan.monthlyPrice != null && stats.onUs > 0 && <> (MRC {money(plan.monthlyPrice)})</>}</dd></div>}
          </dl>
          <p className="holistic-diff"><b>옆 요금제와 차이</b> {plan.differentiator || "미확인"}</p>
        </article>;
      })}
    </div>
    {(catalog.changes || []).length > 0 && <section className="holistic-changes">
      <h3>가격 변경 감지</h3>
      <ul>{catalog.changes.slice(-10).map((c, i) =>
        <li key={i}>{c.date} {c.carrier} {c.plan}: {money(c.from)} → {money(c.to)}</li>)}</ul>
    </section>}
    <p className="holistic-note"><ShieldCheck size={13} /> {entry?.stale ? "최근 확인에서 공식 가격을 읽지 못했거나 금액이 달라져 이전에 확인한 금액입니다" : carrier === "T-Mobile" ? "공식 프로모션 약관에 적힌 요금제 가격과 매일 대조" : "공식 요금제 페이지에서 매일 확인"} ·{" "}
      {entry?.sourceUrl && <a href={entry.sourceUrl} target="_blank" rel="noreferrer">
        {carrier} 공식 요금제 <ExternalLink size={12} /></a>}</p>
  </section>;
}
