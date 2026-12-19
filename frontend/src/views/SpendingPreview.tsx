import { useState } from "react";
import { fmtWon } from "../format";

type Day = { date: string; baseline_balance: string };

export const shortDay = (date: string) => Number(date.slice(5, 7)) + "월 " + Number(date.slice(-2)) + "일";
export const parseWon = (input: string) => /^\d{1,30}$/.test(input) ? BigInt(input) : null;

export function SpendingPreview({ days, floor }: { days: Day[]; floor: bigint | null }) {
  const today = days[0].date;
  const last = days.at(-1)!;
  const [date, setDate] = useState(today);
  const [input, setInput] = useState("");
  const amount = parseWon(input);

  function result() {
    if (!days.some(day => day.date === date)) return "오늘부터 월말 사이의 날짜를 골라 주세요.";
    if (floor === null) return "최소 잔액을 확인하세요.";
    if (!input) return "이 통장에서 한 번 더 쓸 금액을 입력하세요. 실제 거래로 기록되지 않아요.";
    if (!amount) return "1원 이상의 정수를 입력하세요.";
    const balances = days.map(day => ({ date: day.date,
      balance: BigInt(day.baseline_balance) - (day.date >= date ? amount : 0n) }));
    const first = balances.find(day => day.balance < floor);
    const low = balances.reduce((min, day) => day.balance < min.balance ? day : min);
    return <>
      지출을 반영한 월말 예상 잔액 <strong>{fmtWon(balances.at(-1)!.balance)}</strong>
      {first ? <span className="cash-risk"> · {shortDay(first.date)} 첫 기준 미달 · {shortDay(low.date)} 최대 {fmtWon(floor - low.balance)} 부족</span>
        : <span> · 월말까지 기준 미달 없음</span>}
    </>;
  }

  return <details className="spending-preview">
    <summary>추가 지출 미리 보기</summary>
    <div>
      <label>지출 예정일<input type="date" min={today} max={last.date} value={date} onChange={event => setDate(event.target.value)} /></label>
      <label>가정할 금액 (원)<input inputMode="numeric" placeholder="예를 들어 25000" maxLength={30}
        value={input} onChange={event => setInput(event.target.value)} /></label>
      <button className="btn secondary" onClick={() => { setDate(today); setInput(""); }}>가정 지우기</button>
    </div>
    <p role="status">{result()}</p>
  </details>;
}
