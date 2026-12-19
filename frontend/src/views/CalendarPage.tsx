import { MonthSteps } from "./MonthSteps";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { queryMonth } from "../format";
import { api } from "../api";
import { ExpenseCalendar } from "./ExpenseCalendar";
import { statisticsToday } from "./statisticsQuery";
import { ledger } from "./moneyFlowModel";
import { useQuery } from "./scenarios/useQuery";

export function CalendarPage({ gen }: { gen: number }) {
  const today = statisticsToday();
  const [params, setParams] = useSearchParams();
  const month = params.get("month") ?? today.slice(0, 7);
  const [week, setWeek] = useState<"sun" | "mon">("sun");
  const category = params.get("category") ?? "";
  const valid = queryMonth(month, "") === month && !!month && month <= today.slice(0, 7);
  const query = useQuery(`calendar:${month}:${today}:${gen}`, async signal => {
    if (!valid) return null;
    const [accounts, transactions] = await Promise.all([api.accounts(signal), api.transactions(1, signal, true, month)]);
    return ledger(accounts, transactions, today);
  });
  const report = query.data?.report(month, { salaryOnly: false, excludeTax: false });
  const selected = report?.expense.find(row => String(row.id) === category);
  const missing = !!category && !selected;
  const ids = selected ? [selected.id] : report?.expense.map(row => row.id) ?? [];
  return <section className="money-flow">
    <h1>지출 달력</h1>
    <div className="mf-controls">
      <label>조회 월<input type="month" min="0001-01" max={today.slice(0, 7)} value={month}
        onChange={event => { setParams({ month: event.target.value }, { replace: true }); }} /></label>
      <MonthSteps month={month} max={today.slice(0, 7)} choose={value => setParams({ month: value }, { replace: true })} />
      <label>지출 분류<select value={category} onChange={event => setParams({ month, category: event.target.value }, { replace: true })}>
        <option value="">모두 선택</option>
        {missing && <option value={category} disabled>선택한 분류</option>}
        {report?.expense.map(row => <option key={row.id} value={row.id}>{row.name}</option>)}
      </select></label>
      <Link className="btn secondary" to="/money-flow">자금 흐름 보기</Link>
    </div>
    {query.error ? <p role="alert">{query.error} <button onClick={query.reload}>다시 조회</button></p>
      : !valid ? <p>이번 달 또는 이전 달을 선택하세요.</p>
      : !report ? <p role="status">지출을 확인하고 있어요.</p>
      : missing ? <p>선택한 분류에 지출이 없습니다. 다른 분류를 보려면 ‘모두 선택’을 눌러 주세요.</p>
      : !ids.length ? <p>이 달에는 기록된 원화 지출이 없어요. <Link to="/transactions/new">지출 기록하기</Link></p>
      : <ExpenseCalendar month={month} ids={ids} subtree total={selected?.value ?? report.spent}
          gen={gen} weekStart={week} changeWeek={setWeek} focusOnOpen={false} />}
  </section>;
}
