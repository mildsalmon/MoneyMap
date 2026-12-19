import { useMemo, useRef, useState } from "react";
import { Accounts } from "./Accounts";
import { Link, useBlocker, useSearchParams } from "react-router-dom";
import { ArrowRight, CheckCircle2 } from "lucide-react";
import { api, ApiError, type AccountType } from "../api";
import type { ViewProps } from "../App";
import { fmtWon } from "../format";
import { accountPickerModel } from "./TransactionAccountPicker";
import { useQuery } from "./scenarios/useQuery";
import { statisticsToday } from "./statisticsQuery";
import { validHistoryDate } from "./historyQueryState";
import { amountInput, amountValue } from "./transactionInputState";
import "./quick.css";

const modes = {
  expense: { label: "지출", from: "결제 수단", to: "지출 항목", source: ["asset", "liability"], target: ["expense"], hint: "점심 식사" },
  income: { label: "수입", from: "수입 종류", to: "받은 통장", source: ["income"], target: ["asset"], hint: "월급" },
  transfer: { label: "이체", from: "보낸 통장", to: "받은 통장", source: ["asset"], target: ["asset"], hint: "적금" },
  repay: { label: "상환", from: "출금 통장", to: "갚은 부채", source: ["asset"], target: ["liability"], hint: "카드 대금" },
} as const;
type Mode = keyof typeof modes;
const keys = Object.keys(modes) as Mode[];

