import { parseWon, shortDay, SpendingPreview } from "./SpendingPreview";
import { useState } from "react";
import { Link } from "react-router-dom";
import { loadCashMonth } from "../api/cashMonth";
import { fmtDelta, fmtWon } from "../format";
import { useQuery } from "./scenarios/useQuery";

type Report = Awaited<ReturnType<typeof loadCashMonth>>;
function CashSummary({ report, query, input, setInput }: {
  report: Report; query: string; input: string; setInput: (value: string) => void;
}) {
  const floor = parseWon(input);
  const days = report.days.filter(day => day.date >= report.as_of_date);
  const today = days[0];
  if (today?.actual_close == null || !report.baseline) return <p>오늘 잔액을 확인할 수 없어요.</p>;
  const first = floor === null ? null : days.find(day => BigInt(day.baseline_balance) < floor);
  const changes = days.filter(day => BigInt(day.confirmed) + BigInt(day.forecast) !== 0n);
  const excluded = report.unassigned.length + report.overdue_unsettled.length + report.unscheduled_settlement.length;
  return <>
    <div className="cash-summary">
      <div>
        <p>오늘 실제 잔액</p>
        <strong>{fmtWon(BigInt(today.actual_close))}</strong>
        <label>최소 잔액 (원)
          <input inputMode="numeric" maxLength={30} value={input} onChange={event => setInput(event.target.value)} />
        </label>
        <p aria-live="polite">{floor === null ? "0 이상의 정수를 입력하세요." : first
          ? <b className="cash-risk">{shortDay(first.date)} 첫 기준 미달 · {fmtWon(floor - BigInt(first.baseline_balance))} 부족</b>
          : "월말까지 기준 미달 없음"}</p>
      </div>
      <div>
        <h3>다가오는 입출금</h3>
        {changes.length ? changes.slice(0, 3).map(day => <div className="cash-change" key={day.date}>
          <span>{shortDay(day.date)}</span>
          <span>{fmtDelta(BigInt(day.confirmed) + BigInt(day.forecast))}</span>
          <b>{fmtWon(BigInt(day.baseline_balance))}</b>
        </div>) : <p>월말까지 예정된 잔액 변화가 없어요.</p>}
        <div className="cash-end">월말 예상 잔액 <strong>{fmtWon(BigInt(report.baseline.closing_balance))}</strong></div>
        <p>오늘 미결제분부터 일별 순증감과 마감 잔액을 표시해요.</p>
      </div>
    </div>
    <SpendingPreview days={days} floor={floor} />
    <div className="cash-more">
      <Link to={"/scenarios/1/cash-month?" + query}>일별 잔액 보기</Link>
      <Link to={"/rules/commitments?month=" + report.month}>납부 일정 관리</Link>
      {!!(excluded || report.warnings.length) && <b className="cash-risk">미반영 일정 {excluded}건 · 확인 필요 {report.warnings.length}건</b>}
    </div>
  </>;
}

export function HomeCash({ gen, today }: { gen: number; today: string }) {
  const [selected, setSelected] = useState("");
  const [limits, setLimits] = useState<Record<string, string>>({});
  const params = new URLSearchParams({ month: today.slice(0, 7), as_of_date: today });
  const accounts = useQuery(`cash-accounts:${today}:${gen}`, async signal =>
    (await loadCashMonth(1, params, signal)).accounts);
  const account = selected || String(accounts.data?.[0]?.id ?? "");
  return <section className="home-cash" aria-label="통장 잔액 전망">
    <div className="cash-heading">
      <h2>통장 잔액 전망</h2>
      {accounts.data && !!account && <select aria-label="전망 통장" value={account} onChange={event => setSelected(event.target.value)}>
        {accounts.data.map(row => <option key={row.id} value={row.id}>{row.path}</option>)}
      </select>}
    </div>
    {accounts.error ? <p>통장을 불러오지 못했어요. <button className="btn secondary" onClick={accounts.reload}>다시 조회</button></p>
      : !accounts.data ? <p>통장을 확인하고 있어요.</p>
      : !account ? <Link to="/accounts">원화 자산 계정을 등록해 잔액 확인하기</Link>
      : <AccountForecast gen={gen} today={today} account={account} input={limits[account] ?? "0"}
          setInput={value => setLimits(prev => ({ ...prev, [account]: value }))} />}
  </section>;
}

function AccountForecast({ gen, today, account, input, setInput }: {
  gen: number; today: string; account: string; input: string; setInput: (value: string) => void;
}) {
  const params = new URLSearchParams({ month: today.slice(0, 7), as_of_date: today, account_ids: account });
  const report = useQuery(`home-cash:${params}:${gen}`, signal => loadCashMonth(1, params, signal));
  if (report.error) return <p>잔액을 불러오지 못했어요. <button className="btn secondary" onClick={report.reload}>다시 조회</button></p>;
  if (!report.data) return <p>잔액을 확인하고 있어요.</p>;
  return <CashSummary report={report.data} query={params.toString()} input={input} setInput={setInput} />;
}
