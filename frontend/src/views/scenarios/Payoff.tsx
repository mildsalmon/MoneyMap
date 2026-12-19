import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { loadLoans } from "../../api/loans";
import { loadPayoff, type Comparison, type Plan, type Review } from "../../api/payoff";
import { fmtWon } from "../../format";
import { useQuery } from "./useQuery";

const won = (amount: string) => fmtWon(BigInt(amount));

function Totals({ title, plan }: { title: string; plan: Plan }) {
  return <article>
    <h2>{title}</h2>
    <dl>
      <div><dt>납부 이자</dt><dd>{won(plan.interest)}</dd></div>
      <div><dt>남은 원금</dt><dd>{won(plan.remaining)}</dd></div>
      <div><dt>마지막 날 현금</dt><dd>{won(plan.closing_balance)}</dd></div>
      <div><dt>최대 부족액</dt><dd>{won(plan.maximum_shortage)}</dd></div>
    </dl>
    <strong className={plan.first_shortage_date ? "shortage" : ""}>첫 부족일 {plan.first_shortage_date ?? "없음"}</strong>
  </article>;
}

function Results({ data }: { data: Comparison }) {
  return <>
    <p>기준일 실제 마감 {won(data.actual_close)} · 계약 원금 {won(data.opening_principal)}</p>
    <p>적용 금리 · {data.rates.map(r => `${r.effective_date}부터 연 ${r.annual_rate}%`).join(" → ")}</p>
    {data.warnings.map((message, index) => <p key={index} className="cash-notice">{message}</p>)}
    <h2>절약 이자 {won(data.saved_interest)}</h2>
    <div className="cash-totals">
      <Totals title="기준안 · 정기 상환" plan={data.baseline} />
      <Totals title="상환안 · 추가 상환" plan={data.payoff} />
    </div>
    <div className="table-scroll"><table className="ledger">
      <caption>회차별 정기 원금과 이자</caption>
      <thead><tr>{["납부일", "기준 원금", "상환안 원금", "기준 이자", "상환안 이자", "절약액", "대체한 출처"].map(label =>
        <th key={label}>{label}</th>)}</tr></thead>
      <tbody>{data.periods.map(row => <tr key={row.date}>
        <th scope="row">{row.date}</th>
        <td>{won(row.baseline_principal)}</td><td>{won(row.payoff_principal)}</td>
        <td>{won(row.baseline_interest)}</td><td>{won(row.payoff_interest)}</td>
        <td>{won(row.saved)}</td><td>{row.source_key ?? "신규 가정"}</td>
      </tr>)}</tbody>
    </table></div>
    <div className="table-scroll"><table className="ledger">
      <caption>일별 예상 마감 · 기준일 미결제와 추가 상환 포함</caption>
      <thead><tr><th>날짜</th><th>기준안</th><th>상환안</th></tr></thead>
      <tbody>{data.days.map(day => <tr key={day.date}>
        <th scope="row">{day.date}</th>
        <td className={BigInt(day.baseline) < 0 ? "negative" : ""}>{won(day.baseline)}</td>
        <td className={BigInt(day.payoff) < 0 ? "negative" : ""}>{won(day.payoff)}</td>
      </tr>)}</tbody>
    </table></div>
  </>;
}

function Sources({ review }: { review: Review }) {
  const [params, setParams] = useSearchParams();
  const [chosen, setChosen] = useState(() => review.candidates.filter(row => row.required).map(row => row.source_key));
  return <fieldset>
    <legend>기존 회차 확인</legend>
    <p>이 계약의 원리금으로 대체할 일정만 납부일마다 한 건 선택하세요. 선택하지 않은 지출은 두 안에 그대로 남습니다.</p>
    {review.candidates.map(row => {
      const key = row.source_key;
      const active = chosen.includes(key);
      return <button key={key} className="btn secondary" aria-pressed={active} disabled={row.required}
        onClick={() => setChosen(active ? chosen.filter(value => value !== key) : [...chosen, key])}>
        {row.date} · {row.title} · {won(row.amount)} · {key}{row.required && " · 연결된 미납분"}
      </button>;
    })}
    <button className="btn primary" onClick={() => {
      const next = new URLSearchParams(params);
      next.set("review", review.token);
      for (const key of chosen) next.append("replace", key);
      setParams(next, { replace: true });
    }}>선택 반영</button>
  </fieldset>;
}

