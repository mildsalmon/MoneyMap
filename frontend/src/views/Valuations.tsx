import { MonthSteps } from "./MonthSteps";
import { statisticsToday } from "./statisticsQuery";
import { useRef, useState } from "react";
import { Link, useBlocker, useSearchParams } from "react-router-dom";
import { api } from "../api";
import { ApiError, req } from "../api/core";
import { loadMark, type Mark } from "../api/valuations";
import { fmtMoney, fmtWon, queryMonth } from "../format";
import { AccountHistoryLink } from "./AccountHistoryLink";
import { useQuery } from "./scenarios/useQuery";
import "./closing.css";

const won = (value: string | null) => value === null ? "계산 보류" : fmtWon(BigInt(value));

export function Valuations({ gen }: { gen: number }) {
  const [params, setParams] = useSearchParams();
  const month = queryMonth(params.get("month"), statisticsToday());
  const id = params.get("account_id") ?? "";
  const accounts = useQuery(`valuation-accounts:${gen}`, api.accounts);
  const parents = new Set(accounts.data?.map(a => a.parent_id));
  const eligible = accounts.data?.filter(a => a.type === "asset" && !a.is_system && !a.is_placeholder && !parents.has(a.id) && !a.is_overdraft);
  const selected = eligible?.find(a => String(a.id) === id);
  const choose = (account_id: string, month: string) => setParams({ month, account_id });
  return <div className="closing">
    <Link to="/">대시보드로 돌아가기</Link>
    <h1>투자 계정 평가</h1>
    <p>월말 기준 원화 평가액을 기록합니다. 장부 잔액은 바뀌지 않습니다.</p>
    <section className="panel closing-fields">
      <label>평가월<input type="month" min="0001-01" max="9999-12" value={month}
        onChange={e => e.target.value && choose(id, e.target.value)} /></label>
      <MonthSteps month={month} choose={value => choose(id, value)} />
      <label>투자 계정<select value={id} onChange={e => choose(e.target.value, month)}>
        <option value="">개별 자산 계정 선택</option>
        {eligible?.map(a => <option key={a.id} value={a.id}>{a.name} · #{a.id}{a.archived && " (보관)"}</option>)}
      </select></label>
    </section>
    {eligible?.length === 0 && <Link className="start-link" to="/accounts">평가할 증권 계정 만들기 →</Link>}
    {accounts.error && <p role="alert">{accounts.error} <button className="btn" onClick={accounts.reload}>다시 조회</button></p>}
    {accounts.data && id && !selected && <p role="alert">선택할 수 없는 계정입니다.</p>}
    {selected && <MonthlyMark key={month + id} id={selected.id} month={month} gen={gen} />}
  </div>;
}

function MonthlyMark({ id, month, gen }: { id: number; month: string; gen: number }) {
  const query = useQuery(`valuation:${id}:${month}:${gen}`, signal => loadMark(id, month, signal));
  if (query.error) return <p role="alert">{query.error} <button className="btn" onClick={query.reload}>다시 조회</button></p>;
  if (!query.data) return <p role="status">평가 조회 중…</p>;
  const row = query.data;
  return <>
    <MarkForm mark={row} reload={query.reload} />
    <section className="panel">
      <h2>저장한 평가 기준</h2>
      <dl className="closing-values">
        <div><dt>기초 (전월 말)</dt><dd>{won(row.opening)}</dd></div>
        <div><dt>기말 (현금 포함)</dt><dd>{won(row.closing)}</dd></div>
        <div><dt>순납입</dt><dd>{won(row.net_deposit)}</dd></div>
        <div><dt>총성과</dt><dd>{won(row.performance)}</dd></div>
        <div><dt>확정 순수익</dt><dd>{won(row.realized)}</dd></div>
        <div><dt>평가손익</dt><dd>{won(row.valuation_gain)}</dd></div>
      </dl>
      <p>기말에서 기초와 순납입을 빼면 총성과입니다. 여기서 확정 순수익을 빼면 평가손익입니다.</p>
      {(row.opening === null || row.closing === null) && <p>전월과 이번 달의 평가액을 모두 기록하세요. 투자자산만 입력하면 예수금도 필요합니다.</p>}
      {!row.income_confirmed && <p>순수익 구분 전에는 총성과까지만 표시합니다.</p>}
    </section>
    <section className="panel"><h2>납입과 수익의 근거</h2>
      <p>자산·부채·자본과 주고받은 금액은 순납입으로, 수익·비용은 확정 순수익으로 봅니다. 외화는 거래일 환율을 적용합니다.</p>
      {row.net_deposit === null && <p role="alert">혼합 분개 또는 누락된 환율이 있습니다. 원거래와 환율을 확인하세요.</p>}
      {row.sources.some(s => s.fill_mismatch) && <p role="alert">체결과 장부의 연결을 확인하세요. 정산액, 통화, 환율과 귀속월을 확인할 때까지 확정 순수익과 평가손익 계산을 보류합니다.</p>}
      {!row.sources.length && <p>이달에 기장한 거래가 없습니다.</p>}
      {row.sources.map(s => <div className="closing-source" key={s.transaction_id}>
        <AccountHistoryLink accountId={id} includeChildren={false} start={s.date} end={s.date}>
          {s.date} · #{s.transaction_id} {s.description}
        </AccountHistoryLink>
        <span>{s.fill_mismatch || s.fill_earnings !== null ? "체결 정산" : s.kind === "earnings" ? "순수익" : s.kind === "unknown" ? "구분 필요" : BigInt(s.amount) < 0n ? "인출" : "납입"}
          {s.currency !== "KRW" && ` · ${fmtMoney(BigInt(s.amount), s.currency)} × ${s.rate ?? "환율 미등록"}`} · {won(s.won)}
          {s.fill_earnings !== null && ` · 실현손익 ${won(s.fill_earnings)}`}
          {s.fill_mismatch && " · 체결 재확인"}</span>
      </div>)}
    </section>
  </>;
}

function MarkForm({ mark, reload }: { mark: Mark; reload: () => void }) {
  const [amount, setAmount] = useState(mark.amount ?? "");
  const [cash, setCash] = useState(mark.cash_amount ?? "");
  const [included, setIncluded] = useState(mark.include_cash);
  const [confirmed, setConfirmed] = useState(mark.income_confirmed);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const saving = useRef(false);
  useBlocker(() => saving.current);
  async function save() {
    if (saving.current) return;
    saving.current = true;
    setBusy(true);
    setError("");
    const { account_id, month, version } = mark;
    try {
      const response = await req<Pick<Mark, "account_id" | "month" | "version">>("/valuations", {
        method: "POST", signal: AbortSignal.timeout(15000),
        body: JSON.stringify({ account_id, month, version, amount, include_cash: included,
          cash_amount: included ? null : cash || null, income_confirmed: confirmed }),
      });
      if (response?.account_id !== account_id || response.month !== month || response.version !== version + 1) throw new Error();
      reload();
    } catch (e) {
      setError(e instanceof ApiError && e.status === 409 ? e.message : e instanceof ApiError && e.status < 500
        ? "평가액과 예수금은 0 이상의 원 단위 정수로 입력하세요." : "저장 결과를 확인하지 못했습니다. 같은 값으로 다시 저장하거나 최신 금액을 조회하세요.");
    } finally {
      saving.current = false;
      setBusy(false);
    }
  }
  return <form className="panel" onSubmit={e => { e.preventDefault(); void save(); }}>
    <h2>{mark.month} 월말 평가</h2>
    <div className="closing-fields">
      <label>평가 범위<select disabled={busy} value={included ? "all" : "invested"} onChange={e => setIncluded(e.target.value === "all")}>
        <option value="all">현금 포함</option><option value="invested">투자자산만</option>
      </select></label>
      <label>월말 평가액 (원)<input disabled={busy} inputMode="numeric" pattern="[0-9]+" required value={amount} onChange={e => setAmount(e.target.value)} /></label>
      {!included && <label>별도 예수금 (원)<input disabled={busy} inputMode="numeric" pattern="[0-9]+" value={cash} onChange={e => setCash(e.target.value)} /></label>}
      <label>수익 구분<select disabled={busy} value={confirmed ? "yes" : "no"} onChange={e => setConfirmed(e.target.value === "yes")}>
        <option value="yes">원장 수익·비용 확정</option><option value="no">아직 구분 중</option>
      </select></label>
      <button className="btn primary" disabled={busy}>{busy ? "저장 중…" : "평가액 저장"}</button>
    </div>
    {error && <p role="alert">{error} <button type="button" className="btn" onClick={reload}>입력을 버리고 다시 조회</button></p>}
  </form>;
}
