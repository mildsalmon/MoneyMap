import { useState } from "react";
import { Link } from "react-router-dom";
import { req } from "../../api/core";
import { fmtDelta, fmtWon } from "../../format";
import { useQuery } from "./useQuery";
import "./compound.css";

type Plan = {
  start: string; annual: string; frequency: string; timing: string; rebalance: boolean;
  assets: { rate: string; weight: string }[];
};
type Result = { principal: string; balance: string; gain: string };
type Year = { year: number; a: Result; b: Result };
const example: Plan = {
  start: "0", annual: "100", frequency: "year", timing: "begin", rebalance: true,
  assets: [{ weight: "50", rate: "0" }, { weight: "50", rate: "20" }],
};

function Editor({ name, plan, update }: {
  name: string; plan: Plan; update: (p: Partial<Plan>) => void;
}) {
  const { assets } = plan;
  const monthly = plan.frequency === "month";
  const edit = (index: number, field: "rate" | "weight", value: string) =>
    update({ assets: assets.map((a, i) => i === index ? { ...a, [field]: value } : a) });
  return <fieldset className="panel">
    <legend>{name}</legend>
    <div className="cp-pair">
      <label className="field">시작액 (원)<input inputMode="numeric" value={plan.start} onChange={e => update({ start: e.target.value })} /></label>
      <label className="field">연간 납입액 (원)<input inputMode="numeric" value={plan.annual} onChange={e => update({ annual: e.target.value })} /></label>
      <label className="field">납입 주기<select value={plan.frequency} onChange={e => update({ frequency: e.target.value })}>
        <option value="year">연 1회</option><option value="month">매월 분할</option>
      </select></label>
      <label className="field">납입 시점<select value={plan.timing} onChange={e => update({ timing: e.target.value })}>
        <option value="begin">{monthly ? "월초" : "연초"}</option><option value="end">{monthly ? "월말" : "연말"}</option>
      </select></label>
    </div>
    <label className="cp-check"><input type="checkbox" checked={plan.rebalance}
      onChange={e => update({ rebalance: e.target.checked })} />매년 초 재조정</label>
    {assets.map((asset, i) => <div key={i} className="cp-pair">
      <label className="field">자산 {i + 1} 비중 (%)<input inputMode="decimal" value={asset.weight}
        onChange={e => edit(i, "weight", e.target.value)} /></label>
      <label className="field">연이율 (%)<input aria-label={`자산 ${i + 1} 연이율 (%)`} value={asset.rate}
        onChange={e => edit(i, "rate", e.target.value)} /></label>
    </div>)}
    <div className="scenario-controls">
      <button type="button" className="btn secondary" disabled={assets.length >= 20}
        onClick={() => update({ assets: [...assets, { weight: "0", rate: "0" }] })}>자산 추가</button>
      <button type="button" className="btn secondary" disabled={assets.length === 1}
        onClick={() => update({ assets: assets.slice(0, -1) })}>마지막 자산 삭제</button>
    </div>
  </fieldset>;
}

function validation(plan: Plan) {
  if (![plan.start, plan.annual].every(v => /^\d{1,19}$/.test(v))) return "금액은 19자리 이내의 0 이상 정수로 입력하세요.";
  if (!plan.assets.every(a => /^\d{1,4}(\.\d{1,8})?$/.test(a.weight) && /^-?\d{1,4}(\.\d{1,8})?$/.test(a.rate)
    && Number(a.rate) >= -100)) return "비중은 0%, 연이율은 −100% 이상으로 입력하세요. 소수점 아래 8자리까지 가능합니다.";
  const sum = plan.assets.reduce((total, a) => {
    const [whole, fraction = ""] = a.weight.split(".");
    return total + BigInt(whole + fraction.padEnd(8, "0"));
  }, 0n);
  return sum === 10000000000n ? "" : "비중의 합계가 100%가 되도록 조정하세요.";
}

