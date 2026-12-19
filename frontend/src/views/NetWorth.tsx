import { offsetMonth } from "./categoryTrends";
import { statisticsToday } from "./statisticsQuery";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { loadComparison, type Cause, type Close, type Comparison } from "../api/netWorth";
import { fmtDelta, fmtMoney, fmtWon, queryMonth } from "../format";
import { AccountHistoryLink } from "./AccountHistoryLink";
import { historyPreset } from "./historyQueryState";
import { useQuery } from "./scenarios/useQuery";
import "./closing.css";

const won = (amount: string | null) => amount === null ? "미평가" : fmtWon(BigInt(amount));
const delta = (amount: string | null) => !amount ? "계산 보류" : amount === "0" ? fmtWon(0) : fmtDelta(BigInt(amount));
const causeNames = { valuation: "평가", exchange: "환산", income: "순수입", equity: "직접 자본", unresolved: "통화·환율·체결 확인" };

function Snapshot({ close }: { close: Close }) {
  const partial = close.net_worth === null;
  return <section className="panel">
    <h2>{close.day} 마감</h2>
    {partial && <p role="status">미평가 {close.missing.length}건을 뺀 부분합입니다.</p>}
    <dl className="closing-values">
      <div><dt>총자산{partial && " 부분합"}</dt><dd>{won(close.assets)}</dd></div>
      <div><dt>총부채{partial && " 부분합"}</dt><dd>{won(close.liabilities)}</dd></div>
      <div><dt>순자산{partial && " 부분합"}</dt><dd>{won(close.subtotal)}</dd></div>
    </dl>
    {close.accounts.map(row => <div className="closing-source" key={row.account_id}>
      <div>
        <AccountHistoryLink accountId={row.account_id} includeChildren={false} end={close.day}>
          {row.name} · #{row.account_id}
        </AccountHistoryLink>
        {row.archived && " 보관"}
        <div>{row.liability ? "부채" : "자산"} · 장부 {fmtMoney(BigInt(row.minor), row.currency)}
          {row.currency !== "KRW" && ` · 월말 환율 ${row.rate ?? "미등록"}`}
          {row.mismatch && " · 거래 통화 확인 필요"}
        </div>
        {row.manual && <Link to={`/valuations?month=${close.day.slice(0, 7)}&account_id=${row.account_id}`}>
          {row.value === null ? "평가 입력" : row.include_cash ? "현금 포함 평가" : "투자자산과 별도 예수금"}
        </Link>}
      </div>
      <strong>{won(row.value)}</strong>
    </div>)}
  </section>;
}

function Causes({ data }: { data: Comparison }) {
  const start = historyPreset("this-month", data.opening.day).start;
  const next = new Date(start + "T12:00:00");
  next.setMonth(next.getMonth() + 1);
  const from = `${String(next.getFullYear()).padStart(4, "0")}-${String(next.getMonth() + 1).padStart(2, "0")}-01`;
  const evidence = (row: Cause) => <div className="closing-source" key={row.kind + row.account_id}>
    <AccountHistoryLink accountId={row.account_id} includeChildren={false} start={from} end={data.closing.day}>
      {row.name} · #{row.account_id} · {causeNames[row.kind]}
    </AccountHistoryLink>
    <span>{delta(row.amount)}</span>
  </div>;
  return <section className="panel">
    <h2>{from} ~ {data.closing.day}</h2>
    <dl className="closing-values">
      <div><dt>순자산 증감</dt><dd>{delta(data.change)}</dd></div>
      <div><dt>순수입</dt><dd>{delta(data.net_income)}</dd></div>
      <div><dt>평가 변동</dt><dd>{delta(data.valuation_change)}</dd></div>
      <div><dt>환산 변동</dt><dd>{delta(data.exchange_change)}</dd></div>
      <div><dt>기타 차이</dt><dd>{delta(data.other)}</dd></div>
    </dl>
    <p>평가 변동은 투자 계정의 평가액 증감에서 장부상 증감을 뺀 값입니다. 수익·비용과 연결한 체결은 원금을 빼고 실현손익만 반영합니다. 환산 변동은 나머지 외화 잔액에서 계산합니다. 기타 차이에는 개시잔액 등 직접 자본 변동과 월말 평가를 시작하지 않은 계정의 매매 원금이 포함됩니다.</p>
    {data.fill_mismatch && <p role="alert">체결과 장부의 연결을 확인하세요. 정산액, 통화, 환율과 귀속월을 확인할 때까지 순수입과 평가손익 계산을 보류합니다.</p>}
    {data.income_unconfirmed && <p role="status">수익과 비용을 구분 중인 달이 있습니다. 월말 평가에서 구분을 확정하면 순자산 증감의 원인을 확인할 수 있습니다.</p>}
    {data.other === null && !data.fill_mismatch && !data.income_unconfirmed && <p role="status">미평가 계정 또는 거래 통화와 환율을 확인한 뒤 증감 원인을 계산할 수 있습니다.</p>}
    {data.unresolved.map(evidence)}
    {data.income_sources.map(evidence)}
    {data.changes.map(evidence)}
    {data.equity_sources.map(evidence)}
  </section>;
}

export function NetWorth({ gen }: { gen: number }) {
  const [params, setParams] = useSearchParams();
  const end = queryMonth(params.get("end"), historyPreset("last-month", statisticsToday()).end);
  const start = queryMonth(params.get("start"), historyPreset("last-month", end + "-01").start);
  const [error, setError] = useState("");
  const query = useQuery(`closing:${start}:${end}:${gen}`, signal => loadComparison(start, end, signal));
  return <div className="closing">
    <Link to="/">대시보드로 돌아가기</Link>
    <h1>월말 순자산 비교</h1>
    <p>최신 장부와 각 월말의 환율을 사용합니다. 비교월까지 평가를 기록한 계정은 두 달 모두 현금을 포함한 평가액으로 장부 잔액을 대체합니다.</p>
    <form className="panel closing-fields" key={start + end} onSubmit={event => {
      event.preventDefault();
      const fields = new FormData(event.currentTarget);
      const a = String(fields.get("start")), b = String(fields.get("end"));
      if (a >= b) return setError("비교월은 기준월보다 뒤여야 합니다.");
      setError("");
      if (start === a && end === b) query.reload();
      else setParams({ start: a, end: b });
    }}>
      <label>기준월<input required name="start" type="month" min="0001-01" max="9999-12" defaultValue={start} /></label>
      <label>비교월<input required name="end" type="month" min="0001-01" max="9999-12" defaultValue={end} /></label>
      <button className="btn primary">두 달 비교</button>
      <div className="start-actions">
        {[[1, "직전 달과 비교"], [12, "작년 같은 달과 비교"]].map(([n, label]) =>
          <button type="button" className="btn secondary" key={label} disabled={end <= "0001-12"}
            onClick={e => {
              const form = e.currentTarget.form!;
              const base = form.elements.namedItem("start") as HTMLInputElement;
              const target = form.elements.namedItem("end") as HTMLInputElement;
              if (!queryMonth(target.value, "") || target.value <= "0001-12") return setError("비교월을 확인하세요.");
              base.value = offsetMonth(target.value, -Number(n));
              form.requestSubmit();
            }}>{label}</button>)}
      </div>
    </form>
    {(error || query.error) && <p role="alert">{error || query.error}</p>}
    {!query.error && !query.data && <p role="status">결산 조회 중…</p>}
    {query.data && <>
      <Causes data={query.data} />
      <div className="closing-months">
        <Snapshot close={query.data.opening} />
        <Snapshot close={query.data.closing} />
      </div>
    </>}
  </div>;
}
