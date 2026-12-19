import { useState } from "react";
import { Link } from "react-router-dom";
import { req } from "../api/core";
import { fmtWon } from "../format";
import { statisticsToday } from "./statisticsQuery";
import { useQuery } from "./scenarios/useQuery";

export type Deposit = {
  posting_id: number; transaction_id: number; transaction_version: string;
  date: string; description: string; account_id: number; account: string; account_path: string; amount: string;
};

export function SalaryPicker({ gen, choose, initialMonth }: {
  initialMonth: string;
  gen: number; choose: (deposit: Deposit) => void;
}) {
  const [month, setMonth] = useState(initialMonth || statisticsToday().slice(0, 7));
  const [search, setSearch] = useState("");
  const path = "/salaries/deposits?month=" + month;
  const { data, error, reload } = useQuery(path + ":" + gen, signal =>
    month ? req<Deposit[]>(path, { signal }) : Promise.resolve(null));
  const matches = data?.filter(d => [d.account_path ?? d.account, d.description, d.date, d.amount]
    .some(field => field?.normalize().includes(search.trim().normalize())));
  return <section className="panel salary-picker">
    <h2>어느 입금이 월급인가요?</h2>
    <div className="salary-buttons">
      <label>입금한 달<input type="month" min="0001-01" max="9999-12" value={month}
        onChange={event => { setMonth(event.target.value); setSearch(""); }} /></label>
      <label>입금 검색<input type="search" placeholder="통장, 내역, 금액" value={search}
        onChange={event => setSearch(event.target.value)} /></label>
    </div>
    {error && <p role="alert">입금을 불러오지 못했어요. <button className="btn secondary" onClick={reload}>다시 조회</button></p>}
    {!month ? <p>입금한 달을 선택하세요.</p> : !error && !data && <p role="status">입금을 찾고 있어요.</p>}
    {matches?.length === 0 && <p>{data?.length ? "검색어를 바꿔 보세요." : "이 달에 아직 연결하지 않은 원화 입금이 없어요."}</p>}
    <div className="salary-options">
      {matches?.map(d => <button key={d.posting_id} onClick={() => choose(d)}>
        <span>{d.description || "입금"}<small>{d.date} · {d.account_path ?? d.account}</small></span>
        <strong>{fmtWon(BigInt(d.amount))}</strong>
      </button>)}
    </div>
    <Link to="/quick?type=salary">장부에 없는 월급 새로 기록하기 →</Link>
  </section>;
}
