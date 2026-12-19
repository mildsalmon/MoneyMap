import { MonthSteps } from "./MonthSteps";
import { statisticsToday } from "./statisticsQuery";
import { useMemo, useRef, useState } from "react";
import { Link, useSearchParams, useBlocker } from "react-router-dom";
import { api } from "../api";
import { accountPickerModel } from "./TransactionAccountPicker";
import { req, ApiError } from "../api/core";
import type { Commitment, Details, Outflow, Report, Stage } from "../api/commitments";
import { fmtWon, queryMonth } from "../format";
import { useQuery } from "./scenarios/useQuery";
import "./commitments.css";

const won = (amount: string) => fmtWon(BigInt(amount));
const stages = { payment: "납부", settlement: "현금 결제" };
const sources = { recurring_rule: "반복 규칙", installment: "할부", planned: "예정 거래" };

function showDay(raw: string | null, displayed: string | null) {
  if (!raw) return "결제일 미정";
  const weekend = [0, 6].includes(new Date(raw).getUTCDay());
  return displayed + (weekend ? ` · 주말(익영업일 이월 후보) 원래 날짜 ${raw}` : "");
}

function details(row: Commitment): Details {
  const { title, amount, due_date, settlement_date, account_id, category_id, version } = row;
  return { title, amount, due_date, settlement_date, account_id, category_id, version };
}

type Selection = { day: string; posting: string; stage: Stage; replace?: number };