export function QuickEntry(props: ViewProps) {
  const { gen, refresh } = props;
  const [params, setParams] = useSearchParams();
  const requested = params.get("type");
  const salary = requested === "salary";
  const [mode, setMode] = useState<Mode>(salary ? "income" : keys.find(k => k === requested) ?? "expense");
  const [day, setDay] = useState(statisticsToday);
  const [text, setText] = useState(salary ? "월급" : "");
  const [amount, setAmount] = useState("");
  const [from, setFrom] = useState(0);
  const [to, setTo] = useState(0);
  const [error, setError] = useState("");
  const [uncertain, setUncertain] = useState(false);
  const [saving, setSaving] = useState(false);
  const lock = useRef(false);
  const [saved, setSaved] = useState<number>();
  useBlocker(() => lock.current);
  const validDay = validHistoryDate(day);
  const accounts = useQuery(day + ":" + gen, signal => validDay ? api.datedAccounts(day, signal) : Promise.resolve([]));
  const model = useMemo(() => accountPickerModel(accounts.data ?? []), [accounts.data]);
  const eligible = (types: readonly AccountType[]) => [...model.available].filter(id => {
    const account = model.byId.get(id)!;
    return account.currency === "KRW" && types.includes(account.type);
  });
  const spec = modes[mode];
  const sources = eligible(spec.source), targets = eligible(spec.target);
  const value = /^\d{1,3}(,\d{3})*$/.test(amount) ? amountValue(amount) : NaN;
  const valid = validDay && sources.includes(from) && targets.includes(to) && from !== to && value > 0;
  const history = "/transactions?start=" + day + "&end=" + day;
  async function submit() {
    if (!valid || uncertain || lock.current || saved) return;
    lock.current = true;
    setSaving(true);
    setError("");
    try {
      const transaction = await api.createTransaction({
        date: day, description: text.trim() || spec.label,
        postings: [{ account_id: to, amount: value }, { account_id: from, amount: -value }],
      }, AbortSignal.timeout(15_000));
      if (!Number.isSafeInteger(transaction.id) || transaction.id <= 0) throw new Error();
      setSaved(transaction.id);
      refresh();
    } catch (e) {
      if (e instanceof ApiError && e.status >= 400 && e.status < 500) setError(e.message);
      else {
        setUncertain(true);
        setError("저장 결과를 받지 못했어요. 다시 입력하기 전에 이날 거래를 확인하세요.");
      }
    } finally { setSaving(false); lock.current = false; }
  }
  function picker(label: string, ids: number[], current: number, select: (v: number) => void) {
    return <label>{label}
      <select value={ids.includes(current) ? current : ""} onChange={e => select(Number(e.target.value))}>
        <option value="">선택하세요</option>
        {ids.map(id => <option key={id} value={id}>{model.paths.get(id)}</option>)}
      </select>
    </label>;
  }
  const setup = [...spec.source, ...spec.target].find(type => type === params.get("setup"));
  if (setup) return <>
    <button className="btn primary" onClick={() => {
      const next = new URLSearchParams(params);
      next.delete("setup");
      setParams(next, { replace: true });
    }}>작성 중인 거래로 돌아가기</button>
    <Accounts key={setup} {...props} initialType={setup} />
  </>;
  const setupParams = new URLSearchParams(params);
  setupParams.set("setup", !sources.length ? spec.source[0] : spec.target[0]);
  return <section className="quick panel">
    <div className="quick-title"><h1>간편 기록</h1><Link to="/transactions/new">여러 항목으로 나눠 입력</Link></div>
    {saved ? <div className="quick-receipt">
      <CheckCircle2 size={36} />
      <h2>{text.trim() || spec.label} · {fmtWon(value)}</h2>
      <p role="status">{day}에 {spec.label} 거래를 저장했어요.</p>
      {mode === "income" && <Link className="btn primary" to={"/transactions/salaries?transaction_id=" + saved}>이 입금에 급여 명세 작성</Link>}
      {mode === "repay" && <Link to="/accounts/reconciliation/loans">대출 계약에 연결하기</Link>}
      <Link to={history}>이날 거래 확인</Link>
      <button className="btn secondary" onClick={() => { setSaved(undefined); setAmount(""); setText(""); setFrom(0); setTo(0); }}>한 건 더 기록</button>
    </div> : <form onSubmit={event => { event.preventDefault(); void submit(); }}>
      <fieldset disabled={saving || uncertain}>
        <div className="quick-tabs">{keys.map(key => <button type="button" key={key} aria-pressed={key === mode}
          onClick={() => {
            if (key === mode) return;
            setMode(key); setFrom(0); setTo(0); setError("");
            if (salary && text === "월급") setText("");
          }}>{modes[key].label}</button>)}</div>
        {mode === "repay" && <p>원금만 갚은 금액을 적으세요. 이자도 냈다면 위의 ‘여러 항목으로 나눠 입력’을 이용하세요.</p>}
        <label>금액 (원)<input inputMode="numeric" placeholder="0" value={amount}
          onChange={e => setAmount(amountInput(e.target.value))} /></label>
        {amount && !(value > 0) && <p role="alert">0보다 큰 원 단위 숫자로 입력하세요.</p>}
        <div className="quick-grid">
          {picker(spec.from, sources, from, setFrom)}
          {picker(spec.to, targets, to, setTo)}
        </div>
        {validDay && accounts.data && (!sources.length || !targets.length) &&
          <Link replace to={{ search: setupParams.toString() }}>{!sources.length ? spec.from : spec.to}에 쓸 원화 계정 만들기 →</Link>}
        {mode === "transfer" && sources.length === 1 && <Link replace to={{ search: setupParams.toString() }}>이체할 통장 한 개 더 만들기 →</Link>}
        {!validDay && <p role="alert">거래 날짜를 입력하세요.</p>}
        {from !== 0 && from === to && <p role="alert">서로 다른 통장을 고르세요.</p>}
        <div className="quick-grid">
          <label>거래 날짜<input type="date" value={day} onChange={e => setDay(e.target.value)} /></label>
          <label>내역 (선택)<input placeholder={spec.hint} value={text} maxLength={100} onChange={e => setText(e.target.value)} /></label>
        </div>
        {valid && <div className="quick-preview" aria-live="polite">
          {model.byId.get(from)?.name}<ArrowRight size={16} />{model.byId.get(to)?.name}<strong>{fmtWon(value)}</strong>
        </div>}
        {error && <p role="alert">{error}</p>}
        <button className="btn primary" disabled={!valid}>{saving ? "저장 중…" : spec.label + " 저장"}</button>
      </fieldset>
      {uncertain && <Link to={history}>이날 거래 확인</Link>}
      {accounts.error && <p role="alert">계정을 불러오지 못했어요. <button type="button" onClick={accounts.reload}>다시 조회</button></p>}
    </form>}
  </section>;
}