function Preview({ sid }: { sid: number }) {
  const [params] = useSearchParams();
  const comparison = new URLSearchParams(params);
  comparison.delete("month");
  const query = useQuery(`payoff:${sid}:${comparison}`, signal => loadPayoff(sid, comparison, signal));
  if (query.error) return <p role="alert">{query.error} <button className="btn" onClick={query.reload}>다시 조회</button></p>;
  if (!query.data) return <p role="status">비교하는 중…</p>;
  return "candidates" in query.data ? <Sources review={query.data} /> : <Results data={query.data} />;
}

export function Payoff({ sid, criteria, scenario }: { sid: number; criteria: URLSearchParams; scenario: string }) {
  const [params, setParams] = useSearchParams();
  const [dirty, setDirty] = useState(false);
  const [attempt, setAttempt] = useState(0);
  const start = criteria.get("as_of_date")!;
  const loans = useQuery(`loans:${start}`, signal => loadLoans(start, false, signal));
  const value = (name: string, fallback = "") => params.get(name) ?? fallback;
  return <section className="payoff" aria-label="추가 상환 비교">
    <h2>추가 상환 비교 · {scenario}</h2>
    <p>선택한 계정에서 상환한다고 가정합니다. 실제 기장과 수수료 추정은 하지 않습니다. 입력 조건은 재조회용 주소에 포함됩니다. 조회 월은 돌아갈 현금표의 월입니다.</p>
    {loans.error ? <p role="alert">{loans.error} <button className="btn" onClick={loans.reload}>계약 다시 조회</button></p>
      : !loans.data ? <p>계약 조회 중…</p> : !loans.data.loans.length ? <p>잔액 대사에서 대출 계약을 먼저 등록하세요. <Link to="/accounts/reconciliation/loans">첫 계약 등록하기</Link></p> : <>
        <form className="cash-filters" onChange={() => setDirty(true)} onSubmit={event => {
          event.preventDefault();
          const next = new URLSearchParams(criteria);
          next.set("payoff", "1");
          new FormData(event.currentTarget).forEach((entry, name) => next.set(name, String(entry)));
          setDirty(false);
          setAttempt(n => n + 1);
          setParams(next, { replace: true });
        }}>
          <label>대출 계약<select required name="loan_id" defaultValue={value("loan_id")}>
            <option value="">계약 선택</option>
            {loans.data.loans.map(loan => <option key={loan.id} value={loan.id}>
              #{loan.id} · {loan.name}
            </option>)}
          </select></label>
          <label>정기 원금 (원)<input required name="regular" inputMode="numeric" pattern="[0-9]+" defaultValue={value("regular")} /></label>
          <label>첫 납부일<input required type="date" name="first_due" defaultValue={value("first_due")} /></label>
          <label>추가 상환일<input required type="date" name="extra_date" min={start} defaultValue={value("extra_date", start)} /></label>
          <label>추가 원금 (원)<input required name="extra" inputMode="numeric" pattern="[0-9]+" defaultValue={value("extra")} /></label>
          <label>비교 종료일<input required type="date" min={start} name="through" defaultValue={value("through")} /></label>
          <label>계산 방식<select name="basis" defaultValue={value("basis", "actual")}>
            <option value="actual">ACT/365</option><option value="monthly">월할</option>
          </select></label>
          <label>상환 방식<select name="strategy" defaultValue={value("strategy", "shorten")}>
            <option value="shorten">기간 단축</option><option value="reduce">회차액 축소</option>
          </select></label>
          <button className="btn primary">비교하기</button>
        </form>
        <p>{start}부터 종료일까지의 납부액을 비교합니다. 매월 첫 납부일과 같은 날(말일이면 계속 말일)에 정기 원금을 먼저 갚습니다. 당일 납부나 선납은 원금과 이자를 적은 명세가 필요합니다. 0원은 이자만 냅니다.</p>
        <p>기준일부터 납부일 전날까지 계약 금리를 적용합니다. 기간 안에 납부일이 없는 이자는 제외합니다. 월할은 연이율의 1/12을 회차 일수로 나눕니다. 추가 상환일부터 원금을 줄이고 회차마다 원 미만을 버립니다. 회차액 축소는 남은 원금을 남은 횟수로 나눕니다.</p>
        {!dirty && params.has("loan_id") && <Preview key={attempt} sid={sid} />}
      </>}
  </section>;
}
