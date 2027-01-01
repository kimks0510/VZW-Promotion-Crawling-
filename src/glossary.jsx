import React from "react";

// Glossary view: line-action matrix, BYOD, Verizon plan ranking, T-Mix.
// Static explainer based on collected public data (2026-12-29 basis,
// 1-line AutoPay, taxes/fees excluded). Pillar names are English-first
// with Korean as the sub-label; carrier-preference rank is secondary
// info at the bottom of each matrix cell.

const MATRIX = [
  {
    row: "NEW",
    rowSub: "신규가입 · 첫 회선",
    cells: [
      {
        body: "경쟁사 고객을 번호까지 뺏어와 신규 계정 개설",
        example: "예: T-Mobile 쓰던 사람이 번호 그대로 Verizon 신규가입",
        rank: "우대 1순위",
        tone: "top",
      },
      {
        body: "새 번호로 신규 계정 개설",
        example: "예: 처음 Verizon 가입하면서 번호 새로 발급",
        rank: "우대 3순위",
        tone: "high",
      },
    ],
  },
  {
    row: "AAL",
    rowSub: "회선추가 · Add a Line",
    cells: [
      {
        body: "기존 계정에 타사 번호를 추가 회선으로 이동",
        example: "예: 내 Verizon 계정에 배우자 T-Mobile 번호 추가",
        rank: "우대 2순위",
        tone: "high",
      },
      {
        body: "기존 계정에 새 번호 회선 추가",
        example: "예: 자녀용 회선 새 번호로 개통",
        rank: "우대 4순위",
        tone: "",
      },
    ],
  },
  {
    row: "UPG",
    rowSub: "기기변경 · Upgrade",
    cells: [
      {
        body: "이미 그 통신사 회선이라 가져올 번호가 없음",
        example: null,
        rank: "해당 없음",
        tone: "na",
      },
      {
        body: "기존 회선 그대로 기기만 교체",
        example: "예: Verizon S25 쓰다가 S26 Ultra로 기기변경",
        rank: "우대 5순위",
        tone: "low",
      },
    ],
  },
];

const PLAN_RANKING = [
  { rank: 1, name: "Ultimate", price: "$95", tier: "High", note: "핫스팟 200GB · 로밍 210+국" },
  { rank: 2, name: "Plus", price: "$80", tier: "Mid", note: "UW 풀속도 · 핫스팟 30GB" },
  { rank: 3, name: "Simplicity", price: "$45", tier: "사다리 밖", note: "UW + 핫스팟, BYOD 시 $30" },
  { rank: 4, name: "Welcome", price: "$65", tier: "Low", note: "핫스팟 없음 · 속도 제한 가능" },
];

