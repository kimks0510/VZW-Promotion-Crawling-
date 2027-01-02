import React, { useEffect, useMemo, useRef, useState } from "react";
import HISTORY from "./apple-tiv-history.json";
import { segOf, displayModel, isoWeek } from "./calendar.jsx";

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

// Traded-in phones are all older ones, so the A series goes below every S, Z and FE.
const order = (r) => r.seg.rank + (r.seg.label.startsWith("A ") ? 500 : 0);

export function tivTrend(manufacturer, brand, past = brand === "Apple" ? HISTORY : [], withOlder = false) {
  const own = (manufacturer?.tradeInValueHistory || []).filter((v) => v.brand === brand);
  const good = own.filter((v) => v.condition === "good");
  const lists = brand === "Apple" ? (manufacturer?.tradeInHistory || []).filter((h) => h.brand === brand) : [];
  const today = good.reduce((a, v) => v.last > a ? v.last : a, "");
  const points = [], known = {};
  for (const date of [...new Set([...past.map((p) => p.date), ...good.map((v) => v.first), ...lists.map((h) => h.date)])].sort()) {
    // Same basis as the published lists: Apple's "up to" list where it names the phone.
    const list = lists.find((h) => h.date === date)?.perModelTable || [];
    const copy = past.find((p) => p.date === date);
    const values = { ...copy?.values, ...Object.fromEntries(good.filter((v) => v.first <= date && v.last >= date)
      .map((v) => [v.device, list.find((x) => x.device === v.device)?.maxCredit ?? v.value])) };
    if (Object.keys(values).some((d) => known[d] !== values[d])) points.push({ ...copy, date, values });
    Object.assign(known, values);
  }
  // Phones only a copied list names keep that list's date instead of counting as read today.
  const live = new Set(good.filter((v) => v.last === today).map((v) => v.device));
  const older = withOlder ? Object.keys(known).filter((d) => !live.has(d)) : [];
  const rows = [...live, ...older].map((device) => {
    const values = points.map((p) => p.values[device] ?? null);
    const known = values.filter((v) => v != null);
    const now = (condition) => own.find((v) => v.device === device && v.condition === condition && v.last === today)?.value ?? null;
    return { device, asOf: live.has(device) ? null : points[values.findLastIndex((v) => v != null)]?.date, seg: segOf(brand, device), values, now: known.at(-1), total: known.at(-1) - known[0],
      moves: values.map((v, i) => {
        const was = values.slice(0, i).findLast((x) => x != null);
        return v == null || was == null ? null : v - was;
      }),
      damaged: now("damaged"), display: now("display") };
  }).filter((r) => r.now != null).sort((a, b) => order(a) - order(b) || b.now - a.now);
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
  const narrow = width < 560; // phone: names go in a legend, only prices stay at the line ends
  const H = narrow ? 240 : 300, L = narrow ? 50 : 54, R = narrow ? 62 : 190, T = 16, B = 30;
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
    : d ? `${d}H${x(day(points[i].date))}V${y(v)}` : `M${x(day(points[i].date))} ${y(v)}`, "")}${row.asOf ? "" : `H${x(to)}`}`;
  // Date labels, newest first, 42px apart.
  const dates = [];
  if (to - day(points.at(-1).date) > 20 * DAY) dates.push({ at: x(to), text: "오늘" });
  for (const p of points.slice(points.length > 1 ? 1 : 0).reverse()) {
    const at = Math.max(x(day(p.date)), L + 16);
    if (!dates.length || dates.at(-1).at - at >= 42) dates.push({ at, text: md(p.date) });
  }
  const shown = at == null ? null : points.findLastIndex((p) => day(p.date) <= at);
  const pick = (e) => {
    const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
    setAt(Math.min(to, Math.max(from, from + (px - L) / (width - L - R) * (to - from))));
  };
  return <div className="tiv-chart" ref={setEl}>
    <svg width={width} height={H} role="img" aria-label="TIV 추이" onPointerMove={pick} onPointerLeave={() => setAt(null)}>
      {ticks.map((v) => <g key={v}><line x1={L} x2={width - R} y1={y(v)} y2={y(v)} className="tiv-grid" /><text x={L - 8} y={y(v) + 4} textAnchor="end">{usd(v)}</text></g>)}
      {dates.map((d) => <text key={d.text} x={d.at} y={H - 8} textAnchor="middle">{d.text}</text>)}
      {at != null && <line x1={x(at)} x2={x(at)} y1={T} y2={H - B} className="tiv-cross" />}
      {lines.map(({ slot, row }) => <g key={row.device} className={`tiv-s${slot}`}>
        <path d={path(row)} />
        {row.values.map((v, i) => v != null && <circle key={i} cx={x(day(points[i].date))} cy={y(v)} r="4" />)}
      </g>)}
      {ends.map(({ slot, row, y: cy }) => <g key={row.device} className={`tiv-s${slot}`}>
        <circle cx={width - R + 12} cy={cy} r="4" /><text x={width - R + 22} y={cy + 4} className="tiv-end">{narrow ? "" : `${displayModel(row.device)} `}{usd(row.now)}{!narrow && row.asOf ? ` (${md(row.asOf)})` : ""}</text></g>)}
    </svg>
    {narrow && <div className="tiv-legend">{lines.map(({ slot, row }) => <span key={row.device}><i className={`tiv-dot tiv-s${slot}`} />{displayModel(row.device)}{row.asOf && ` (${md(row.asOf)})`}</span>)}</div>}
    {shown != null && shown >= 0 && <div className="tiv-tip" style={{ left: Math.max(0, Math.min(x(at) + 12, width - 252)) }}>
      <b>{new Date(at).toISOString().slice(0, 10)}</b>
      {lines.map(({ slot, row }) => {
        const v = row.values.slice(0, shown + 1).findLast((n) => n != null);
        return <span key={row.device}><i className={`tiv-dot tiv-s${slot}`} />{displayModel(row.device)}<strong>{v == null ? "—" : usd(v)}</strong></span>;
      })}
    </div>}
  </div>;
}

// Calendar periods from the first record to today: [label, column px, fewest
// columns]. A short history gets empty columns before its first record.
const MODES = { day: ["일", 46, 28], week: ["주", 62, 20], month: ["월", 104, 12] };
export function periods(mode, firstDate, today) {
  const first = day(firstDate), end = day(today), now = new Date(end);
  const back = (n) => mode === "month" ? Date.UTC(now.getUTCFullYear(), now.getUTCMonth() - n, 1)
    : mode === "week" ? end - ((now.getUTCDay() + 6) % 7 + 7 * n) * DAY : end - n * DAY;
  const starts = [];
  for (let n = 0; n < MODES[mode][2] || starts[0] > first; n++) starts.unshift(back(n));
  return starts.map((t, i) => {
    const date = new Date(t).toISOString().slice(0, 10), dow = new Date(t).getUTCDay();
    return { start: t, end: i + 1 < starts.length ? starts[i + 1] - DAY : end, now: i === starts.length - 1,
      group: mode === "month" ? `${date.slice(0, 4)}년` : `${date.slice(0, 4)}년 ${+date.slice(5, 7)}월`,
      label: mode === "month" ? `${+date.slice(5, 7)}월` : mode === "week" ? `W${isoWeek(t)}` : String(+date.slice(8)),
      sub: mode === "week" ? md(date) : mode === "day" ? "일월화수목금토"[dow] : "", weekend: mode === "day" && dow % 6 === 0 };
  });
}

// One bar per stretch of periods that end on the same value.
export function runs(row, points, cols) {
  const out = [];
  for (const col of cols) {
    const i = points.findLastIndex((p, n) => day(p.date) <= col.end && row.values[n] != null);
    const v = i < 0 ? null : row.values[i], last = out.at(-1);
    if (last && last.v === v) last.span++;
    else out.push({ v, span: 1, start: col.start, date: i < 0 ? null : points[i].date, move: v != null && last?.v != null ? v - last.v : 0 });
  }
  return out;
}

function Timeline({ points, rows, slots, toggle, today, mode }) {
  const box = useRef(null);
  const width = MODES[mode][1];
  const [narrow] = useState(() => window.innerWidth <= 760); // phone: no Seg column, room for the bars
  const left = narrow ? 142 : 244;
  const cols = useMemo(() => periods(mode, points[0].date, today), [mode, points, today]);
  useEffect(() => { if (box.current) box.current.scrollLeft = box.current.scrollWidth; }, [cols]);
  const groups = [];
  for (const col of cols) {
    if (groups.at(-1)?.label === col.group) groups.at(-1).span++;
    else groups.push({ label: col.group, span: 1 });
  }
  return <div className="tiv-table tiv-time" ref={box}><table style={{ width: left + cols.length * width, "--tiv-left": `${left}px` }}>
    <colgroup>{!narrow && <col style={{ width: 76 }} />}<col style={{ width: narrow ? 142 : 168 }} />{cols.map((col) => <col key={col.start} style={{ width }} />)}</colgroup>
    <thead>
      <tr>{!narrow && <th rowSpan={2} className="tiv-c1">Seg</th>}<th rowSpan={2} className="tiv-c2">Model</th>{groups.map((g) => <th key={g.label} colSpan={g.span} className="tiv-group"><span>{g.span * width < 90 ? g.label.split(" ").at(-1) : g.label}</span></th>)}</tr>
      <tr>{cols.map((col) => <th key={col.start} className={`${col.now ? "now" : ""}${col.weekend ? " weekend" : ""}`}>{col.label}{col.sub && <small>{col.sub}</small>}</th>)}</tr>
    </thead>
    <tbody>{rows.map((r, n) => {
      const slot = slots.indexOf(r.device);
      return <tr key={r.device} className={n && rows[n - 1].seg.rank !== r.seg.rank ? "start" : ""}>
        {!narrow && <td className="tiv-c1">{r.seg.label}</td>}
        <td className="tiv-c2"><button aria-pressed={slot >= 0} onClick={() => toggle(r.device)}><i className={`tiv-dot${slot >= 0 ? ` tiv-s${slot}` : ""}`} />{displayModel(r.device)}</button></td>
        {runs(r, points, cols).map((b) => <td key={b.start} colSpan={b.span}>{b.v != null && <div className={`tiv-bar${r.asOf ? " old" : ""}${b.move < 0 ? " down" : b.move > 0 ? " up" : ""}`}
          title={`${displayModel(r.device)} ${usd(b.v)}${r.asOf ? ` (${r.asOf} 확인)` : b.move ? ` (${move(b.move)}, ${b.date})` : ""}`}>
          <span>{usd(b.v)}{r.asOf && <small>{md(r.asOf)}</small>}{b.move && b.span * width >= 96 ? <small className={tone(b.move)}>{move(b.move)}</small> : null}</span></div>}</td>)}
      </tr>;
    })}</tbody>
  </table></div>;
}

export function TivView({ manufacturer, canada, country }) {
  const ca = country === "CA";
  const [brand, setBrand] = useState("Apple");
  const [picked, setPicked] = useState({});
  const [mode, setMode] = useState("week");
  const { points, rows, today } = useMemo(() => ca ? tivTrend(canada, brand, brand === "Apple" ? canada?.appleListHistory : [], true) : tivTrend(manufacturer, brand), [manufacturer, canada, ca, brand]);
  const pickKey = `${country} ${brand}`;
  if (!rows.length) return <section className="tiv-view"><p>TIV 데이터가 아직 없습니다.</p></section>;
  const slots = picked[pickKey] || (!ca && PICKS[brand]) || rows.filter((r) => !r.asOf).sort((a, b) => b.now - a.now).slice(0, 4).map((r) => r.device);
  // A phone keeps its color while shown; a new one takes the free color.
  const toggle = (device) => {
    const next = [...slots], i = slots.indexOf(device);
    if (i >= 0) next[i] = null; else next[next.includes(null) ? next.indexOf(null) : 3] = device;
    setPicked({ ...picked, [pickKey]: next });
  };
  const last = rows.map((r) => r.moves.at(-1)).filter((d) => d != null);
  const count = (f) => last.filter(f).length;
  const idle = Math.round((day(today) - day(points.at(-1).date)) / DAY);
  const drop = [...rows].sort((a, b) => a.total - b.total)[0];
  const multi = points.length > 1;
  const samsung = brand === "Samsung";
  const between = ca && points.length === 2 && points[0].source && !points[1].source; // one copied list, then our own record
  const copied = points.filter((p) => p.source).at(-1);
  const graded = !samsung && !ca; // values by condition
  return <section className="tiv-view">
    <div className="tiv-head">
      <div className="tiv-brands">{["Apple", "Samsung"].map((b) => <button key={b} className={b === brand ? "active" : ""} onClick={() => setBrand(b)}>{b}닷컴{ca ? " 캐나다" : ""}</button>)}</div>
      <span>{ca ? `${samsung ? "새 갤럭시 구매 시" : "기종별"} 최대 금액(CAD)` : samsung ? "새 폰 구매 없이 반납할 때 최대 금액" : "정상 상태 최대 금액"} · {today} 확인</span>
    </div>
    <div className="tiv-cards">
      <div><small>마지막 변경</small><strong>{between ? `${md(points[0].date)} ~ ${md(points[1].date)} 사이` : multi ? points.at(-1).date : "변경 없음"}</strong><span>{between ? `${md(points[1].date)}부터 매일 확인, 이후 같은 금액` : multi ? `이후 ${idle}일째 같은 금액` : `${points[0].date}부터 기록`}</span></div>
      {multi && <div><small>그때 바뀐 기종</small><strong><em className="cal-down">인하 {count((d) => d < 0)}</em> · <em className="cal-up">인상 {count((d) => d > 0)}</em></strong><span>같은 금액 {count((d) => d === 0)}</span></div>}
      {multi && drop.total < 0 && <div><small>{ca ? points[0].date : "2026년 1월"} 이후 가장 많이 내린 기종</small><strong>{displayModel(drop.device)} <em className="cal-down">{move(drop.total)}</em></strong><span>{usd(drop.now - drop.total)} → {usd(drop.now)}</span></div>}
    </div>
    <Chart points={points} rows={rows} slots={slots} today={today} />
    <div className="tiv-head">
      <div className="tiv-brands tiv-modes">{[...Object.entries(MODES).map(([k, [label]]) => [k, label]), ["change", "변경일"]].map(([k, label]) =>
        <button key={k} className={k === mode ? "active" : ""} onClick={() => setMode(k)}>{label}</button>)}</div>
      {mode !== "change" && <span><i className="tiv-key down" />인하<i className="tiv-key up" />인상<i className="tiv-key" />첫 금액</span>}
    </div>
    {mode !== "change" ? <Timeline {...{ points, rows, slots, toggle, today, mode }} /> : <div className="tiv-table"><table>
      <thead><tr><th>Seg</th><th>Model</th>
        {points.map((p, i) => <th key={p.date}>{graded && !i ? "2026 1/15 이전" : i === points.length - 1 ? `${md(p.date)} ~ 오늘` : md(p.date)}</th>)}
        {multi && <th>누적</th>}{graded && <><th>가벼운 손상</th><th>화면 파손</th></>}</tr></thead>
      <tbody>{rows.map((r, n) => {
        const slot = slots.indexOf(r.device);
        return <tr key={r.device} className={n && rows[n - 1].seg.rank !== r.seg.rank ? "start" : ""}>
          <td>{r.seg.label}</td>
          <td><button aria-pressed={slot >= 0} onClick={() => toggle(r.device)}><i className={`tiv-dot${slot >= 0 ? ` tiv-s${slot}` : ""}`} />{displayModel(r.device)}</button></td>
          {r.values.map((v, i) => <td key={i} className={i === r.values.length - 1 ? "now" : ""}>{v == null ? "—" : usd(v)}{r.moves[i] ? <small className={tone(r.moves[i])}>{move(r.moves[i])}</small> : null}</td>)}
          {multi && <td className={tone(r.total)}>{r.asOf ? "—" : r.total ? move(r.total) : "동일"}</td>}
          {graded && <><td>{r.damaged == null ? "—" : usd(r.damaged)}</td><td>{r.display == null ? "—" : usd(r.display)}</td></>}
        </tr>;
      })}</tbody>
    </table></div>}
    <p className="tiv-src">{ca ? <>출처 <a href={samsung ? "https://www.samsung.com/ca/trade-in/" : "https://www.apple.com/ca/shop/trade-in"} target="_blank" rel="noreferrer">{brand}닷컴 캐나다 반납</a>({(points.find((p) => !p.source) || points[0]).date}부터 매일). {samsung ? "용량이 여러 개면 가장 높은 금액입니다." : copied && <>점선 막대는 애플이 페이지에 금액을 적지 않는 구형 기종으로, <a href={copied.url} target="_blank" rel="noreferrer">{copied.source}가 {copied.date}에 옮겨 적은 애플 목록</a>의 금액입니다. 지금은 다를 수 있습니다.</>}</>
      : samsung ? <>출처 <a href="https://www.samsung.com/us/trade-in/" target="_blank" rel="noreferrer">삼성닷컴 반납 (공식 대행 Likewize)</a></>
      : <>출처 <a href="https://www.apple.com/shop/trade-in" target="_blank" rel="noreferrer">애플닷컴 반납</a>(2026-12-31부터 매일), 그 이전은 {HISTORY.slice(1).map((p) => <a key={p.date} href={p.url} target="_blank" rel="noreferrer">{p.source} {md(p.date)}</a>)}</>}</p>
  </section>;
}
