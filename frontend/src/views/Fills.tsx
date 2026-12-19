import { useState } from "react";
import { Link } from "react-router-dom";
import { req } from "../api/core";
import { fmtMoney, todayIso } from "../format";
import { useQuery } from "./scenarios/useQuery";
import {
  type Asset,
  type Entry,
  type RecordFields,
  CashPicker,
  Instrument,
  Evidence,
  linked,
  useStatement,
} from "./SecurityEntry";

type Fill = Entry & {
  executed_at: string;
  sequence: number;
  quantity: string;
  price: string;
  side: "buy" | "sell";
};
type Row = Fill &
  RecordFields & { remaining: string; cost: string; average: string | null; realized: string; cumulative: string };
const blank = (): Fill => ({
  account_id: 0,
  symbol: "",
  executed_at: todayIso() + "T09:00",
  sequence: 1,
  currency: "KRW",
  fee: "0",
  quantity: "",
  price: "",
  side: "buy",
  version: 0,
  link: null,
});

export function Fills({ gen }: { gen: number }) {
  const path = "/fx/fills";
  const { draft, hadLink, update, replace, busy, error, submit, key } = useStatement(path, blank, gen);
  const report = useQuery(key, (signal) => req<{ accounts: Asset[]; rows: Row[] }>(path, { signal }));
  const [settlement, setSettlement] = useState("");
  // A native datetime-local input reports "" while one part is being retyped.
  const [previousDay, setPreviousDay] = useState("");
  const tradeDay = draft.executed_at.slice(0, 10) || previousDay;
  const day = settlement || tradeDay;
  function edit(row: Row) {
    const { account_id, symbol, currency, id, version, executed_at, quantity, sequence, side, price, fee } = row;
    replace({
      account_id,
      symbol,
      currency,
      id,
      version,
      executed_at,
      quantity,
      sequence,
      side,
      price,
      fee,
      link: linked(row),
    }, row);
    setSettlement(row.linked_day ?? "");
    document.getElementById("fill")?.focus();
  }
  return (
    <section className="fx-ledger reconciliation">
      <div className="reconcile-actions">
        <Link to="/fx">외화 원장으로</Link>
        <Link to="/fx/positions">월말 종목 평가</Link>
      </div>
      <h1>종목 체결</h1>
      <p>
        매수·매도를 기록하면 남은 수량과 손익을 계산해요. 통장 거래는 별도로 연결하세요.
      </p>
      {report.error && (
        <p role="alert">
          {report.error} <button onClick={report.reload}>다시 조회</button>
        </p>
      )}
      {report.data && !report.data.accounts.length && <Link className="start-link" to="/accounts">증권 계정부터 만들기 →</Link>}
      <form
        className="panel"
        onSubmit={(e) => {
          e.preventDefault();
          void submit().then((saved) => {
            if (saved) setSettlement("");
          });
        }}
      >
        <h2 id="fill" tabIndex={-1}>
          {draft.id ? "체결 #" + draft.id + " 수정" : "새 체결"}
        </h2>
        <fieldset className="reconcile-fields" disabled={busy}>
          <legend>같은 시각에 체결한 거래는 순번대로 계산합니다.</legend>
          <Instrument entry={draft} assets={report.data?.accounts ?? []} update={update} />
          <label>
            체결 시각 (한국 시간)
            <input
              type="datetime-local"
              step="1"
              required
              value={draft.executed_at}
              onChange={(e) => {
                const executed_at = e.target.value;
                if (!executed_at) setPreviousDay(tradeDay);
                if (!executed_at || executed_at.slice(0, 10) === tradeDay) {
                  // Correcting the time alone must not detach a later cash settlement.
                  update({ executed_at });
                } else {
                  setSettlement("");
                  update({ executed_at, link: null });
                }
              }}
            />
          </label>
          <label>
            순번
            <input
              type="number"
              required
              min={1}
              max={Number.MAX_SAFE_INTEGER}
              value={draft.sequence || ""}
              onChange={(e) => update({ sequence: Number(e.target.value) })}
            />
          </label>
          <label>
            구분
            <select
              value={draft.side}
              onChange={(e) => update({ side: e.target.value as Fill["side"], link: null })}
            >
              <option value="buy">매수</option>
              <option value="sell">매도</option>
            </select>
          </label>
          {(
            [
              ["quantity", "수량"],
              ["price", "단가 (" + draft.currency + ")"],
            ] as const
          ).map(([field, label]) => (
            <label key={field}>
              {label}
              <input
                required
                inputMode="decimal"
                pattern="[0-9]{1,18}([.][0-9]{1,18})?"
                value={draft[field]}
                onChange={(e) => update({ [field]: e.target.value })}
              />
            </label>
          ))}
          <label>
            수수료 (최소 단위)
            <input
              required
              inputMode="numeric"
              pattern="[0-9]+"
              value={draft.fee}
              onChange={(e) => update({ fee: e.target.value })}
            />
          </label>
          {/^[0-9]{1,19}$/.test(draft.fee) && <span className="input-result">수수료 {fmtMoney(BigInt(draft.fee), draft.currency)}</span>}
          <label>
            현금 결제일
            <input
              type="date"
              value={day}
              onChange={(e) => {
                setSettlement(e.target.value);
                update({ link: null });
              }}
            />
          </label>
          <CashPicker
            entry={draft}
            hadLink={hadLink}
            day={day}
            inflow={draft.side === "sell"}
            select={(link) => update({ link })}
            reportKey={key}
          />
        </fieldset>
        {error && <p role="alert">{error}</p>}
        <div className="reconcile-actions">
          <button disabled={busy} className="btn primary">
            체결 저장
          </button>
          {draft.id && (
            <button
              disabled={busy}
              className="btn secondary"
              type="button"
              onClick={() => {
                replace(blank());
                setSettlement("");
              }}
            >
              취소
            </button>
          )}
        </div>
      </form>
      <section className="panel">
        <h2>체결 직후 보유 내역</h2>
        <details className="calculation"><summary>원가와 수수료 계산 기준</summary>
          계정·종목·통화별 이동평균입니다. 수수료는 매수 원가에 더하고 매도 대금에서 뺍니다.
          원화 정산 거래를 연결해도 외화 원가와 손익은 명세 통화로 계산합니다.
        </details>
        <p>금액은 명세 통화로 표시합니다. 계산 중에는 반올림하지 않고 표시할 때만 소수 18자리로 반올림합니다.</p>
        {report.data?.rows.length === 0 && <p>등록한 체결이 없습니다.</p>}
        {report.data?.rows.map((row) => (
          <article key={row.id}>
            <h3>
              {row.symbol} ({row.currency}) · {row.name} · {row.executed_at.replace("T", " ")} #{row.sequence}
            </h3>
            <p>
              {row.side === "buy" ? "매수" : "매도"} {row.quantity} × {row.price} · 수수료{" "}
              {fmtMoney(BigInt(row.fee), row.currency)}
            </p>
            <p>
              잔량 {row.remaining} · 잔여 원가 {row.cost} · 평단 {row.average ?? "—"}
            </p>
            <p>
              실현손익 {row.realized} · 누적 {row.cumulative}
            </p>
            <Evidence row={row} />
            <div>
              <button className="btn secondary" disabled={busy} onClick={() => edit(row)}>
                체결 수정
              </button>
            </div>
          </article>
        ))}
      </section>
    </section>
  );
}
