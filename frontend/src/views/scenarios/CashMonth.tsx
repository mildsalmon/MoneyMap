import { MonthSteps } from "../MonthSteps";
import { statisticsToday } from "../statisticsQuery";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { loadCashMonth, type Notice, type Summary } from "../../api/cashMonth";
import { fmtWon } from "../../format";
import { useQuery } from "./useQuery";
import { Payoff } from "./Payoff";
import "./cash-month.css";

const won = (value: string | null) => value === null ? "—" : fmtWon(BigInt(value));

function Totals({ label, name, opening, summary }: { label: string; name: string; opening: string | null; summary: Summary }) {
  const day = summary.first_shortage_date;
  return <article>
    <h2>{label} · {name}</h2>
    <dl>
      <div><dt>월초 잔액</dt><dd>{won(opening)}</dd></div>
      <div><dt>월말 잔액</dt><dd>{won(summary.closing_balance)}</dd></div>
      <div><dt>최대 부족액</dt><dd>{won(summary.maximum_shortage)}</dd></div>
    </dl>
    {day ? <button className="btn danger" aria-label={`${label} 첫 부족일 ${day}`}
      onClick={() => document.getElementById(`cash-${day}`)?.focus()}>첫 부족일 {day}</button>
      : <span>첫 부족일 없음</span>}
  </article>;
}

function Notices({ label, rows }: { label: string; rows: Notice[] }) {
  if (!rows.length) return null;
  return <section className="cash-notice">
    <h2>{label} · 잔액에 미반영</h2>
    {rows.map(row => <div key={row.id}>
      <Link to={`/rules/commitments?month=${row.due_date.slice(0, 7)}`}>
        {row.settlement_date ?? `납부일 ${row.due_date}`} · {row.title}
      </Link> {won(row.amount)}
    </div>)}
  </section>;
}

function Remaining({ date, rows }: { date: string; rows: Notice[] }) {
  const label = `${date} 남은 일정`;
  if (!rows.length) return <Link aria-label={label} to={`/rules/commitments?month=${date.slice(0, 7)}`}>일정</Link>;
  return <details>
    <summary aria-label={label}>일정 {rows.length}건</summary>
    {rows.map(row => <Link key={row.id} to={`/rules/commitments?month=${row.due_date.slice(0, 7)}`}>
      {row.title} · {won(row.amount)} · 마감 {row.due_date}
    </Link>)}
  </details>;
}

