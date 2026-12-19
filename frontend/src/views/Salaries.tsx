import { Component, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { req, ApiError } from "../api/core";
import { fmtWon, fmtDelta } from "../format";
import { useQuery } from "./scenarios/useQuery";
import "./salaries.css";

type Item = { name: string; kind: "earning" | "deduction"; amount: string };
type Deposit = {
  posting_id: number; transaction_id: number; transaction_version: string;
  date: string; description: string; account: string; amount: string;
};
type Statement = {
  id: number; version: number; pay_month: string; transaction_id: number; posting_id: number;
  date: string | null; deposit_month: string | null; description: string | null; account: string | null;
  actual: string | null; net: string; difference: string | null; items: Item[]; needs_relink: boolean;
};
type Report = {
  rows: Statement[]; deposits: Deposit[];
  months: { month: string; actual: string; delta: string | null }[];
};

class SalaryBoundary extends Component<{ children: ReactNode }> {
  state = { failed: false };
  static getDerivedStateFromError() { return { failed: true }; }
  render() {
    return this.state.failed ? <p role="alert">급여표 응답을 확인할 수 없습니다.</p> : this.props.children;
  }
}

export function Salaries({ gen }: { gen: number }) {
  const location = useLocation();
  const search = new URLSearchParams(location.search);
  const transaction = search.get("transaction_id");
  search.delete("transaction_id");
  return <div className="salary">
    <Link to={"/transactions?" + search}>거래 내역으로</Link>
    <h1>월별 급여표</h1>
    <SalaryBoundary key={location.key}>
      <SalaryReport gen={gen} transaction={transaction} historySearch={search.toString()} />
    </SalaryBoundary>
  </div>;
}

function SalaryReport({ gen, transaction, historySearch }: { gen: number; transaction: string | null; historySearch: string }) {
  const navigate = useNavigate();
  const [axis, setAxis] = useState("pay_month");
  const params = new URLSearchParams({ axis });
  if (transaction) params.set("transaction_id", transaction);
  const [attempt, setAttempt] = useState(0);
  const { data, error, reload } = useQuery(`${gen}:${attempt}:${params}`,
    signal => req<Report>("/salaries?" + params, { signal }));
  const savedId = useLocation().state?.salarySavedId;
  const saved = data?.rows.find(row => row.id === savedId && !row.needs_relink);
  const depositMonth = saved?.deposit_month;
  const editing = !!transaction && !!data?.deposits.length;
  return <>
    {(!savedId || data) && <Link className="allocation-link"
      to={depositMonth ? "/statistics/allocations?month=" + depositMonth : "/statistics/allocations"}>월 배분표</Link>}
    {depositMonth && <span> · {depositMonth} 입금 기준</span>}
    {transaction && <SalaryEditor data={data} refresh={() => setAttempt(n => n + 1)}
      done={id => navigate("/transactions/salaries?" + historySearch, { replace: true, state: { salarySavedId: id } })} />}
    {error && <p role="alert">급여표를 불러오지 못했습니다. <button className="btn secondary" onClick={reload}>다시 조회</button></p>}
    {!data && !error && <p>급여표를 불러오는 중입니다.</p>}
    {data && saved && <p role="status">급여 명세를 저장했습니다.</p>}
    {data && <section>
      <h2>월별 입금 실적</h2>
      <label>집계 기준 <select value={axis} onChange={e => setAxis(e.target.value)} disabled={editing}>
        <option value="pay_month">귀속월</option><option value="deposit_month">입금월</option>
      </select></label>
      {editing && <Link to={"/transactions/salaries?" + historySearch}>편집을 닫고 집계 기준 변경</Link>}
      <p>연결된 입금만 합산합니다. 전월 입금 기록이 없으면 차이를 표시하지 않습니다.</p>
      {data.months.length ? <div className="table-scroll"><table className="ledger" aria-label="월별 입금 실적">
        <thead><tr><th>{axis === "pay_month" ? "귀속월" : "입금월"}</th><th className="num">실제 입금</th><th className="num">전월 대비</th></tr></thead>
        <tbody>{data.months.map(m => <tr key={m.month}><td>{m.month}</td><td className="num">{fmtWon(BigInt(m.actual))}</td>
          <td className="num">{m.delta === null ? "—" : fmtDelta(BigInt(m.delta))}</td></tr>)}</tbody>
      </table></div> : <p>거래 내역에서 입금 거래의 ‘급여 연결’을 선택하세요.</p>}
    </section>}
    {data && <h2>입금별 구성 내역</h2>}
    {data?.rows.map(r => <article key={r.id} data-salary-id={r.id}>
      <strong>귀속 {r.pay_month} · 명세 #{r.id}</strong>
      {r.needs_relink ? <p><strong>재연결 필요</strong> · 거래 내역에서 새 입금의 ‘급여 연결’을 누르고 이 명세를 선택하세요.</p>
        : <p>{r.date} 입금 {fmtWon(BigInt(r.actual!))} · {r.account} · {r.description}
          {r.deposit_month !== r.pay_month && <span className="badge">입금월과 귀속월이 다릅니다</span>}</p>}
      <ul>{r.items.map((i, n) => <li key={n}>{i.kind === "earning" ? "지급" : "공제"} · {i.name} {fmtWon(BigInt(i.amount))}</li>)}</ul>
      <p>구성 순액 {fmtWon(BigInt(r.net))} · 구성 차이 {difference(r.difference)}</p>
      <small>거래 #{r.transaction_id} · 분개 #{r.posting_id}</small>
      {r.deposit_month && !r.needs_relink && <div><Link className="allocation-link"
        to={"/statistics/allocations?month=" + r.deposit_month}>{r.deposit_month} 입금 배분 보기</Link></div>}
    </article>)}
  </>;
}

function difference(value: string | null) {
  if (value === null) return "—";
  const n = BigInt(value);
  return n < 0n ? fmtWon(-n) + " 부족" : n > 0n ? fmtWon(n) + " 초과" : fmtWon(0);
}

type Draft = {
  month: string; items: Item[]; transactionVersion: string; version: number; id?: number;
  error?: string; conflict?: boolean;
};

// Keep this component mounted while a new snapshot loads. Never apply a
// draft to another posting or relink target when the selected leg vanishes.
function SalaryEditor({ data, refresh, done }: { data?: Report; refresh: () => void; done: (id: number) => void }) {
  const [posting, setPosting] = useState<number>();
  const [relink, setRelink] = useState<number>();
  const [drafts, setDrafts] = useState<Record<string, Draft>>({});
  const [busy, setBusy] = useState(false);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  const last = useRef<{ payload: string; key: string } | undefined>(undefined);
  if (!data) return null;
  const selected = posting ?? data.deposits[0]?.posting_id;
  const deposit = data.deposits.find(p => p.posting_id === selected);
  const existing = data.rows.find(r => !r.needs_relink && r.posting_id === selected);
  const pending = data.rows.filter(r => r.needs_relink);
  const statement = relink ? data.rows.find(r => r.id === relink) : existing;
  const key = selected + ":" + (relink ?? "current");
  const draft: Draft = drafts[key] ?? {
    month: statement?.pay_month ?? deposit?.date.slice(0, 7) ?? "",
    items: statement?.items ?? [{ name: "", kind: "earning", amount: "" }],
    transactionVersion: deposit?.transaction_version ?? "",
    version: statement?.version ?? 0, id: statement?.id,
  };
  const { month, items } = draft;
  const unavailable = !deposit || (!!relink && (!statement?.needs_relink || !!existing));
  const changed = draft.conflict || draft.transactionVersion !== deposit?.transaction_version
    || draft.version !== (statement?.version ?? 0) || draft.id !== statement?.id;
  function update(patch: Partial<Draft>) {
    setPosting(selected);
    setDrafts(previous => ({ ...previous, [key]: { ...draft, ...patch } }));
  }
  function setItems(next: Item[]) {
    update({ items: next });
  }
  function change(index: number, patch: Partial<Item>) {
    setItems(items.map((item, i) => index === i ? { ...item, ...patch } : item));
  }
  async function submit(e: FormEvent) {
    e.preventDefault();
    if (busy || unavailable || !deposit) return;
    const body = { id: statement?.id, version: statement?.version ?? 0, pay_month: month, items,
      transaction_id: deposit.transaction_id, posting_id: deposit.posting_id,
      transaction_version: deposit.transaction_version, currency: "KRW" };
    const payload = JSON.stringify(body);
    if (last.current?.payload !== payload) last.current = { payload, key: crypto.randomUUID() };
    setBusy(true);
    update({ error: undefined });
    try {
      const receipt = await req<{ id: number; version: number }>("/salaries", {
        method: "POST", body: JSON.stringify({ ...body, request_id: last.current.key }),
        signal: AbortSignal.timeout(15_000),
      });
      if (!Number.isSafeInteger(receipt.id) || receipt.id <= 0 || (body.id && receipt.id !== body.id)
        || receipt.version !== body.version + 1) throw new Error("급여 저장 응답을 확인할 수 없습니다");
      if (alive.current) done(receipt.id);
    } catch (err) {
      if (!alive.current) return;
      setBusy(false);
      const conflict = err instanceof ApiError && err.status === 409;
      const error = err instanceof ApiError ? err.status === 422 ? "귀속월과 항목명, 양의 정수 금액을 확인하세요." : err.message
        : "저장 결과를 확인하지 못했습니다. 같은 내용으로 다시 저장하거나 급여표를 확인하세요.";
      update({ conflict: conflict || draft.conflict, error });
      if (conflict) refresh();
    }
  }
  if (!deposit && !drafts[key] && !data.deposits.length) {
    return <p role="alert">이 거래에서 연결할 수 있는 원화 입금 분개가 없습니다.</p>;
  }
  return <section>
    <h2>입금과 급여 명세 연결</h2>
    <label>입금 분개 <select disabled={busy} value={selected} onChange={e => {
      setPosting(Number(e.target.value)); setRelink(undefined);
    }}>
      {!deposit && <option disabled value={selected}>연결 해제된 분개 #{selected}</option>}
      {data.deposits.map(p => <option key={p.posting_id} value={p.posting_id}>
        {p.date} · {p.account} · {fmtWon(BigInt(p.amount))} · 분개 #{p.posting_id}
      </option>)}
    </select></label>
    {deposit && <p>{deposit.description} · 거래 #{deposit.transaction_id}</p>}
    {deposit && (relink || (!existing && pending.length > 0)) && <label>연결할 명세 <select disabled={busy}
      value={relink ?? ""} onChange={e => { setPosting(selected); setRelink(Number(e.target.value) || undefined); }}>
      <option value="">{existing ? "현재 연결된 명세" : "새 명세"}</option>
      {relink && unavailable && <option disabled value={relink}>연결할 수 없는 명세 #{relink}</option>}
      {!existing && pending.map(r => <option key={r.id} value={r.id}>{r.pay_month} · {fmtWon(BigInt(r.net))} · 명세 #{r.id}</option>)}
    </select></label>}
    {(unavailable || changed || draft.error) && <div role="alert">
      {draft.error}
      {unavailable ? <p>선택한 입금이나 명세를 연결할 수 없습니다. 작성한 초안은 아래에 남겨 두었습니다.</p>
        : changed && <>
          <p>최신 입금 {deposit.date} · {fmtWon(BigInt(deposit.amount))}. 아래 초안과 비교한 뒤 저장하세요.</p>
          {statement && <p>최신 명세 #{statement.id} · {statement.pay_month} · {statement.items.map(i =>
            (i.kind === "earning" ? "지급 " : "공제 ") + i.name + " " + fmtWon(BigInt(i.amount))).join(" · ")}</p>}
        </>}
    </div>}
    <form onSubmit={submit}>
      <fieldset disabled={busy || unavailable}>
        <legend>{statement ? "명세 #" + statement.id : "새 명세"}</legend>
        <label>귀속월 <input type="month" required value={month} onChange={e => update({ month: e.target.value })} /></label>
        {items.map((item, i) => <div className="salary-item" key={i}>
          <select aria-label={"구분 " + (i + 1)} value={item.kind} onChange={e => change(i, { kind: e.target.value as Item["kind"] })}>
            <option value="earning">지급</option><option value="deduction">공제</option>
          </select>
          <input aria-label={"항목명 " + (i + 1)} placeholder="항목명" required maxLength={100} value={item.name} onChange={e => change(i, { name: e.target.value })} />
          <input aria-label={"금액 " + (i + 1)} placeholder="금액(원)" required inputMode="numeric" pattern="[1-9][0-9]*" maxLength={19}
            value={item.amount} onChange={e => change(i, { amount: e.target.value })} />
          <button type="button" className="btn secondary" disabled={items.length === 1} onClick={() => setItems(items.filter((_, n) => n !== i))}>제거</button>
        </div>)}
        <div className="salary-buttons">
          {(["earning", "deduction"] as const).map(kind => <button key={kind} className="btn secondary" type="button" disabled={items.length >= 100}
            onClick={() => setItems([...items, { kind, name: "", amount: "" }])}>{kind === "earning" ? "지급" : "공제"} 추가</button>)}
          <button className="btn primary">{changed && !unavailable ? "최신본에 내 초안 저장" : "명세 저장"}</button>
        </div>
      </fieldset>
    </form>
  </section>;
}
