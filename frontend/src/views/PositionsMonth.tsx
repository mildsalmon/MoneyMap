import { MonthSteps } from "./MonthSteps";
import { useState } from "react";
import { Link } from "react-router-dom";
import { req } from "../api/core";
import { fmtWon, todayIso } from "../format";
import { useQuery } from "./scenarios/useQuery";
import { AssetPicker, type Asset } from "./SecurityEntry";

type Position = {
  symbol: string;
  currency: string;
  quantity: string;
  cost: string;
  rate: string | null;
  gain: string | null;
  gain_won: string | null;
  won: string | null;
  weight: string | null;
};
type Report = {
  rows: Position[];
  day: string;
  total: string | null;
  manual: string | null;
  include_cash: boolean | null;
  difference: string | null;
};
type Mark = { price: string; day: string; previous: boolean };
const won = (n: string | null) => (n === null ? "미평가" : fmtWon(BigInt(n)));

export function PositionsMonth({ gen }: { gen: number }) {
  const [account, setAccount] = useState(0);
  const [month, setMonth] = useState(todayIso().slice(0, 7));
  const assets = useQuery(String(gen), (signal) => req<Asset[]>("/fx/investment-accounts", { signal }));
  return (
    <section className="fx-ledger reconciliation">
      <div className="reconcile-actions">
        <Link to="/fx">외화 원장으로</Link>
        <Link to="/fx/fills">종목 체결</Link>
      </div>
      <h1>월말 종목 평가</h1>
      <p>
        한국 시간 기준 월말까지의 체결과 월말 확정 환율을 사용합니다. 시세와 현금 입력은 이번 계산에만 쓰며
        저장하지 않습니다.
      </p>
      {assets.error && (
        <p role="alert">
          {assets.error} <button onClick={assets.reload}>다시 조회</button>
        </p>
      )}
      {assets.data?.length === 0 && <Link className="start-link" to="/accounts">보유 종목을 관리할 계정 만들기 →</Link>}
      <div className="panel reconcile-fields">
        <AssetPicker assets={assets.data ?? []} value={account} onSelect={setAccount} />
        <label>
          평가 월
          <input type="month" value={month} required max="9999-12" onChange={(e) => setMonth(e.target.value)} />
        </label>
        <MonthSteps month={month} choose={setMonth} />
      </div>
      {account > 0 && month && <Compare key={[account, month, gen].join("/")} account={account} month={month} />}
    </section>
  );
}

function Compare({ account, month }: { account: number; month: string }) {
  const [edits, setEdits] = useState<Record<string, Mark>>({});
  const [cash, setCash] = useState("");
  const [body, setBody] = useState(JSON.stringify({ account_id: account, month, quotes: [] }));
  const [dirty, setDirty] = useState(false);
  const [initial, setInitial] = useState<Report>();
  const query = useQuery(body, (signal) => req<Report>("/fx/positions-month", { method: "POST", body, signal }));
  const current = query.data ?? initial;
  if (!current)
    return query.error ? (
      <p role="alert">
        {query.error} <button onClick={query.reload}>다시 조회</button>
      </p>
    ) : (
      <p role="status">보유 내역 조회 중…</p>
    );
  if (!current.rows.length) return <p>월말에 보유한 종목이 없습니다. <Link to="/fx/fills">매수 내역 추가</Link></p>;
  const key = (r: Position) => JSON.stringify([r.symbol, r.currency]);
  const mark = (r: Position) => edits[key(r)] ?? { day: current.day, previous: false, price: "" };
  function update(row: Position, patch: Partial<Mark>) {
    setEdits({ ...edits, [key(row)]: { ...mark(row), ...patch } });
    setDirty(true);
  }
  function compare(report: Report) {
    const quotes = report.rows
      .filter((row) => mark(row).price !== "")
      .map((row) => ({
        symbol: row.symbol,
        currency: row.currency,
        ...mark(row),
      }));
    const next = JSON.stringify({ account_id: account, month, quotes, cash: cash || null });
    setInitial(report);
    setDirty(false);
    if (next === body) query.reload();
    else setBody(next);
  }
  const ready = !!query.data && !dirty;
  return (
    <form
      className="panel"
      onSubmit={(e) => {
        e.preventDefault();
        compare(current);
      }}
    >
      <h2>{current.day} 보유 종목</h2>
      <p>
        휴장일에는 직접 확인한 직전 거래일 종가를 선택하세요. 한 종목이라도 시세나 환율이 없으면 전체 비중을
        표시하지 않습니다.
      </p>
      {current.rows.map((row) => {
        const m = mark(row);
        return (
          <article key={key(row)}>
            <h3>
              {row.symbol} · {row.currency}
            </h3>
            <p>
              수량 {row.quantity} · 잔여 원가 {row.cost} {row.currency}
            </p>
            <div className="reconcile-fields">
              <label>
                종가
                <input
                  inputMode="decimal"
                  pattern="[0-9]{1,18}([.][0-9]{1,18})?"
                  value={m.price}
                  onChange={(e) => update(row, { price: e.target.value })}
                />
              </label>
              <label className="holiday">
                <input
                  type="checkbox"
                  checked={m.previous}
                  onChange={(e) =>
                    update(row, { previous: e.target.checked, day: e.target.checked ? "" : current.day })
                  }
                />
                휴장일 직전 종가
              </label>
              <label>
                시세 기준일
                <input
                  type="date"
                  disabled={!m.previous}
                  required={!!m.price}
                  max={current.day}
                  value={m.day}
                  onChange={(e) => update(row, { day: e.target.value })}
                />
              </label>
            </div>
            {ready && (
              <>
                {row.rate === null ? (
                  <Link to={"/fx?day=" + current.day}>환율 미입력 · {current.day} 환율 입력</Link>
                ) : (
                  row.currency !== "KRW" && <p>월말 환율 {row.rate}원</p>
                )}
                <p>
                  평가액 {won(row.won)} · 비중 {row.weight === null ? "보류" : row.weight + "%"}
                </p>
                <p>
                  미실현손익 {won(row.gain_won)}
                  {row.gain !== null && row.currency !== "KRW" && " (" + row.gain + " " + row.currency + ")"}
                </p>
              </>
            )}
          </article>
        );
      })}
      <h2>계정 평가액 대조</h2>
      {current.manual === null ? (
        <p>이 달에 입력한 계정 평가액이 없습니다.</p>
      ) : (
        <p>
          수동 평가액 {won(current.manual)} · 현금 {current.include_cash ? "포함" : "제외"}
        </p>
      )}
      {current.include_cash && (
        <div className="reconcile-fields">
          <label>
            월말 예수금 (원)
            <input
              inputMode="numeric"
              pattern="[0-9]+"
              value={cash}
              onChange={(e) => {
                setCash(e.target.value);
                setDirty(true);
              }}
            />
          </label>
        </div>
      )}
      {query.error && <p role="alert">{query.error} · 시세와 날짜를 확인하세요.</p>}
      <button type="submit" className="btn primary" disabled={!query.data && !query.error}>
        평가액 비교
      </button>
      {ready && (
        <div role="status">
          <p>종목 합계 {won(current.total)}</p>
          {current.include_cash && !cash && <p>현금 포함 평가액과 대조하려면 예수금을 입력하세요.</p>}
          {current.manual !== null && (
            <p>
              차이 (종목{current.include_cash ? " + 예수금" : ""} − 수동 평가액) {won(current.difference)}
            </p>
          )}
        </div>
      )}
    </form>
  );
}