export function CashMonth({ gen }: { gen: number }) {
  const { id } = useParams();
  const [params, setParams] = useSearchParams();
  const actual = Number(id) === 1;
  const payoff = params.get("payoff") === "1";
  const today = statisticsToday();
  const month = params.get("month") ?? today.slice(0, 7);
  const asOf = params.get("as_of_date") ?? today;
  const selected = [...new Set(params.getAll("account_ids").map(value => /^\d+$/.test(value) ? String(Number(value)) : value))];
  function filters(nextMonth: string, nextDate: string, ids: string[]) {
    const query = new URLSearchParams({ month: nextMonth, as_of_date: nextDate });
    for (const account of ids) query.append("account_ids", account);
    if (payoff) query.set("payoff", "1");
    return query;
  }
  const criteria = filters(month, asOf, selected);
  criteria.delete("payoff");
  // The payoff form needs the accounts at the close. Its return month must
  // not unmount the form, invalidate the chosen sources or refetch the loan.
  const report = new URLSearchParams(criteria);
  if (payoff) report.set("month", asOf.slice(0, 7));
  const comparison = new URLSearchParams(params);
  comparison.delete("month");
  const query = useQuery(`cash:${id}:${report}:${gen}`, signal => loadCashMonth(Number(id), report, signal));
  const data = query.data;
  return <section className="cash-month">
    {actual ? <Link to="/">홈으로 돌아가기</Link> : <Link to={`/scenarios/${id}`}>시나리오 개요</Link>}
    <h1>월간 현금표</h1>
    <Link to={`?${criteria}${payoff ? "" : "&payoff=1"}`}>{payoff ? "월간 현금표로 돌아가기" : "추가 상환 비교"}</Link>
    <div className="cash-filters">
      <label>조회 월<input type="month" value={month} onChange={event => {
        const next = new URLSearchParams(payoff ? params : criteria);
        next.set("month", event.target.value);
        setParams(next, { replace: true });
      }} /></label>
      {!payoff && <MonthSteps month={month} choose={value => setParams(filters(value, asOf, selected), { replace: true })} />}
      <label>마감 기준일<input type="date" value={asOf} onChange={event =>
        setParams(filters(month, event.target.value, selected), { replace: true })} /></label>
    </div>
    {query.error ? <div role="alert">{query.error} <button className="btn" onClick={query.reload}>다시 조회</button>
      <button className="btn secondary" onClick={() => setParams({}, { replace: true })}>조건 초기화</button></div>
      : !data ? <p role="status">현금표를 불러오는 중…</p> : <>
        <fieldset><legend>현금 계정 · 사용 중인 원화 자산</legend>
          {data.accounts.length > 1 && <button className="btn secondary"
            onClick={() => setParams(filters(month, asOf, data.accounts.map(a => String(a.id))), { replace: true })}>모든 통장 합산</button>}
          {data.accounts.map(account => {
            const key = String(account.id);
            const active = selected.includes(key);
            return <button key={key} className="btn secondary" aria-pressed={active}
              onClick={() => setParams(filters(month, asOf, active ? selected.filter(value => value !== key) : [...selected, key]),
                { replace: true })}>{account.path}</button>;
          })}
          {!data.accounts.length && <Link to="/accounts">계정 설정</Link>}
        </fieldset>
        {!data.baseline || !data.scenario ? <p>현금 계정을 선택하세요.</p> : payoff ?
          <Payoff key={`${id}:${comparison}:${gen}`} sid={Number(id)} criteria={criteria} scenario={data.scenario_name} /> : <>
          <p>월초 잔액은 전월 말 마감액입니다. 기준일 이후에는 예상 잔액을 이월합니다. 부족은 일 마감 잔액으로 판단합니다.</p>
          <div className="cash-totals">
            <Totals label={actual ? "잔액 전망" : "기준안"} name={data.baseline_name} opening={data.opening_balance} summary={data.baseline} />
            {!actual && <Totals label="비교안" name={data.scenario_name} opening={data.scenario_opening_balance} summary={data.scenario} />}
          </div>
          {data.warnings.length > 0 && <section className="cash-notice">
            <h2>확인이 필요한 일정</h2>
            {data.warnings.map((warning, index) => <p key={index}>{warning}</p>)}
          </section>}
          <Notices label="지난 미결제" rows={data.overdue_unsettled} />
          <Notices label="결제일 미정" rows={data.unscheduled_settlement} />
          <Notices label="출금 계정 미정" rows={data.unassigned} />
          <div className="table-scroll">
            <table className="ledger">
              <caption>기준일까지는 실제 거래를 반영합니다. 당일 미결제는 확정·예정·가정의 합계로, 예상 마감에 한 번만 반영합니다.</caption>
              <thead><tr>{["날짜", "실제 증감", "실제 마감", "당일 미결제", "확정 일정", "기존 예정", ...(actual ? ["예상 마감"] : ["추가 가정", "기준안 마감", "비교안 마감"])].map(label => <th key={label}>{label}</th>)}</tr></thead>
              <tbody>{data.days.map(day => <tr key={day.date}>
                <th scope="row">{day.date}
                  <div><Link id={`cash-${day.date}`} aria-label={`${day.date} 실제 거래`} to={`/transactions?start=${day.date}&end=${day.date}`}>거래</Link>
                    <Remaining date={day.date} rows={data.scheduled.filter(row => row.settlement_date === day.date)} /></div>
                </th>
                <td>{won(day.date <= asOf ? day.actual : null)}</td><td>{won(day.actual_close)}</td>
                <td>{won(day.today_unsettled)}</td>
                <td>{won(day.date >= asOf ? day.confirmed : null)}</td>
                <td>{won(day.date >= asOf ? day.forecast : null)}</td>
                {!actual && <td>{won(day.date >= asOf ? day.assumptions : null)}</td>}
                <td className={BigInt(day.baseline_balance) < 0 ? "negative" : ""}>{won(day.baseline_balance)}</td>
                {!actual && <td className={BigInt(day.balance) < 0 ? "negative" : ""}>{won(day.balance)}</td>}
              </tr>)}</tbody>
            </table>
          </div>
        </>}
      </>}
  </section>;
}
