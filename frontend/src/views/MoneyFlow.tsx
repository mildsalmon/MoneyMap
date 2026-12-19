import { Link } from "react-router-dom";
import { useState } from "react";
import { api } from "../api";
import { fmtAbbrev, fmtDelta, fmtWon } from "../format";
import { statisticsToday } from "./statisticsQuery";
import { useQuery } from "./scenarios/useQuery";
import { ledger, sankey, type Report, type Stream } from "./moneyFlowModel";
import { CategoryTrendPanel, initialTrend } from "./CategoryTrendPanel";
import "./moneyFlow.css";

function ribbons(items: Stream[], scale: number, totalHeight: number, right: boolean) {
  const gap = items.length > 1 ? (300 - totalHeight) / (items.length - 1) : 0;
  let inner = (340 - totalHeight) / 2;
  let outer = items.length === 1 ? inner : 20;
  const bands = items.map(item => {
    const height = Number(item.value) * scale;
    const band = { ...item, inner, outer, height, label: outer + height / 2 };
    inner += height;
    outer += height + gap;
    return band;
  });
  // Spread close labels independently of the actual band thickness.
  for (let i = 1; i < bands.length; i++) bands[i].label = Math.max(bands[i].label, bands[i - 1].label + 42);
  bands[bands.length - 1].label = Math.min(320, bands[bands.length - 1].label);
  for (let i = bands.length - 2; i >= 0; i--) bands[i].label = Math.min(bands[i].label, bands[i + 1].label - 42);
  return <div className={right ? "mf-right" : "mf-left"}>
    <svg viewBox="0 0 500 340" preserveAspectRatio="none" aria-hidden="true">
      {bands.map(({ inner: b, outer: a, height: h, label, name, value, kind }, i) =>
        <g key={i} className={`mf-${kind}`}>
          <path opacity=".52" d={`M45 ${a} C270 ${a} 270 ${b} 500 ${b} v${h} C270 ${b+h} 270 ${a+h} 45 ${a+h} Z`}>
            <title>{name} {fmtWon(value)}</title>
          </path>
          <rect x="37" y={a} width="8" height={h} />
          <line x1="0" x2="37" y1={label} y2={a + h / 2} stroke="currentColor" vectorEffect="non-scaling-stroke" />
        </g>)}
    </svg>
    {bands.map(({ label, name, value }, i) =>
      <div key={i} className="mf-label" style={{ top: label }} title={name + " " + fmtWon(value)}>
        <b>{name}</b><span>{fmtAbbrev(Number(value))}</span>
      </div>)}
  </div>;
}

function Sankey({ report }: { report: Report }) {
  const { left, right, total } = sankey(report);
  if (!report.recorded) return <p>해당 기간에 거래 기록이 없습니다.</p>;
  if (!total) return <p>선택한 조건에 표시할 수입과 지출이 없습니다.</p>;
  const height = 300 - 18 * (Math.max(left.length, right.length) - 1);
  const scale = height / Number(total);
  const describe = (items: Stream[]) => items.map(i => i.name + " " + fmtWon(i.value)).join(", ");
  return <div className="mf-diagram" role="img" aria-label={`산키 도표. 왼쪽 ${describe(left)}. 오른쪽 ${describe(right)}`}>
    {ribbons(left, scale, height, false)}
    <div className="mf-center" style={{ height }} />
    {ribbons(right, scale, height, true)}
  </div>;
}