function Results({ body }: { body: string }) {
  const query = useQuery(body, signal => req<Year[]>("/compound-preview", { method: "POST", body, signal }));
  if (query.error) return <p role="alert">비교 결과를 가져오지 못했습니다. <button onClick={query.reload}>다시 시도</button></p>;
  if (!query.data) return <p role="status">계산 중…</p>;
  const last = query.data.at(-1)!;
  return <section className="panel">
    <h2>{last.year}년 뒤 잔액 차이 (A − B) {fmtDelta(BigInt(last.a.balance) - BigInt(last.b.balance))}</h2>
    <div className="table-scroll" tabIndex={0} role="region" aria-label="연도별 비교표">
      <table className="ledger" aria-label="연도별 비교">
        <thead><tr><th>기간</th>{["A", "B"].flatMap(key => ["원금", "잔액", "증가분"].map(label =>
          <th className="num" key={key + label}>{key} {label}</th>))}</tr></thead>
        <tbody>{query.data.map(row => <tr key={row.year}><th scope="row">{row.year}년</th>
          {[row.a, row.b].flatMap((r, i) => [
            <td className="num" key={i + "p"}>{fmtWon(BigInt(r.principal))}</td>,
            <td className="num" key={i + "b"}>{fmtWon(BigInt(r.balance))}</td>,
            <td className="num" key={i + "g"}>{fmtDelta(BigInt(r.gain))}</td>,
          ])}
        </tr>)}</tbody>
      </table>
    </div>
  </section>;
}

export function Compound() {
  const [plans, setPlans] = useState({ a: example, b: { ...example, timing: "end" } });
  const [monthly, setMonthly] = useState("");
  const [open, setOpen] = useState(false);
  const annual = /^[1-9][0-9]{0,18}$/.test(monthly) ? BigInt(monthly) * 12n : null;
  const [years, setYears] = useState("2");
  const [body, setBody] = useState("");
  const [error, setError] = useState("");
  function resetResult() { setBody(""); setError(""); }
  return <section className="compound">
    <div className="scenario-heading"><h1>장기 복리 비교</h1><Link to="/scenarios">시나리오 목록</Link></div>
    <p>예시 금액과 수익률을 바꿔 두 가정을 비교하세요. 거래와 시나리오에는 저장되지 않습니다.</p>
    <button type="button" className="btn secondary" aria-expanded={open} onClick={() => setOpen(!open)}>매달 저축액으로 계산</button>
    {open && <div className="start-actions">
      <label className="field">매달 모을 금액<input inputMode="numeric" placeholder="100000" value={monthly} onChange={e => setMonthly(e.target.value)} /></label>
      {annual !== null && String(annual).length <= 19 ? <span>1년 납입액 {fmtWon(annual)}</span> :
        monthly && <span role="alert">연간 19자리 이내가 되도록 양의 정수를 입력하세요.</span>}
      <button type="button" className="btn primary" disabled={!annual || String(annual).length > 19} onClick={() => {
        const patch = { annual: String(annual), frequency: "month" };
        setPlans({ a: { ...plans.a, ...patch }, b: { ...plans.b, ...patch } });
        resetResult();
        setOpen(false);
      }}>두 가정에 적용</button>
    </div>}
    <form onSubmit={event => {
      event.preventDefault();
      if (!/^([1-9]\d?|100)$/.test(years)) return setError("기간은 1~100년 사이의 정수로 입력하세요.");
      for (const key of ["a", "b"] as const) {
        const message = validation(plans[key]);
        if (message) return setError(`가정 ${key.toUpperCase()} · ${message}`);
      }
      setBody(JSON.stringify({ years: Number(years), ...plans }));
    }}>
      <div className="cp-plans">
        {(["a", "b"] as const).map(key => <Editor key={key} name={`가정 ${key.toUpperCase()}`} plan={plans[key]}
          update={patch => { resetResult(); setPlans({ ...plans, [key]: { ...plans[key], ...patch } }); }} />)}
      </div>
      <p className="muted">납입액은 지정한 비중으로 나눕니다. 매년 초 재조정을 선택하면 기존 잔액도 같은 비중으로 맞춥니다.
        월납입은 연간 납입액을 12회로 나누고, 남은 기간에 맞춰 연이율을 복리로 적용합니다. 표시 금액만 원 단위로 반올림합니다.</p>
      <div className="scenario-controls">
        <label className="field">기간 (년)<input inputMode="numeric" value={years} onChange={e => { resetResult(); setYears(e.target.value); }} /></label>
        <button className="btn primary">비교하기</button>
      </div>
      {error && <p role="alert">{error}</p>}
    </form>
    {body && <Results body={body} />}
  </section>;
}
