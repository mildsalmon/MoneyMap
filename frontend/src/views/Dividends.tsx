import { Link } from "react-router-dom";
import { req } from "../api/core";
import { fmtMoney, fmtWon, todayIso } from "../format";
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

type Dividend = Entry & { day: string; gross: string; tax: string };
type Row = Dividend &
  RecordFields & {
    net: string;
    difference: string | null;
    difference_won: string | null;
    won: string | null;
    rate: string | null;
  };
type Report = {
  accounts: Asset[];
  rows: Row[];
  totals: { month: string; currency: string; gross: string; tax: string; fee: string; net: string }[];
};
const blank = (): Dividend => ({
  account_id: 0,
  symbol: "",
  day: todayIso(),
  currency: "KRW",
  fee: "0",
  gross: "",
  tax: "0",
  version: 0,
  link: null,
});

export function Dividends({ gen }: { gen: number }) {
  const path = "/fx/dividends";
  const { draft, hadLink, update, replace, busy, error, submit, key } = useStatement(path, blank, gen);
  const report = useQuery(key, (signal) => req<Report>(path, { signal }));
  function edit(row: Row) {
    const { account_id, symbol, currency, id, version, day, gross, tax, fee } = row;
    replace({ account_id, symbol, currency, id, version, day, gross, tax, fee, link: linked(row) }, row);
    document.getElementById("dividend")?.focus();
  }
  const net = [draft.gross, draft.tax, draft.fee].every(s => /^[0-9]{1,19}$/.test(s))
    ? BigInt(draft.gross) - BigInt(draft.tax) - BigInt(draft.fee) : null;
  return (
    <section className="fx-ledger reconciliation">
      <Link to="/fx">외화 원장으로</Link>
      <h1>배당 대조</h1>
      <p>
        배당 내역을 적고 통장에 들어온 돈과 비교하세요. 이 화면에서 입금 거래가 새로 생기지는 않아요.
      </p>
      {report.error && (
        <p role="alert">
          {report.error} <button onClick={report.reload}>다시 조회</button>
        </p>
      )}
      {report.data && !report.data.accounts.length && <Link className="start-link" to="/accounts">배당을 받을 계정 만들기 →</Link>}
      <form
        className="panel"
        onSubmit={(e) => {
          e.preventDefault();
          void submit();
        }}
      >
        <h2 id="dividend" tabIndex={-1}>
          {draft.id ? "배당 #" + draft.id + " 수정" : "새 배당 명세"}
        </h2>
        <fieldset className="reconcile-fields" disabled={busy}>
          <legend>금액은 최소 단위로 입력하세요. 원화는 원, 달러는 센트입니다.</legend>
          <Instrument entry={draft} assets={report.data?.accounts ?? []} update={update} />
          <label>
            입금일
            <input
              type="date"
              required
              value={draft.day}
              onChange={(e) => update({ day: e.target.value, link: null })}
            />
          </label>
          {(
            [
              ["gross", "세전액"],
              ["tax", "세금"],
              ["fee", "비용"],
            ] as const
          ).map(([field, label]) => (
            <label key={field}>
              {label}
              <input
                required
                inputMode="numeric"
                pattern="[0-9]+"
                value={draft[field]}
                onChange={(e) => update({ [field]: e.target.value })}
              />
            </label>
          ))}
          {net !== null && <span aria-live="polite" className="input-result">
            {net < 0n ? "세금과 비용이 세전액보다 커요" : "받을 금액 " + fmtMoney(net, draft.currency)}
          </span>}
          {draft.currency !== "KRW" && <p>원화로 받았다면 입금일의 확정 환율로 비교해요.</p>}
          <CashPicker entry={draft} hadLink={hadLink} day={draft.day} inflow select={(link) => update({ link })} reportKey={key} />
        </fieldset>
        {error && <p role="alert">{error}</p>}
        <div className="reconcile-actions">
          <button disabled={busy} className="btn primary">
            배당 저장
          </button>
          {draft.id && (
            <button disabled={busy} className="btn secondary" type="button" onClick={() => replace(blank())}>
              취소
            </button>
          )}
        </div>
      </form>
      <section className="panel">
        <h2>월별 실수령 명세</h2>
        {!report.data?.rows.length && <p>등록한 배당이 없습니다.</p>}
        {report.data?.totals.map((t) => (
          <p key={t.month + t.currency}>
            {t.month} · {t.currency} · 세전 {fmtMoney(BigInt(t.gross), t.currency)} · 세금{" "}
            {fmtMoney(BigInt(t.tax), t.currency)} · 비용 {fmtMoney(BigInt(t.fee), t.currency)} · 실수령{" "}
            {fmtMoney(BigInt(t.net), t.currency)}
          </p>
        ))}
        {report.data?.rows.map((row) => {
          const money = (n: string) => fmtMoney(BigInt(n), row.currency);
          return (
            <article key={row.id}>
              <h3>
                {row.day} · {row.name} · {row.symbol} ({row.currency})
              </h3>
              <p>
                세전 {money(row.gross)} − 세금 {money(row.tax)} − 비용 {money(row.fee)} = 실수령 {money(row.net)}
              </p>
              <Evidence row={row} />
              {row.difference !== null && <strong> · 차이 {money(row.difference)}</strong>}
              {row.actual_currency === "KRW" && row.currency !== "KRW" && (
                <strong>
                  {" "}
                  · 원화 차이 {row.difference_won === null ? "계산 보류" : fmtWon(BigInt(row.difference_won))}
                </strong>
              )}
              {row.currency !== "KRW" && (
                <p>
                  {row.won === null ? (
                    <Link to={"/fx?day=" + row.day}>미평가 · 입금일 환율 입력</Link>
                  ) : (
                    row.day + " 환율 " + row.rate + "원 · " + fmtWon(BigInt(row.won))
                  )}
                </p>
              )}
              <div>
                <button className="btn secondary" disabled={busy} onClick={() => edit(row)}>
                  배당 수정
                </button>
              </div>
            </article>
          );
        })}
      </section>
    </section>
  );
}