function Breakdown({ report }: { report: Report }) {
  const [income, setIncome] = useState(false);
  const items = income ? report.income : report.expense;
  const max = Math.max(1, ...items.map(item => Math.abs(Number(item.value))));
  return <section className="panel mf-list">
    <div className="mf-row"><h2>분류별 금액</h2>
      <div><button aria-pressed={income} onClick={() => setIncome(true)}>수입</button>
      <button aria-pressed={!income} onClick={() => setIncome(false)}>지출</button></div>
    </div>
    <div className="mf-scroll" key={String(income)}>
      {!items.length && <p>해당 분류 기록 없음</p>}
      {items.map(item => {
        const summary = <>
          <span className="mf-row"><b>{item.name}</b>{fmtWon(item.value)}</span>
          <i className={income ? "mf-income" : "mf-expense"} style={{ width: Math.abs(Number(item.value)) / max * 100 + "%" }} />
        </>;
        if (item.children.length === 1 && item.id === item.children[0].id) return <div key={item.id}>{summary}</div>;
        return <details key={item.id}><summary>{summary}</summary>
          {item.children.map(child => <div className="mf-row muted" key={child.id}><span>{child.name}</span>{fmtWon(child.value)}</div>)}
        </details>;
      })}
    </div>
  </section>;
}

const months = Array.from({ length: 12 }, (_, i) => String(i + 1).padStart(2, "0"));

function Trend({ rows, selected, choose }: {
  rows: { key: string; label: string; data: Report }[];
  selected: string;
  choose: (key: string) => void;
}) {
  const values = rows.flatMap(({ data }) => [Number(data.earned), Number(data.spent)]);
  const max = Math.max(1, ...values), min = Math.min(0, ...values);
  const y = (v: number) => (max - v) / (max - min) * 100;
  function bar(value: bigint, kind: string) {
    return <i className={kind} style={{ top: y(Math.max(0, Number(value))) + "%", height: Math.abs(y(Number(value)) - y(0)) + "%" }} />;
  }
  return <div className="mf-trend">
    {rows.map(({ key, label, data }) => {
      const info = label + (data.recorded ? ` 수입 ${fmtWon(data.earned)}, 지출 ${fmtWon(data.spent)}, 차액 ${fmtDelta(data.balance)}` : " 기록 없음");
      return <button key={key} title={info} aria-label={info} aria-pressed={selected === key} onClick={() => choose(key)}>
        <span className="mf-change">{data.recorded ? (data.balance > 0n ? "+" : "") + fmtAbbrev(Number(data.balance)) : "없음"}</span>
        <span className="mf-bars"><span className="mf-zero" style={{ top: y(0) + "%" }} />
          {bar(data.earned, "mf-income")}{bar(data.spent, "mf-expense")}
        </span>{label}
      </button>;
    })}
  </div>;
}