export function Commitments({ gen }: { gen: number }) {
  const today = statisticsToday();
  const [params, setParams] = useSearchParams();
  const month = queryMonth(params.get("month"), today);
  function setMonth(value: string) {
    const next = new URLSearchParams(params);
    next.set("month", value);
    setParams(next, { replace: true });
  }
  const [asOf, setAsOf] = useState(today);
  const [roll, setRoll] = useState("none");
  const titleInput = useRef<HTMLInputElement>(null);
  function startSchedule() {
    setId(undefined);
    setMessage("");
    requestAnimationFrame(() => titleInput.current?.focus());
  }
  const [id, setId] = useState<number>();
  const [drafts, setDrafts] = useState<Record<string, Partial<Details>>>({});
  const [selections, setSelections] = useState<Record<string, Selection>>({});
  const [amounts, setAmounts] = useState<Record<string, string>>({});
  const [saving, setSaving] = useState(false);
  // A saved due date can move the schedule to another month on this page.
  useBlocker(({ currentLocation, nextLocation }) => saving && currentLocation.pathname !== nextLocation.pathname);
  const accounts = useQuery("commitment-accounts:" + gen, signal => api.accounts(signal));
  const model = useMemo(() => accountPickerModel(accounts.data ?? []), [accounts.data]);
  function accountName(id?: number | null) {
    return id ? model.paths.get(id) ?? `계정 #${id}` : "미정";
  }
  const banks = [...model.available].filter(id => {
    const account = model.byId.get(id);
    return account?.type === "asset" && account.currency === "KRW";
  });
  const [message, setMessage] = useState("");
  const retries = useRef(new Map<string, string>());
  const path = `/commitments?month=${month}&as_of=${asOf}&weekend_rollover=${roll}`;
  const query = useQuery(path + ":" + gen, signal => req<Report>(path, { signal }));
  const data = query.data;
  const row = data?.rows.find(r => r.id === id);
  const key = String(id ?? month);
  const base = row ? details(row) : {
    title: "", amount: "", version: 0, settlement_date: null,
    due_date: month === today.slice(0, 7) ? today : month + "-01",
  };
  // Rebase only user-edited fields on the latest row, retaining the original version for comparison.
  const draft: Details = { ...base, ...drafts[key] };
  const edit = (change: Partial<Details>) => setDrafts({
    ...drafts, [key]: { version: draft.version, ...drafts[key], ...change },
  });
  const selection = selections[key] ?? { day: today, posting: "", stage: "payment" };
  const select = (change: Partial<Selection>) => setSelections({ ...selections, [key]: { ...selection, ...change } });
  const picker = useQuery(`postings:${selection.day}:${gen}:${id}`, signal => id
    ? req<Outflow[]>("/commitments/postings?day=" + selection.day, { signal }) : Promise.resolve([]));
  const options = picker.data?.filter(p => selection.stage === "payment" || p.type === "asset");
  const posting = options?.find(p => String(p.posting_id) === selection.posting);
  const amountKey = [id, selection.stage, selection.replace, posting?.transaction_version, selection.posting].join("/");
  const allocated = amounts[amountKey] ?? "";
  const stale = row && draft.version !== row.version;

  async function save<T extends { id?: number; version: number }>(command: T, action: "details" | "link" | "source") {
    const payload = JSON.stringify(command);
    const request_id = retries.current.get(payload) ?? crypto.randomUUID();
    retries.current.set(payload, request_id);
    setSaving(true);
    setMessage("");
    try {
      const result = await req<{ id: number; version: number }>("/commitments", {
        method: "POST", signal: AbortSignal.timeout(15000), body: JSON.stringify({ ...command, request_id }),
      });
      if (!Number.isSafeInteger(result?.id) || result.id < 1 || (command.id && command.id !== result.id)
        || result.version !== command.version + 1) throw new Error("invalid receipt");
      retries.current.delete(payload);
      if (action === "details") {
        setDrafts(prev => { const next = { ...prev }; delete next[key]; return next; });
        if (draft.due_date !== row?.due_date) {
          setRoll("none");
          setMonth(draft.due_date.slice(0, 7));
        }
      }
      if (action === "link") {
        setAmounts(prev => ({ ...prev, [amountKey]: "" }));
        select({ posting: "", replace: undefined });
        if (drafts[key] && !stale) edit({ version: result.version });
      }
      if (action === "source") setRoll("none");
      setId(result.id);
      setMessage("저장했습니다.");
      query.reload();
    } catch (e) {
      if (!(e instanceof ApiError)) {
        setMessage("저장 결과를 확인하지 못했습니다. 같은 내용으로 다시 시도하세요.");
        return;
      }
      setMessage(e.status === 422 ? "날짜와 원 단위 금액을 확인하세요." : e.message);
      if (e.status === 409) {
        if (typeof e.context.due_date === "string") {
          edit({});
          setRoll("none");
          setMonth(e.context.due_date.slice(0, 7));
        }
        query.reload();
        picker.reload();
        accounts.reload();
      }
    } finally {
      setSaving(false);
    }
  }

  return <section className="commitments">
    <Link className="btn secondary" to="/rules" aria-disabled={saving}>반복 규칙으로</Link>
    <div className="cm-heading">
      <h1>월별 납부 일정</h1>
      <button disabled={!data || saving} className="btn primary" onClick={startSchedule}>납부 일정 작성</button>
    </div>
    {message && <p className="cm-feedback" role="status">{message}</p>}
    <fieldset disabled={saving}>
      <div className="cm-fields">
        <label>조회 월<input type="month" value={month} onChange={e => {
          if (e.target.value) { setMonth(e.target.value); setId(undefined); setMessage(""); }
        }}/></label>
        <MonthSteps month={month} choose={value => { setMonth(value); setId(undefined); setMessage(""); }} />
        <label>연체 기준일<input type="date" value={asOf} onChange={e => e.target.value && setAsOf(e.target.value)}/></label>
        <label>주말 이월<select value={roll} onChange={e => setRoll(e.target.value)}>
          <option value="none">원래 날짜</option><option value="next_business_day">다음 월요일로 표시</option>
        </select></label>
      </div>
      {roll !== "none" && <p>주말만 이월합니다. 공휴일은 반영하지 않으며 저장한 날짜는 그대로 유지합니다.</p>}
      {query.error && <p role="alert">{query.error} <button onClick={query.reload}>다시 조회</button></p>}
      {data && <>
        <div className="cm-fields">
          <div className="panel">마감월 미납액<strong>{won(data.unpaid_total)}</strong></div>
          <div className="panel">연체액<strong>{won(data.overdue_total)}</strong></div>
          <div className="panel">결제일 미정 미결제액<strong>{won(data.unscheduled_settlement_total)}</strong></div>
        </div>
        <section className="panel">
          <h2>결제일별 예상 출금</h2>
          {!Object.keys(data.cash).length && <p>이번 달에 날짜가 정해진 출금이 없습니다.</p>}
          {Object.entries(data.cash).map(([day, amount]) => <p key={day} data-cash={day}>{day} <b>{won(amount)}</b></p>)}
        </section>
        <section className="panel">
          <h2>마감일별 일정</h2>
          {!data.rows.length && <p>이번 달에 마감하는 일정이 없습니다.</p>}
          {data.rows.map(r => <article key={r.id} data-commitment={r.id}>
            <button className="btn secondary" aria-pressed={id === r.id} onClick={() => { setId(r.id); setMessage(""); }}>{r.title}</button>
            <p>예정 {won(r.amount)} · 마감 {showDay(r.due_date, r.display_due)} · {r.overdue && <em>연체 </em>}미납 {won(r.unpaid_remaining)}</p>
            <p>{r.settlement_date && "결제일 "}{showDay(r.settlement_date, r.display_settlement)} · 미결제 {won(r.unsettled_remaining)}</p>
            {r.allocations.some(a => a.needs_relink) && <em>재연결 필요</em>}
          </article>)}
          <button className="btn secondary" onClick={startSchedule}>새 일정</button>
        </section>
        {(!id || row) && <form className="panel" onSubmit={e => {
          e.preventDefault(); void save({ ...draft, id, version: row?.version ?? 0 }, "details");
        }}>
          <h2>{row ? "일정 수정" : "단발 일정 추가"}</h2>
          {stale && <p role="alert">최신본 v{row.version} · {row.title} · {won(row.amount)} · 마감 {row.due_date} · {row.settlement_date ?? "결제일 미정"} · 출금 계정 {accountName(row.account_id)}</p>}
          <div className="cm-fields">
            <label>제목<input ref={titleInput} placeholder="예: 휴대폰 요금" required maxLength={160} value={draft.title} onChange={e => edit({ title: e.target.value })}/></label>
            <label>예정 금액<input inputMode="numeric" required pattern="[0-9]+" value={draft.amount} onChange={e => edit({ amount: e.target.value })}/></label>
            <label>마감일<input type="date" required value={draft.due_date} onChange={e => edit({ due_date: e.target.value })}/></label>
            <label>결제일 (선택)<input type="date" value={draft.settlement_date ?? ""} onChange={e => edit({ settlement_date: e.target.value || null })}/></label>
            {(!row || row.source_kind === "manual") && <label>출금 계정 (선택)
              <select disabled={!accounts.data} value={draft.account_id ?? ""}
                onChange={e => edit({ account_id: Number(e.target.value) || null })}>
                <option value="">미정</option>
                {draft.account_id && !banks.includes(draft.account_id) &&
                  <option disabled value={draft.account_id}>{accountName(draft.account_id)} (기존)</option>}
                {banks.map(id => <option key={id} value={id}>{model.paths.get(id)}</option>)}
              </select>
            </label>}
          </div>
          {!draft.settlement_date && draft.due_date && <button type="button" className="btn secondary"
            onClick={() => edit({ settlement_date: draft.due_date })}>마감일과 같은 날 결제</button>}
          {accounts.error && <p role="alert">{accounts.error} <button type="button" onClick={accounts.reload}>계정 다시 조회</button></p>}
          {(!row || row.source_kind === "manual") && <p>월간 현금표에서 예상 출금을 보려면 결제일과 출금 계정을 지정하세요.</p>}
          <button className="btn primary">{stale ? "최신 버전에 초안 저장" : "일정 저장"}</button>
        </form>}
        {row && <section className="panel">
          <h2>거래 연결 · {row.title}</h2>
          <p>통장에서 바로 납부했다면 같은 출금 분개를 납부와 현금 결제에 각각 연결하세요.</p>
          {row.allocations.map(a => <p key={a.id}>
            {stages[a.stage]} · {a.allocated_date} · 거래 #{a.transaction_id} · {won(a.allocated_amount)}
            {a.needs_relink && <em> 재연결 필요</em>}
            <button className="btn secondary" onClick={() => select({ stage: a.stage, replace: a.id, day: a.allocated_date, posting: "" })}>배분 #{a.id} 교체</button>
          </p>)}
          {selection.replace && <p>배분 #{selection.replace} 교체 중 <button onClick={() => select({replace: undefined})}>교체 취소</button></p>}
          <div className="cm-fields">
            <label>단계<select value={selection.stage} disabled={!!selection.replace} onChange={e => select({ stage: e.target.value as Stage, posting: "" })}>
              <option value="payment">납부</option><option value="settlement">현금 결제</option>
            </select></label>
            <label>거래일<input type="date" value={selection.day} onChange={e => e.target.value && select({day: e.target.value, posting: ""})}/></label>
            <label>출금 분개<select value={posting ? selection.posting : ""} onChange={e => select({posting: e.target.value})}>
              <option value="">선택</option>
              {options?.map(p => <option key={p.posting_id} value={p.posting_id}>#{p.transaction_id} {p.description} · {p.account} {won(p.amount)} · 분개 {p.posting_id}{p.source_rule_id && " · 자동 기장"}</option>)}
            </select></label>
            <label>배분 금액<input inputMode="numeric" value={allocated} disabled={!posting} onChange={e => setAmounts({...amounts, [amountKey]: e.target.value})}/></label>
          </div>
          {picker.error && <p role="alert">{picker.error} <button onClick={picker.reload}>다시 조회</button></p>}
          {options?.length === 0 && <p>이 날짜에 연결할 수 있는 출금 분개가 없습니다.</p>}
          <button className="btn primary" disabled={!posting || !/^[0-9]+$/.test(allocated)} onClick={() => posting && save({
            id, version: row.version, stage: selection.stage, replace_id: selection.replace,
            transaction_id: posting.transaction_id, transaction_version: posting.transaction_version,
            posting_id: posting.posting_id, allocated_amount: allocated,
          }, "link")}>거래 연결</button>
        </section>}
        {!!data.candidates.length && <section className="panel">
          <h2>이번 달 일정 후보</h2>
          <p>원래 마감일 기준입니다. 선택한 일정만 합계에 반영합니다. 결제일은 직접 지정하세요.</p>
          {data.candidates.map(group => <article key={group.token}>
            {group.needs_projection_decision
              ? <p>중복 보류 · <Link to="/installments">할부 관리</Link>에서 카드 청구액에 포함할지 확인하세요.</p>
              : group.status === "pending_duplicate" && <p>중복 보류 · {group.options.length > 1
                ? "하나만 선택하세요." : "기존 청구와 별도인 경우에만 확정하세요."}</p>}
            {group.options.map(o => {
              const label = `${sources[o.kind]} #${o.source_id} · ${o.due_date} · ${o.title} · ${won(o.amount)}`;
              return group.needs_projection_decision ? <p key={o.key}>{label}</p> :
                <button className="btn secondary" key={o.key} onClick={() =>
                  save({ version: 0, month, token: group.token, source_key: o.key }, "source")}>
                  {label} 확정
                </button>;
            })}
          </article>)}
        </section>}
      </>}
    </fieldset>
  </section>;
}