export function GlossaryView() {
  return (
    <section className="glossary">
      <header className="glossary-head">
        <p>GLOSSARY</p>
        <h2>용어 설명</h2>
        <span>2026-12-29 기준, 수집 데이터 기반. 금액은 1회선 AutoPay, 세금·수수료 제외.</span>
      </header>

      <article className="glossary-panel">
        <h3>약어</h3>
        <div className="glossary-matrix-scroll">
          <table className="glossary-table glossary-terms">
            <thead><tr><th>용어</th><th>뜻</th></tr></thead>
            <tbody>
              <tr><td><b>T/I</b></td><td>Trade-in. 쓰던 폰을 반납하면 받는 크레딧</td></tr>
              <tr><td><b>Tier1 / Tier2</b></td><td>T/I 반납 기기 구분. Tier1이 크레딧이 가장 큰 기종, 아래로 갈수록 오래된 기종</td></tr>
              <tr><td><b>AC</b></td><td>Any Condition. 반납 기기 상태와 상관없이 인정</td></tr>
              <tr><td><b>TIV</b></td><td>Trade-in Value. 반납 기기 자체의 가치. 프로모션 크레딧과 별개이고 기준선으로도 쓰임 (예: TIV $95 이상)</td></tr>
              <tr><td><b>EIP</b></td><td>Equipment Installment Plan. T/I 없이 월 할부에 붙는 할인</td></tr>
              <tr><td><b>RV</b></td><td>Residual Value. 만기에 기기를 반납하는 조건으로 월 납부금을 낮춘 할부 (캐나다)</td></tr>
              <tr><td><b>RRP</b></td><td>권장 소비자가. 할인 전 기기값</td></tr>
              <tr><td><b>MRC</b></td><td>Monthly Recurring Charge. 요금제 + 크레딧 적용 후 월 기기값</td></tr>
              <tr><td><b>Port / Non-Port</b></td><td>타사 번호를 옮겨 오는 개통 / 새 번호 개통</td></tr>
              <tr><td><b>SS / Co.A / Co.G / Co.M</b></td><td>삼성 / 애플 / 구글 / 모토로라</td></tr>
              <tr><td><b>OA</b></td><td>Other Android. 그 외 안드로이드 제조사 (Kyocera, Orbic, TCL 등)</td></tr>
            </tbody>
          </table>
        </div>
      </article>

      <article className="glossary-panel">
        <h3>라인액션 매트릭스 — 통신사 우대 순위</h3>
        <div className="glossary-matrix-scroll">
          <div className="glossary-matrix">
            <div className="glossary-matrix-corner" />
            <div className="glossary-matrix-colhead">
              <strong>Port-in</strong>
              <small>번호이동 · 쓰던 번호 그대로</small>
            </div>
            <div className="glossary-matrix-colhead">
              <strong>Non-port</strong>
              <small>신규개통 · 새 번호 발급</small>
            </div>
            {MATRIX.map((row) => (
              <React.Fragment key={row.row}>
                <div className="glossary-matrix-rowhead">
                  <strong>{row.row}</strong>
                  <small>{row.rowSub}</small>
                </div>
                {row.cells.map((cell) => (
                  <div key={cell.rank} className={`glossary-cell ${cell.tone}`}>
                    <p>{cell.body}</p>
                    {cell.example && <small className="glossary-example">{cell.example}</small>}
                    <small className="glossary-rank">{cell.rank}</small>
                  </div>
                ))}
              </React.Fragment>
            ))}
          </div>
        </div>
        <p className="glossary-footnote">
          * 순위는 개념상 통신사 우대 순서(신규가입 &gt; 회선추가, 번호이동 &gt; 신규개통).
          실제 프로모션 금액은 신규가입·회선추가가 같은 금액으로 묶이는 경우가 많아
          1·2순위, 3·4순위가 동률이 되기도 함.
          예: Verizon S26 Ultra 신규가입·회선추가 $1,200 vs 기기변경 $1,020.
        </p>
      </article>

      <article className="glossary-panel">
        <h3>BYOD (Bring Your Own Device) — Verizon</h3>
        <p className="glossary-body">
          기기 새로 안 사고 쓰던 폰 그대로 가져와 회선만 개통하는 것. 한국으로 치면
          자급제/알뜰폰식 개통과 비슷함. 핵심은 기기 할인이 아니라 <b>요금제/회선 할인</b>이라,
          기기값은 $0이지만 새 기기 크레딧($1,200 등)은 받지 못하는 구조.
        </p>
        <p className="glossary-body">
          같은 사람 예시 — T-Mobile 쓰던 사람이 쓰던 Galaxy 그대로 들고 Verizon으로 번호이동:
        </p>
        <div className="glossary-byod-grid">
          <div className="glossary-byod-card">
            <strong>Simplicity Switch &amp; Save</strong>
            <small>싼 요금제로 월요금 자체를 낮추는 구조</small>
            <ul>
              <li>Simplicity 요금제 $45 − 스위치 할인 $15 = <b>월 $30</b></li>
              <li>기기 할부금 $0이라 <b>MRC도 $30</b>. 대신 새 기기 크레딧 없음.</li>
            </ul>
          </div>
          <div className="glossary-byod-card">
            <strong>myPlan BYOD 스위처 크레딧</strong>
            <small>비싼 요금제 쓰면서 스위치 보상을 받는 구조</small>
            <ul>
              <li>Ultimate($95) 같은 myPlan 요금제 가입, 번호이동 보상으로 <b>최대 $400 크레딧</b></li>
              <li>기기 할부금은 $0이지만 요금제가 비싸 MRC는 $95에서 크레딧만큼 빠진 수준.</li>
            </ul>
          </div>
        </div>
        <p className="glossary-footnote">(예전 BYOD+ add-a-line은 레거시)</p>
      </article>

      <article className="glossary-panel">
        <h3>Verizon 요금제 혜택 강한 순 (1회선 AutoPay)</h3>
        <ol className="glossary-plan-ranking">
          {PLAN_RANKING.map((plan) => (
            <li key={plan.name}>
              <span className="glossary-plan-rank">{plan.rank}</span>
              <strong>{plan.name}</strong>
              <span className="glossary-plan-price">{plan.price} · {plan.tier}</span>
              <small>{plan.note}</small>
            </li>
          ))}
        </ol>
        <p className="glossary-footnote">
          주의: 스펙 순위는 Simplicity &gt; Welcome인데 기기 프로모션 자격은 반대.
          Welcome은 myPlan이라 크레딧 대상이고, Simplicity는 사다리 밖이라 기기 크레딧이
          사실상 없음. Simplicity가 Welcome보다 싸면서 스펙은 더 좋지만,
          기기 프로모션은 Welcome 쪽이 열려 있음.
        </p>
      </article>

      <article className="glossary-panel">
        <h3>T-Mobile T-Mix · Picks</h3>
        <p className="glossary-body">
          T-Mix는 Go5G → Experience를 이은 현행 라인업. 프로모션 자격은 요금제 이름이 아니라
          <b> 월액 임계값($55 / $75 / $95)</b>으로 걸리고, 기기 할인은 요금제에 딸린
          <b> Picks(혜택 쿠폰)</b>를 소모함.
        </p>
        <div className="glossary-matrix-scroll">
          <table className="glossary-table">
            <thead><tr><th>요금제</th><th>월액</th><th>Picks</th><th>임계값으로 열리는 크레딧</th><th>비고</th></tr></thead>
            <tbody>
              <tr><td><strong>Loaded</strong></td><td>$95</td><td>3</td><td>$95+ 조건까지 전부 (최대 $1,200급)</td><td>프리미엄 무제한, 핫스팟 250GB</td></tr>
              <tr><td><strong>More</strong></td><td>$75</td><td>2</td><td>$75+ 조건까지 대부분</td><td>프리미엄 무제한, 핫스팟 60GB</td></tr>
              <tr><td><strong>Standard</strong></td><td>$55</td><td>1</td><td>$55+ 조건만</td><td>프리미엄 데이터 50GB, 영상 480p</td></tr>
              <tr><td><strong>Saver</strong></td><td>$45</td><td>0</td><td>거의 미적용</td><td>최대 2회선, BYOD 할인용</td></tr>
            </tbody>
          </table>
        </div>
        <p className="glossary-body">
          그 밖에 현행으로 파는 건 세그먼트 할인판(55세 이상·군인/재향군인·First Responder·대학생 —
          T-Mix 구조 그대로 가격만 할인)뿐이고, Experience Beyond/More, Go5G Next/Plus/Go5G,
          Essentials는 단종된 레거시라 기존 사용자만 남아 있음. 약관에 레거시 이름이 등장해도
          임계값만 넘으면 크레딧 자격이 열리는 경우가 많음.
        </p>
        <p className="glossary-body"><b>Picks — 뭘 고르는 건가.</b> 혜택마다 소모 개수가 다름.
          파트너 혜택은 분기마다(연 4회), T-Satellite 같은 자체 혜택은 언제든 교체 가능.</p>
        <div className="glossary-matrix-scroll">
          <table className="glossary-table">
            <thead><tr><th>소모</th><th>예시</th></tr></thead>
            <tbody>
              <tr><td>1 Pick</td><td>Netflix 광고형, Hulu 광고형, Apple TV, DoorDash DashPass, T-Satellite</td></tr>
              <tr><td>2 Picks</td><td>Apple Music, YouTube Premium, Xbox Game Pass Premium</td></tr>
              <tr><td>3 Picks</td><td>Netflix Standard(광고 없음), Xbox Game Pass Ultimate</td></tr>
              <tr><td>4 Picks</td><td>Netflix Premium, ESPN Unlimited</td></tr>
            </tbody>
          </table>
        </div>
        <p className="glossary-body">
          핵심은 <b>기기 할인 자체가 Picks를 묶는다</b>는 점. 약관의
          "Requires N Pick(s) for duration of finance agreement"가 그 뜻으로,
          할부 기간 내내 그만큼 다른 혜택에 못 씀.
        </p>
        <p className="glossary-body">
          <b>Galaxy S26 FE $600으로 보면</b> (2026-12-28 분석) — 조건은 new voice line + $55+/mo,
          trade-in·번호이동 불필요. 크레딧 $600(36개월)이 티어 무관 동일해서,
          티어 선택은 크레딧이 아니라 <b>남는 Picks</b>의 문제.
        </p>
        <div className="glossary-matrix-scroll">
          <table className="glossary-table">
            <thead><tr><th>요금제</th><th>MRC (요금제+기기 $2.78)</th><th>FE가 묶는 Picks</th><th>남는 Picks</th></tr></thead>
            <tbody>
              <tr><td>Loaded $95</td><td>$97.78</td><td>1</td><td>2</td></tr>
              <tr><td>More $75</td><td>$77.78</td><td>1</td><td>1</td></tr>
              <tr><td>Standard $55</td><td>$57.78</td><td>1</td><td><strong>0 — 유일한 Pick 소진</strong></td></tr>
              <tr><td>Saver $45</td><td>미적용</td><td>—</td><td>—</td></tr>
            </tbody>
          </table>
        </div>
        <p className="glossary-footnote">
          Standard가 MRC는 제일 싸지만 혜택 쿠폰이 전부 기기 할인에 묶이고, More부터는
          스트리밍 1개가 남음. Ultra급 $1,200 오퍼는 3 Picks를 요구해 Loaded 1회선이면
          혜택 전부가 기기 할인으로 감. AAL 여부는 공개 약관만으로 확정 불가:
          "new account" 제한 없이 "new voice line"으로만 적혀 있어 AAL 포함으로 보이나
          NEW/AAL 분리 표기는 없음.
        </p>
      </article>
    </section>
  );
}
