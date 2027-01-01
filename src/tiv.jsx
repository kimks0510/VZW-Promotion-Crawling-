import React, { useEffect, useMemo, useState } from "react";
import HISTORY from "./apple-tiv-history.json";
import { segOf, displayModel } from "./calendar.jsx";

// Trade-in value trend of the makers' own stores. Apple changes its whole list
// at once, so the table has one column per change; 2026 changes before our own
// daily record are the lists published by MacRumors and 9to5Mac.
const DAY = 86400000;
const day = (s) => Date.parse(`${s}T00:00:00Z`);
const md = (s) => s.slice(5).replace("-", "/");
const usd = (v) => `$${Math.round(v).toLocaleString("en-US")}`;
const move = (d) => `${d < 0 ? "▼" : "▲"}${usd(Math.abs(d))}`;
const tone = (d) => d < 0 ? "cal-down" : d > 0 ? "cal-up" : "cal-same";
const PICKS = {
  Apple: ["iPhone 17 Pro Max", "iPhone 17 Pro", "iPhone 16 Pro Max", "iPhone 15 Pro Max"],
  Samsung: null, // the four most valuable phones on its list
};

export function tivTrend(manufacturer, brand) {
  const own = (manufacturer?.tradeInValueHistory || []).filter((v) => v.brand === brand);
  const good = own.filter((v) => v.condition === "good");
  const lists = brand === "Apple" ? (manufacturer?.tradeInHistory || []).filter((h) => h.brand === brand) : [];
  const today = good.reduce((a, v) => v.last > a ? v.last : a, "");
  const points = brand === "Apple" ? [...HISTORY] : [];
  for (const date of [...new Set([...good.map((v) => v.first), ...lists.map((h) => h.date)])].sort()) {
    // Same basis as the published lists: Apple's "up to" list where it names the phone.
    const list = lists.find((h) => h.date === date)?.perModelTable || [];
    const values = Object.fromEntries(good.filter((v) => v.first <= date && v.last >= date)
      .map((v) => [v.device, list.find((x) => x.device === v.device)?.maxCredit ?? v.value]));
    const before = points.at(-1)?.values;
    if (Object.keys(values).length && (!before || Object.keys(values).some((d) => before[d] !== values[d])))
      points.push({ date, values });
  }
  const rows = [...new Set(good.filter((v) => v.last === today).map((v) => v.device))].map((device) => {
    const values = points.map((p) => p.values[device] ?? null);
    const known = values.filter((v) => v != null);
    const now = (condition) => own.find((v) => v.device === device && v.condition === condition && v.last === today)?.value ?? null;
    return { device, seg: segOf(brand, device), values, now: known.at(-1), total: known.at(-1) - known[0],
      moves: values.map((v, i) => {
        const was = values.slice(0, i).findLast((x) => x != null);
        return v == null || was == null ? null : v - was;
      }),
      damaged: now("damaged"), display: now("display") };
  }).filter((r) => r.now != null).sort((a, b) => a.seg.rank - b.seg.rank || b.now - a.now);
  return { points, rows, today };
}