export function MoneyFlow({ gen }: { gen: number }) {
  const today = statisticsToday(), thisYear = today.slice(0, 4);
  const [trend, setTrend] = useState(initialTrend);
  const [year, setYear] = useState(thisYear);
  const [month, setMonth] = useState("");
  const [excludeTax, setExcludeTax] = useState(false);
  const [salaryOnly, setSalaryOnly] = useState(false);
  const query = useQuery(`money-flow:${gen}:${today}`, async signal => {
    const [accounts, txns] = await Promise.all([api.accounts(signal), api.transactions(1, signal, true)]);
    return ledger(accounts, txns, today);
  });
  if (query.error) return <div className="money-flow" role="alert">자금 흐름을 불러오지 못했습니다. <button onClick={query.reload}>다시 시도</button></div>;
  if (!query.data) return <p>자금 흐름을 불러오는 중…</p>;

  const { years, report } = query.data;
  // Keep an empty year selectable if its last transaction disappeared on refresh.
  const options = year && !years.includes(year) ? [year, ...years].sort().reverse() : years;
  const filters = { salaryOnly, excludeTax };
  const period = year + (month ? "-" + month : "");
  const periodLabel = year ? year + "년" + (month ? " " + Number(month) + "월" : "") : "전체 기간";
  const data = report(period, filters);
  const rows = year ? months.filter(m => year + "-" + m <= today).map(m => ({
    key: m, label: Number(m) + "월", data: report(year + "-" + m, filters),
  })) : [...years].reverse().map(y => ({ key: y, label: y + "년", data: report(y, filters) }));
  const expenseRatio = data.earned > 0n
    ? (Number(data.spent) / Number(data.earned)).toLocaleString("ko-KR", { style: "percent", maximumFractionDigits: 1 })
    : null;
  const chooseYear = (y: string) => { setYear(y); setMonth(""); };
  return <div className="money-flow">
    <header className="mf-row">
      <h1>자금 흐름</h1>
      <div className="mf-controls">
        <select aria-label="조회 연도" value={year} onChange={e => chooseYear(e.target.value)}>
          <option value="">전체 기간</option>{options.map(y => <option key={y} value={y}>{y}년</option>)}
        </select>
        <select aria-label="조회 월" disabled={!year} value={month} onChange={e => setMonth(e.target.value)}>
          <option value="">모든 달</option>{year && rows.map(row => <option key={row.key} value={row.key}>{row.label}</option>)}
        </select>
        <label><input type="checkbox" checked={excludeTax} onChange={e => setExcludeTax(e.target.checked)} />세금 제외</label>
        <label><input type="checkbox" checked={salaryOnly} onChange={e => setSalaryOnly(e.target.checked)} />급여만 보기</label>
        <button onClick={() => { chooseYear(thisYear); setExcludeTax(false); setSalaryOnly(false); setTrend(initialTrend); }}>초기화</button>
        <button onClick={query.reload}>새로고침</button>
      </div>
    </header>
    {month && <Link className="start-link" to={"/money-flow/calendar?month=" + period}>이 달의 전체 지출 달력 →</Link>}
    <section className="mf-cards" aria-label="기간 합계" aria-live="polite">
      <div>{salaryOnly ? "급여" : "수입"}<strong>{data.recorded ? fmtWon(data.earned) : "—"}</strong></div>
      <div>{excludeTax ? "세금 제외 지출" : "순지출"}<strong>{data.recorded ? fmtWon(data.spent) : "—"}</strong></div>
      <div>{data.balance < 0n ? "부족액" : "남은 금액"}<strong>{data.recorded ? fmtWon(data.balance < 0n ? -data.balance : data.balance) : "—"}</strong></div>
    </section>
    <div className="mf-grid">
      <section className="panel mf-chart">
        <div className="mf-row"><h2>{periodLabel} 자금 흐름</h2><span className="muted">원화 · {today} 기준</span></div>
        <Sankey report={data} />
        {expenseRatio && <p>수입 대비 순지출 <b>{expenseRatio}</b></p>}
        <p className="muted">왼쪽은 수입과 부족액, 오른쪽은 지출과 남은 금액입니다. 음수 분류는 반대쪽에 차감으로 표시합니다.</p>
        {data.excluded > 0 && <p>원화로 확인할 수 없는 거래 {data.excluded}건 제외</p>}
      </section>
      <Breakdown report={data} />
      <section className="panel mf-history">
        <CategoryTrendPanel gen={gen} state={trend} update={change => setTrend(previous => ({ ...previous, ...change }))}
          data={query.data} filters={filters} today={today}
          end={month ? period : !year || year === thisYear ? today.slice(0, 7) : year + "-12"}>
          <div className="mf-row"><h2>{year ? year + "년 월별" : "연도별"} 수지</h2>
            <span><i className="mf-income" />수입　<i className="mf-expense" />지출</span>
          </div>
          <Trend rows={rows} selected={month} choose={key => year ? setMonth(key === month ? "" : key) : chooseYear(key)} />
          <p className="muted">막대 위 숫자는 차액입니다. 막대를 선택하면 해당 기간의 흐름을 볼 수 있습니다. 현재 달은 오늘까지 집계합니다.</p>
        </CategoryTrendPanel>
      </section>
    </div>
    <details><summary>집계 기준</summary>
      실제 장부의 현재 계정 분류를 따릅니다. 보관 계정은 포함하고 이체·카드대금 상환·개시잔액·환전·시스템 계정 거래는 제외합니다.
      남은 금액은 수입에서 순지출을 뺀 차액으로, 실제 저축·투자처를 나타내지 않습니다.
      필터는 이름이 ‘세금’ 또는 ‘급여’인 최상위 계정과 그 하위 계정에 적용됩니다.
    </details>
  </div>;
}
