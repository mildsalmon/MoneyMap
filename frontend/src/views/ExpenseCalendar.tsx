import { useLayoutEffect, useRef } from "react";
import { Link } from "react-router-dom";
import { req } from "../api/core";
import { fmtWon } from "../format";
import { monthEnd } from "./categoryTrends";
import { historySearch } from "./historyQueryState";
import { useQuery } from "./scenarios/useQuery";

type ExpenseDay = {
  date: string;
  net_amount: string | null;
  transaction_count: number;
  has_entries: boolean;
  partial_split: boolean;
};

type WeekStart = "sun" | "mon";

async function loadCalendar(month: string, params: URLSearchParams, signal: AbortSignal) {
  const result = await req<{ month: string; currency: string; days: ExpenseDay[]; net_amount: string }>(`/expense-days?${params}`, { signal });
  const invalid = new Error("지출 달력 응답을 확인하세요.");
  const length = Number(monthEnd(month, "").slice(-2));
  if (result?.month !== month || result.currency !== "KRW" || !Array.isArray(result.days) || result.days.length !== length) throw invalid;
  const days = result.days.map((day, index) => {
    if (day?.date !== `${month}-${String(index + 1).padStart(2, "0")}` ||
        !Number.isSafeInteger(day.transaction_count) || day.transaction_count < 0 ||
        day.has_entries !== (day.transaction_count > 0) || typeof day.partial_split !== "boolean") throw invalid;
    if (!day.has_entries) {
      if (day.net_amount !== null || day.partial_split) throw invalid;
      return { ...day, amount: null };
    }
    if (typeof day.net_amount !== "string" || !/^-?\d+$/.test(day.net_amount)) throw invalid;
    return { ...day, amount: BigInt(day.net_amount) };
  });
  const sum = days.reduce((total, day) => total + (day.amount ?? 0n), 0n);
  if (result.net_amount !== String(sum)) throw invalid;
  return { days, sum };
}

export function ExpenseCalendar({ month, ids, subtree, total, gen, weekStart, changeWeek, focusOnOpen = true }: {
  focusOnOpen?: boolean;
  month: string; ids: number[]; subtree: boolean; total: bigint;
  gen: number; weekStart: WeekStart; changeWeek: (start: WeekStart) => void;
}) {
  const heading = useRef<HTMLHeadingElement>(null);
  useLayoutEffect(() => { if (focusOnOpen) heading.current?.focus(); }, [month, focusOnOpen]);
  const expenseIds = [...ids].sort((left, right) => left - right).join(",");
  const params = new URLSearchParams({ month, account_ids: expenseIds, include_descendants: String(subtree) });
  const query = useQuery(`expense-days:${gen}:${params}`, signal => loadCalendar(month, params, signal));
  const weekdays = weekStart === "mon" ? "월화수목금토일" : "일월화수목금토";
  const first = (new Date(`${month}-01T00:00:00Z`).getUTCDay() + (weekStart === "mon" ? 6 : 0)) % 7;
  const result = query.data;
  return <section aria-label={`${month} 지출 달력`} className="expense-calendar">
    <div className="mf-row">
      <h2 ref={heading} tabIndex={-1}>{month} 지출 달력</h2>
      <div className="mf-controls"><label>주 시작 요일
        <select value={weekStart} onChange={event => changeWeek(event.target.value === "mon" ? "mon" : "sun")}>
          <option value="sun">일요일</option><option value="mon">월요일</option>
        </select>
      </label></div>
    </div>
    {query.error ? <p role="alert">지출 달력을 불러오지 못했습니다. <button onClick={query.reload}>다시 시도</button></p>
      : !result ? <p role="status">지출 달력을 불러오는 중…</p> : <>
        <strong role="status">일별 합계 {fmtWon(result.sum)} · 월간 표 {fmtWon(total)} · {result.sum === total ? "일치" : "불일치"}</strong>
        <p className="muted">날짜를 누르면 원거래를 볼 수 있습니다. 단위는 원이며, 기록이 없으면 —, 지출과 환불이 같으면 0으로 표시합니다.</p>
        {result.days.some(day => day.partial_split) && <p>* 분할 거래(일부 분류만 합산)</p>}
        <div className="expense-grid">
          {Array.from(weekdays, name => <b key={name}>{name}</b>)}
          {result.days.map((day, index) => {
            const style = index === 0 ? { gridColumnStart: first + 1 } : undefined;
            const number = index + 1;
            if (day.amount === null) return <div key={day.date} style={style}>
              <span className="sr-only">{day.date} 기록 없음</span><span aria-hidden>{number}</span>—
            </div>;
            const amount = fmtWon(day.amount);
            const [sign, value] = amount.split("₩");
            const groups = value.split(",");
            const label = `${day.date} ${amount} · ${day.transaction_count}건${day.partial_split ? " 분할 거래(일부 분류만 합산)" : ""}`;
            const search = historySearch({ start: day.date, end: day.date, expenseIds,
              accountScope: subtree ? "subtree" : "direct", page: 1, tag: "" });
            return <Link key={day.date} style={style} aria-label={label} to={`/money-flow/history${search}`}>
              <b>{number}{day.partial_split && "*"}</b>
              <span className="day-amount">
                {groups.map((group, i) => <span key={i}>
                  {i === 0 && <>{sign}<span className="day-currency">₩</span></>}
                  {group}{i + 1 < groups.length && ","}
                </span>)}
              </span>
              {day.transaction_count}건
            </Link>;
          })}
        </div>
      </>}
  </section>;
}