function Chart({ points, rows, slots, today }) {
  const [el, setEl] = useState(null);
  const [width, setWidth] = useState(1000);
  const [at, setAt] = useState(null);
  useEffect(() => {
    if (!el) return;
    const ro = new ResizeObserver(() => setWidth(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, [el]);
  const lines = slots.map((device, slot) => ({ slot, row: rows.find((r) => r.device === device) })).filter((l) => l.row);
  const all = lines.flatMap((l) => l.row.values).filter((v) => v != null);
  if (!all.length) return <div className="tiv-chart" ref={setEl}><p>아래 표에서 기종을 누르면 추이가 나옵니다.</p></div>;
  const H = 300, L = 48, R = 190, T = 16, B = 30;
  const lo = Math.max(0, Math.floor(Math.min(...all) / 100 - 0.5) * 100), hi = Math.ceil(Math.max(...all) / 100 + 0.2) * 100;
  const from = day(points[0].date), to = Math.max(day(today), from + DAY);
  const x = (t) => L + (t - from) / (to - from) * (width - L - R);
  const y = (v) => T + (hi - v) / (hi - lo) * (H - T - B);
  const step = (hi - lo) / 100 > 6 ? 200 : 100;
  const ticks = [];
  for (let v = lo; v <= hi; v += step) ticks.push(v);
  // End labels keep 17px apart.
  const ends = lines.map((l) => ({ ...l, y: y(l.row.now) })).sort((a, b) => a.y - b.y);
  ends.forEach((e, i) => { if (i) e.y = Math.max(e.y, ends[i - 1].y + 17); });
  const path = (row) => `${row.values.reduce((d, v, i) => v == null ? d
    : d ? `${d}H${x(day(points[i].date))}V${y(v)}` : `M${x(day(points[i].date))} ${y(v)}`, "")}H${x(to)}`;
  const shown = at == null ? null : points.findLastIndex((p) => day(p.date) <= at);
  const pick = (e) => {
    const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
    setAt(Math.min(to, Math.max(from, from + (px - L) / (width - L - R) * (to - from))));
  };
  return <div className="tiv-chart" ref={setEl}>
    <svg width={width} height={H} role="img" aria-label="TIV 추이" onPointerMove={pick} onPointerLeave={() => setAt(null)}>
      {ticks.map((v) => <g key={v}><line x1={L} x2={width - R} y1={y(v)} y2={y(v)} className="tiv-grid" /><text x={L - 8} y={y(v) + 4} textAnchor="end">{usd(v)}</text></g>)}
      {points.map((p, i) => (i || points.length === 1) && <text key={p.date} x={x(day(p.date))} y={H - 8} textAnchor={i > 1 ? "middle" : "start"}>{md(p.date)}</text>)}
      {to - day(points.at(-1).date) > 20 * DAY && <text x={x(to)} y={H - 8} textAnchor="middle">오늘</text>}
      {at != null && <line x1={x(at)} x2={x(at)} y1={T} y2={H - B} className="tiv-cross" />}
      {lines.map(({ slot, row }) => <g key={row.device} className={`tiv-s${slot}`}>
        <path d={path(row)} />
        {row.values.map((v, i) => v != null && <circle key={i} cx={x(day(points[i].date))} cy={y(v)} r="4" />)}
      </g>)}
      {ends.map(({ slot, row, y: cy }) => <g key={row.device} className={`tiv-s${slot}`}>
        <circle cx={width - R + 12} cy={cy} r="4" /><text x={width - R + 22} y={cy + 4} className="tiv-end">{displayModel(row.device)} {usd(row.now)}</text></g>)}
    </svg>
    {shown != null && shown >= 0 && <div className="tiv-tip" style={{ left: Math.min(x(at) + 12, width - 252) }}>
      <b>{new Date(at).toISOString().slice(0, 10)}</b>
      {lines.map(({ slot, row }) => {
        const v = row.values.slice(0, shown + 1).findLast((n) => n != null);
        return <span key={row.device}><i className={`tiv-dot tiv-s${slot}`} />{displayModel(row.device)}<strong>{v == null ? "—" : usd(v)}</strong></span>;
      })}
    </div>}
  </div>;
}

export function TivView({ manufacturer }) {
  const [brand, setBrand] = useState("Apple");
  const [picked, setPicked] = useState({});
  const { points, rows, today } = useMemo(() => tivTrend(manufacturer, brand), [manufacturer, brand]);
  if (!rows.length) return <section className="tiv-view"><p>TIV 데이터가 아직 없습니다.</p></section>;
  const slots = picked[brand] || PICKS[brand] || [...rows].sort((a, b) => b.now - a.now).slice(0, 4).map((r) => r.device);
  // A phone keeps its color while shown; a new one takes the free color.
  const toggle = (device) => {
    const next = [...slots], i = slots.indexOf(device);
    if (i >= 0) next[i] = null; else next[next.includes(null) ? next.indexOf(null) : 3] = device;
    setPicked({ ...picked, [brand]: next });
  };
  const last = rows.map((r) => r.moves.at(-1)).filter((d) => d != null);
  const count = (f) => last.filter(f).length;
  const idle = Math.round((day(today) - day(points.at(-1).date)) / DAY);
  const drop = [...rows].sort((a, b) => a.total - b.total)[0];
  const multi = points.length > 1;
  const samsung = brand === "Samsung";
  return <section className="tiv-view">
    <div className="tiv-head">
      <div className="tiv-brands">{["Apple", "Samsung"].map((b) => <button key={b} className={b === brand ? "active" : ""} onClick={() => setBrand(b)}>{b}닷컴</button>)}</div>
      <span>{samsung ? "새 폰 구매 없이 반납할 때 최대 금액" : "정상 상태 최대 금액"} · {today} 확인</span>
    </div>
    <div className="tiv-cards">
      <div><small>마지막 변경</small><strong>{multi ? points.at(-1).date : "변경 없음"}</strong><span>{multi ? `이후 ${idle}일째 같은 금액` : `${points[0].date}부터 기록`}</span></div>
      {multi && <div><small>그때 바뀐 기종</small><strong><em className="cal-down">인하 {count((d) => d < 0)}</em> · <em className="cal-up">인상 {count((d) => d > 0)}</em></strong><span>같은 금액 {count((d) => d === 0)}</span></div>}
      {multi && drop.total < 0 && <div><small>2026년 1월 이후 가장 많이 내린 기종</small><strong>{displayModel(drop.device)} <em className="cal-down">{move(drop.total)}</em></strong><span>{usd(drop.now - drop.total)} → {usd(drop.now)}</span></div>}
    </div>
    <Chart points={points} rows={rows} slots={slots} today={today} />
    <div className="tiv-table"><table>
      <thead><tr><th>Seg</th><th>Model</th>
        {points.map((p, i) => <th key={p.date}>{!samsung && !i ? "2026 1/15 이전" : i === points.length - 1 ? `${md(p.date)} ~ 오늘` : md(p.date)}</th>)}
        {multi && <th>누적</th>}{!samsung && <><th>가벼운 손상</th><th>화면 파손</th></>}</tr></thead>
      <tbody>{rows.map((r, n) => {
        const slot = slots.indexOf(r.device);
        return <tr key={r.device} className={n && rows[n - 1].seg.rank !== r.seg.rank ? "start" : ""}>
          <td>{r.seg.label}</td>
          <td><button aria-pressed={slot >= 0} onClick={() => toggle(r.device)}><i className={`tiv-dot${slot >= 0 ? ` tiv-s${slot}` : ""}`} />{displayModel(r.device)}</button></td>
          {r.values.map((v, i) => <td key={i} className={i === r.values.length - 1 ? "now" : ""}>{v == null ? "—" : usd(v)}{r.moves[i] ? <small className={tone(r.moves[i])}>{move(r.moves[i])}</small> : null}</td>)}
          {multi && <td className={tone(r.total)}>{r.total ? move(r.total) : "동일"}</td>}
          {!samsung && <><td>{r.damaged == null ? "—" : usd(r.damaged)}</td><td>{r.display == null ? "—" : usd(r.display)}</td></>}
        </tr>;
      })}</tbody>
    </table></div>
    <p className="tiv-src">{samsung ? <>출처 <a href="https://www.samsung.com/us/trade-in/" target="_blank" rel="noreferrer">삼성닷컴 반납 (공식 대행 Likewize)</a></>
      : <>출처 <a href="https://www.apple.com/shop/trade-in" target="_blank" rel="noreferrer">애플닷컴 반납</a>(2026-12-31부터 매일), 그 이전은 {HISTORY.slice(1).map((p) => <a key={p.date} href={p.url} target="_blank" rel="noreferrer">{p.source} {md(p.date)}</a>)}</>}</p>
  </section>;
}
