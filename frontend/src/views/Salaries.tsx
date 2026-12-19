import { SalaryPicker, type Deposit } from "./SalaryPicker";
import { Component, useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { Link, useLocation, useNavigate } from "react-router-dom";
import { req, ApiError } from "../api/core";
import { fmtWon, fmtDelta, queryMonth } from "../format";
import { useQuery } from "./scenarios/useQuery";
import "./salaries.css";

type Item = { name: string; kind: "earning" | "deduction"; amount: string };
type Statement = {
  id: number; version: number; pay_month: string; transaction_id: number; posting_id: number;
  date: string | null; deposit_month: string | null; description: string | null; account: string | null;
  account_id: number | null; account_path: string | null;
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
  const page = useRef<HTMLDivElement>(null);
  useEffect(() => { page.current?.closest("main")?.scrollTo(0, 0); }, [location.key]);
  const search = new URLSearchParams(location.search);
  const transaction = search.get("transaction_id");
  search.delete("transaction_id");
  const pick = queryMonth(search.get("pick"), "");
  search.delete("pick");
  return <div className="salary" ref={page}>
    <SalaryBoundary key={location.key}>
      <SalaryReport pick={pick} gen={gen} transaction={transaction} historySearch={search.toString()} />
    </SalaryBoundary>
  </div>;
}

function SalaryReport({ gen, transaction, historySearch, pick }: { pick: string; gen: number; transaction: string | null; historySearch: string }) {
  const navigate = useNavigate();
  const [axis, setAxis] = useState("pay_month");
  const params = new URLSearchParams({ axis });
  if (transaction) params.set("transaction_id", transaction);
  const [attempt, setAttempt] = useState(0);
  const { data, error, reload } = useQuery(`${gen}:${attempt}:${params}`,
    signal => req<Report>("/salaries?" + params, { signal }));
  const { state } = useLocation();
  const savedId = state?.salarySavedId;
  const [picking, setPicking] = useState(!!pick && !transaction);
  function open(d: Pick<Deposit, "posting_id" | "transaction_id">) {
    const params = new URLSearchParams(historySearch);
    params.set("transaction_id", String(d.transaction_id));
    navigate("/transactions/salaries?" + params, { state: { posting: d.posting_id } });
  }
  const recent = data?.months[0];
  const peak = data?.months.reduce((max, m) => BigInt(m.actual) > max ? BigInt(m.actual) : max, 1n) ?? 1n;
  const saved = data?.rows.find(row => row.id === savedId && !row.needs_relink);
  const depositMonth = saved?.deposit_month ??
    data?.rows.find(r => r.deposit_month && !r.needs_relink)?.deposit_month;
  const editing = !!transaction && !!data?.deposits.length;
  return <>
    <div className="salary-heading">
      <h1>월별 급여표</h1>
      {transaction && <Link to={"/transactions/salaries?" + historySearch}>편집 닫기</Link>}
      {!transaction && <button className="btn primary" aria-expanded={picking} onClick={() => setPicking(!picking)}>
        {picking ? "선택 닫기" : "월급 등록"}
      </button>}
    </div>
    {picking && <SalaryPicker initialMonth={pick} gen={gen} choose={open} />}
    <div className="salary-buttons">
      <Link to={"/transactions?" + historySearch}>거래 내역으로</Link>
      {(!savedId || data) && <Link className="allocation-link"
        to={depositMonth ? "/statistics/allocations?month=" + depositMonth : "/statistics/allocations"}>월 배분표</Link>}
      {depositMonth && !transaction && <span> · {depositMonth} 입금 기준</span>}
    </div>
    {transaction && <SalaryEditor initialPosting={state?.posting} data={data} refresh={() => setAttempt(n => n + 1)}
      done={id => navigate("/transactions/salaries?" + historySearch, { replace: true, state: { salarySavedId: id } })} />}
    {error && <p role="alert">급여표를 불러오지 못했습니다. <button className="btn secondary" onClick={reload}>다시 조회</button></p>}
    {!data && !error && <p>급여표를 불러오는 중입니다.</p>}
    {data && saved && <p role="status">급여 명세를 저장했습니다.</p>}
    {data && <section className="panel">
      {recent && !transaction && <div className="salary-total">
        <span>{recent.month} · {axis === "pay_month" ? "귀속월" : "입금월"} 기준 실수령액</span>
        <strong>{fmtWon(BigInt(recent.actual))}</strong>
        {recent.delta !== null && <span>지난달보다 {fmtDelta(BigInt(recent.delta))}</span>}
      </div>}
      <h2>월별 입금 실적</h2>
      <label>집계 기준 <select value={axis} onChange={e => setAxis(e.target.value)} disabled={editing}>
        <option value="pay_month">귀속월</option><option value="deposit_month">입금월</option>
      </select></label>
      {editing && <Link to={"/transactions/salaries?" + historySearch}>편집을 닫고 집계 기준 변경</Link>}
      <p>귀속월은 일한 달, 입금월은 통장에 돈이 들어온 달이에요. 연결한 월급만 합산해요.</p>
      {data.months.length ? <div className="table-scroll"><table className="ledger" aria-label="월별 입금 실적">
        <thead><tr><th>{axis === "pay_month" ? "귀속월" : "입금월"}</th><th className="num">실제 입금</th><th className="num">전월 대비</th></tr></thead>
        <tbody>{data.months.map(m => <tr key={m.month}><td>{m.month}</td><td className="num"><span className="pay-bar" style={{ width: Number(BigInt(m.actual) * 100n / peak) + "%" }} />{fmtWon(BigInt(m.actual))}</td>
          <td className="num">{m.delta === null ? "—" : fmtDelta(BigInt(m.delta))}</td></tr>)}</tbody>
      </table></div> : <p>아직 연결한 급여가 없어요. 월급 등록에서 통장 입금을 선택하세요.</p>}
    </section>}
    {!!data?.rows.length && <h2>입금별 구성 내역</h2>}
    {data?.rows.map(r => <article className="panel" key={r.id} data-salary-id={r.id}>
      <div className="salary-heading"><strong>{r.pay_month} 급여</strong>
        {!transaction && !r.needs_relink && <button className="btn secondary" onClick={() => open(r)}>명세 수정</button>}
      </div>
      {r.needs_relink ? <p><strong>재연결 필요</strong> · 월급 등록에서 새 입금을 고르고 이 명세를 선택하세요.</p>
        : <p>{r.date} 입금 {fmtWon(BigInt(r.actual!))} · {r.account_path ?? r.account} · {r.description}
          {r.deposit_month !== r.pay_month && <span className="badge">입금월과 귀속월이 다릅니다</span>}</p>}
      <ul>{r.items.map((i, n) => <li key={n}>{i.kind === "earning" ? "지급" : "공제"} · {i.name} {fmtWon(BigInt(i.amount))}</li>)}</ul>
      <p>구성 순액 {fmtWon(BigInt(r.net))} · 구성 차이 {difference(r.difference)}</p>
      {r.difference !== null && <span className={r.difference === "0" ? "pay-match" : "pay-check"}>
        {r.difference === "0" ? "실수령액이 입금액과 같아요" : "명세의 지급액과 공제액을 확인하세요"}
      </span>}
      <details><summary>기록 번호 보기</summary>명세 #{r.id} · 거래 #{r.transaction_id} · 분개 #{r.posting_id}</details>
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
function SalaryEditor({ data, refresh, done, initialPosting }: { initialPosting?: number; data?: Report; refresh: () => void; done: (id: number) => void }) {
  const [posting, setPosting] = useState<number | undefined>(initialPosting);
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
  const complete = items.every(i => /^[1-9][0-9]{0,18}$/.test(i.amount));
  const net = complete ? items.reduce((total, i) => total + (i.kind === "earning" ? 1n : -1n) * BigInt(i.amount), 0n) : null;
  const gap = net !== null && deposit ? net - BigInt(deposit.amount) : null;
  const blank = !statement && items.length === 1 && !items[0].name && !items[0].amount;
  const prior = deposit?.account_id && data.rows.find(r =>
    !r.needs_relink && r.pay_month < month && r.account_id === deposit.account_id);
  return <section className="panel">
    <h2>{statement ? "급여 명세 수정" : "입금과 급여 명세 연결"}</h2>
    <label>월급 받은 통장 <select aria-label="입금 분개 · 월급 받은 통장" disabled={busy} value={selected} onChange={e => {
      setPosting(Number(e.target.value)); setRelink(undefined);
    }}>
      {!deposit && <option disabled value={selected}>연결 해제된 분개 #{selected}</option>}
      {data.deposits.map(p => <option key={p.posting_id} value={p.posting_id}>
        {p.account_path ?? p.account} · {fmtWon(BigInt(p.amount))}{data.deposits.length > 1 && " · #" + p.posting_id}
      </option>)}
    </select></label>
    {deposit && <p>{deposit.date} · {deposit.description} · 입금액 {fmtWon(BigInt(deposit.amount))}</p>}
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
        {blank && deposit && <div className="salary-buttons">
          <button type="button" className="btn secondary" onClick={() => setItems([{ name: "실수령액", kind: "earning", amount: deposit.amount }])}>입금액으로 채우기</button>
          {prior && <button type="button" className="btn secondary" onClick={() => setItems(prior.items)}>{prior.pay_month} 명세 불러오기</button>}
        </div>}
        {items.map((item, i) => <div className="salary-item" key={i}>
          <select aria-label={"구분 " + (i + 1)} value={item.kind} onChange={e => change(i, { kind: e.target.value as Item["kind"] })}>
            <option value="earning">지급</option><option value="deduction">공제</option>
          </select>
          <input aria-label={"항목명 " + (i + 1)} placeholder="항목명" required maxLength={100} value={item.name} onChange={e => change(i, { name: e.target.value })} />
          <input aria-label={"금액 " + (i + 1)} placeholder="금액(원)" required inputMode="numeric" pattern="[1-9][0-9]*" maxLength={19}
            value={item.amount} onChange={e => change(i, { amount: e.target.value })} />
          <button type="button" className="btn secondary" disabled={items.length === 1} onClick={() => setItems(items.filter((_, n) => n !== i))}>제거</button>
        </div>)}
        {gap !== null && net !== null && <div className="pay-preview" aria-live="polite">
          <strong>실수령액 {fmtWon(net)}</strong>
          <span className={gap === 0n ? "pay-match" : "pay-check"}>{gap === 0n ? "입금액과 일치해요" :
            "입금액보다 " + fmtWon(gap < 0n ? -gap : gap) + (gap > 0n ? " 많아요" : " 적어요")}</span>
        </div>}
        <div className="salary-buttons">
          {(["earning", "deduction"] as const).map(kind => <button key={kind} className="btn secondary" type="button" disabled={items.length >= 100}
            onClick={() => setItems([...items, { kind, name: "", amount: "" }])}>{kind === "earning" ? "지급" : "공제"} 추가</button>)}
          <button className="btn primary">{changed && !unavailable ? "최신본에 내 초안 저장" : "명세 저장"}</button>
        </div>
      </fieldset>
    </form>
  </section>;
}
