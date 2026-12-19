import { useEffect, useMemo, useRef, useState } from 'react';
import { Link, useBlocker, useSearchParams } from 'react-router-dom';
import { ApiError, req } from '../api/core';
import { kinds, loadLoans, type Account, type Entry, type Loan, type Posting, type Report } from '../api/loans';
import { fmtWon, todayIso } from '../format';
import { validHistoryDate } from './historyQueryState';
import { AccountHistoryLink } from './AccountHistoryLink';
import { useQuery } from './scenarios/useQuery';
import './loans.css';

const won = (amount: string | null) => amount === null ? '—' : fmtWon(BigInt(amount));
const modes = { contract: '계약', rate: '금리', statement: '명세', allocate: '분개 배분' };
const actions = { contract: '계약 수정', rate: '금리 추가', statement: '명세 추가', allocate: '분개 연결' };
type Mode = keyof typeof modes;
type Draft = { action: Mode; key?: string; id?: number; version: number; fields: Record<string, string> };
type Command = { request_id: string; id?: number; version: number; change: object };
const pendingKey = 'moneymap.loans.pending';

function recover(): Command | undefined {
  try {
    const value = JSON.parse(sessionStorage.getItem(pendingKey) ?? 'null');
    if (typeof value?.request_id === 'string' && Number.isSafeInteger(value.version) && value.change) return value;
  } catch { return undefined; }
}
const postingKey = (row: Posting) => `${row.posting_id}:${row.transaction_version}`;

export function useLoans(day: string, gen: number, postings: boolean) {
  return useQuery(`loans:${day}:${gen}:${postings}`, signal => loadLoans(day, postings, signal));
}

export function AccountDebt({ account }: { account: Account }) {
  return <section className="panel loan-account">
    <h2>{account.name} · 계약 대사</h2>
    {account.grouped && <p><strong>계정 그룹화됨 · 말단 부채 계정으로 이전 필요</strong> 원장 잔액에는 이 계정에 직접 기장한 금액만 포함합니다.</p>}
    <dl className="loan-metrics">
      <div><dt>계정 원장 부채 잔액</dt> <dd>{won(account.ledger_balance)}</dd></div>
      <div><dt>소속 계약 기말 원금 합계</dt> <dd>{won(account.contract_total)}</dd></div>
      <div><dt>미배분 잔액</dt> <dd>{won(account.unallocated)}</dd></div>
    </dl>
    <p>미배분 잔액은 원장 부채에서 계약 원금 합계를 뺀 값입니다. 차액은 자동 배분하지 않습니다.</p>
  </section>;
}

function defaults(draft: Draft, loan: Loan | undefined, day: string): Record<string, string> {
  const key = draft.key;
  switch (draft.action) {
    case 'contract': return { name: loan?.name ?? '', account: String(loan?.account_id ?? ''),
      opening: loan?.opening_principal ?? '', limit: loan?.credit_limit ?? '' };
    case 'rate': return { day: key ?? day, rate: loan?.rates.find(row => row.effective_date === key)?.annual_rate ?? '' };
    case 'statement': {
      const row = loan?.statements.find(item => item.statement_date === key);
      return { day: key ?? day, balance: row?.statement_balance ?? '', principal: row?.principal ?? '',
        interest: row?.interest ?? '', memo: row?.memo ?? '' };
    }
    case 'allocate': {
      const row = loan?.allocations.find(item => item.id === Number(key));
      return { kind: row?.kind ?? 'regular_principal', amount: row?.allocated_amount ?? '',
        statement: row?.statement_date ?? '', posting: row && !row.needs_relink ? `${row.live_posting_id}:${row.transaction_version}` : '' };
    }
  }
}

function LoanEditor({ draft, setDraft, loan, data, saving, save }: {
  draft: Draft; setDraft: (draft?: Draft) => void; loan?: Loan; data: Report; saving: boolean; save: (change: object) => void;
}) {
  const { action, key } = draft;
  const latest = defaults(draft, loan, data.as_of_date);
  const fields = { ...latest, ...draft.fields };
  const update = (changes: Record<string, string>) => setDraft({ ...draft, fields: { ...draft.fields, ...changes } });
  const bind = (name: string) => ({ value: fields[name], onChange: (event: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => update({ [name]: event.target.value }) });
  const amount = (label: string, name: string, required = false) => <label>{label}<input required={required} inputMode="numeric" pattern="[0-9]+" {...bind(name)} /></label>;
  const options = action === 'allocate' ? data.postings.filter(row => fields.kind === 'interest' ? row.type === 'expense'
    : row.account_id === loan?.account_id && (BigInt(row.amount) < 0n) === (fields.kind === 'drawdown')) : [];
  const source = options.find(row => postingKey(row) === fields.posting);
  const needsTransfer = action === 'contract' && loan?.account_grouped && fields.account === String(loan.account_id);
  const conflict = draft.version !== (loan?.version ?? 0);
  const labels: Record<string, string> = { name: '계약명', account: '계정 번호', opening: '기초 원금', limit: '한도',
    day: '날짜', rate: '연이율 (%)', balance: '잔액', principal: '원금', interest: '이자', memo: '메모',
    kind: '구분', amount: '배분액', statement: '연결 명세', posting: '분개 번호' };
  function compare() {
    if (!key) return `${loan?.name} · 기말 원금 ${won(loan?.closing_principal ?? null)}`;
    return Object.entries(latest).map(([name, value]) => {
      if (name === 'posting') value = value.split(':')[0];
      if (name === 'kind') value = kinds[value as keyof typeof kinds];
      return `${labels[name]} ${value || '없음'}`;
    }).join(' · ');
  }
  function submit() {
    switch (action) {
      case 'contract': return save({ action, name: fields.name, account_id: Number(fields.account), opening_principal: fields.opening, credit_limit: fields.limit || null });
      case 'rate': return save({ action, replace: !!key, effective_date: fields.day, annual_rate: fields.rate });
      case 'statement': return save({ action, replace: !!key, statement_date: fields.day, statement_balance: fields.balance,
        principal: fields.principal || null, interest: fields.interest || null, memo: fields.memo });
      case 'allocate': if (source) save({ action, allocation_id: key ? Number(key) : null, kind: fields.kind,
        allocated_amount: fields.amount, posting_id: source.posting_id, transaction_id: source.transaction_id,
        transaction_version: source.transaction_version, statement_date: fields.statement || null });
    }
  }
  return <form className="panel" onSubmit={event => { event.preventDefault(); submit(); }}>
    <fieldset disabled={saving} className="reconcile-fields">
      <legend>{modes[action]} {key ? '수정' : '추가'}</legend>
      {conflict && <p role="alert">최신본 · {compare()}. 수정하지 않은 항목은 최신본을 유지합니다.</p>}
      {action === 'contract' && <>
        <label>계약명<input required maxLength={100} {...bind('name')} /></label>
        <label>부채 계정<select required {...bind('account')}>
          <option value="">원화 계정 선택</option>
          {data.accounts.filter(row => (!row.archived && !row.grouped) || row.id === loan?.account_id).map(row =>
            <option key={row.id} value={row.id} disabled={row.grouped}>{row.name} #{row.id}{row.grouped ? ' (이전 필요)' : row.archived && ' (보관)'}</option>)}
        </select></label>
        {loan?.account_grouped && <p>이전할 말단 부채 계정을 선택하세요. 저장 후 기존 배분은 모두 합계에서 빠지며 분개를 다시 연결해야 합니다.</p>}
        {amount('기초 원금', 'opening', true)}{amount('한도', 'limit')}
        <p>한도가 없으면 비워 두세요. 금액은 원 단위로 입력하세요.</p>
      </>}
      {action === 'rate' && <>
        <label>적용일<input type="date" required readOnly={!!key} {...bind('day')} /></label>
        <label>연이율 (%)<input required inputMode="decimal" {...bind('rate')} /></label>
      </>}
      {action === 'statement' && <>
        <label>명세일<input type="date" required readOnly={!!key} max={data.as_of_date} {...bind('day')} /></label>
        {amount('명세 잔액', 'balance', true)}{amount('명세 원금 (참고)', 'principal')}{amount('명세 이자 (참고)', 'interest')}
        <label>메모<input {...bind('memo')} /></label>
      </>}
      {action === 'allocate' && <>
        <label>구분<select value={fields.kind} onChange={event => update({ kind: event.target.value, posting: '' })}>
          {Object.entries(kinds).map(([value, label]) => <option key={value} value={value}>{label}</option>)}
        </select></label>
        <label>실제 분개<select required {...bind('posting')}>
          <option value="">분개 선택</option>
          {options.map(row => <option key={row.posting_id} value={postingKey(row)}>{row.date} · {row.description} · {row.account} {won(row.amount)} #{row.posting_id}</option>)}
        </select></label>
        {!options.length && <Link className="start-link" to="/transactions/new">거래를 나눠 기록하기 →</Link>}
        {source && !fields.amount && <button type="button" className="btn secondary"
          onClick={() => update({ amount: source.amount.replace(/^-/, '') })}>선택 금액 채우기</button>}
        {source && <p>{source.date} · {source.description} · {source.account} {won(source.amount)}</p>}
        {fields.posting && !source && <p>분개가 바뀌었습니다. 다시 선택하세요.</p>}
        {amount('배분 금액', 'amount', true)}
        <label>연결 명세<select {...bind('statement')}>
          <option value="">연결 안 함</option>
          {fields.statement > data.as_of_date && <option value={fields.statement}>{fields.statement} (기준일 이후)</option>}
          {loan?.statements.map(row => <option key={row.statement_date}>{row.statement_date}</option>)}
        </select></label>
      </>}
      <div className="loan-actions">
        <button className="btn primary" disabled={needsTransfer || (action === 'allocate' && (!source || loan?.account_grouped))}>{conflict ? '최신본에 저장' : '저장'}</button>
        <button type="button" className="btn secondary" onClick={() => setDraft()}>취소</button>
      </div>
    </fieldset>
  </form>;
}

export function Loans({ gen }: { gen: number }) {
  const [params, setParams] = useSearchParams();
  const requested = params.get('date') ?? '';
  const date = validHistoryDate(requested) ? requested : todayIso();
  const { data, error, reload } = useLoans(date, gen, true);
  const postingsById = useMemo(() => new Map(data?.postings.map(row => [row.posting_id, row])), [data?.postings]);
  const [draft, setDraft] = useState<Draft>();
  const [saving, setSaving] = useState(false);
  const [pending, setPending] = useState<Command | undefined>(recover);
  const inFlight = useRef(false);
  useBlocker(() => inFlight.current);
  const [message, setMessage] = useState('');
  const editor = useRef<HTMLDivElement>(null);
  useEffect(() => {
    // Edit buttons may be several screens below the form on a phone.
    if (!draft?.action || !editor.current) return;
    editor.current.focus({ preventScroll: true });
    editor.current.scrollIntoView({ block: 'start' });
  }, [draft?.action]);
  useEffect(() => {
    if (message) editor.current?.scrollIntoView({ block: 'start' });
  }, [message]);
  const loan = data?.loans.find(row => draft ? row.id === draft.id : params.has('id')
    ? row.id === Number(params.get('id')) : row.account_id === Number(params.get('account')));
  const account = data?.accounts.find(row => row.id === loan?.account_id);
  const locked = !!draft || saving || !!pending;
  const choose = (day: string, id?: number) => setParams({ date: day, id: String(id ?? '') }, { replace: true });
  function edit(action: Mode, key?: string) {
    setMessage('');
    const target = action === 'contract' && !key ? undefined : loan;
    setDraft({ action, key, id: target?.id, version: target?.version ?? 0, fields: {} });
  }
  async function save(command: Command) {
    if (inFlight.current) return;
    try {
      sessionStorage.setItem(pendingKey, JSON.stringify(command));
    } catch {
      setMessage('이 탭에서 저장 요청을 보관할 수 없습니다. 브라우저 저장소를 확인하세요.');
      return;
    }
    inFlight.current = true;
    setPending(command);
    setSaving(true);
    setMessage('');
    try {
      const receipt = await req<{ id: number; version: number }>('/loans', { method: 'POST',
        signal: AbortSignal.timeout(15000), body: JSON.stringify(command) });
      if (!Number.isSafeInteger(receipt?.id) || receipt.id <= 0 || (command.id && command.id !== receipt.id) || receipt.version !== command.version + 1)
        throw new Error('저장 결과를 확인하지 못했습니다.');
      sessionStorage.removeItem(pendingKey);
      setPending(undefined);
      setDraft(undefined);
      inFlight.current = false;
      choose(date, receipt.id);
      reload();
    } catch (error) {
      if (error instanceof ApiError && error.status < 500) {
        sessionStorage.removeItem(pendingKey);
        setPending(undefined);
        setMessage(error.status === 422 ? '금액, 연이율과 날짜를 확인하세요.' : error.message);
        if (error.status === 409) reload();
      } else {
        setMessage(error instanceof DOMException && error.name === 'TimeoutError' ? '저장 시간이 초과됐습니다.' : '저장 결과를 확인하지 못했습니다.');
      }
    } finally {
      inFlight.current = false;
      setSaving(false);
    }
  }
  function entryLine(row: Entry) {
    const source = row.live_posting_id === null ? undefined : postingsById.get(row.live_posting_id);
    return <li key={row.id}>
      {row.posting_date} · {kinds[row.kind]} {won(row.allocated_amount)} · 거래 #{row.transaction_id} · {row.description}
      {row.needs_relink ? <strong> 재연결 필요 · 합계 제외 (원분개 #{row.original_posting_id})</strong> : source &&
        <AccountHistoryLink pathname="/accounts/reconciliation/history" accountId={source.account_id} start={row.posting_date} end={row.posting_date} includeChildren={false}>거래 내역</AccountHistoryLink>}
      {row.posting_date > date ? <span> · 기준일 이후 거래입니다. 기준일을 변경해 편집하세요.</span> :
        <button className="btn secondary" disabled={locked || loan?.account_grouped} onClick={() => edit('allocate', String(row.id))}>{row.needs_relink ? '재연결' : '배분 수정'}</button>}
    </li>;
  }
  return <section className="loans">
    <Link to="/accounts/reconciliation">잔액 대사로 돌아가기</Link>
    <h1>대출 계약</h1>
    <p>원금과 이자를 나눠 관리해요. 이미 낸 돈은 계약을 고른 뒤 ‘분개 연결’에서 거래를 선택하세요.</p>
    <div className="loan-actions">
      <label>기준일<input type="date" value={date} disabled={locked} onChange={event => choose(event.target.value, loan?.id)} /></label>
      <label>계약 선택<select disabled={locked || !data} value={loan?.id ?? ''} onChange={event => choose(date, Number(event.target.value))}>
        <option value="">계약 선택</option>
        {data?.loans.map(item => <option key={item.id} value={item.id}>{item.name} #{item.id}{item.account_grouped && ' (이전 필요)'}</option>)}
      </select></label>
      <button className="btn primary" disabled={locked || !data} onClick={() => edit('contract')}>새 계약</button>
    </div>
    {data && !data.accounts.length && <Link className="start-link" to="/accounts">먼저 대출을 부채로 등록하기 →</Link>}
    {error && <p role="alert">{error} <button onClick={reload}>다시 조회</button></p>}
    <div ref={editor} tabIndex={-1}>
      {message && <p role="alert">{message}</p>}
      {pending && !saving && <p>저장 여부가 확인되지 않은 요청이 있습니다. <button className="btn secondary" onClick={() => save(pending)}>같은 요청으로 다시 확인</button></p>}
      {draft && data && (draft.id && !loan ? <p role="alert">계약을 찾을 수 없습니다. <button onClick={() => setDraft(undefined)}>편집 닫기</button></p> :
        <LoanEditor draft={draft} setDraft={value => { setDraft(value); setMessage(''); }} loan={loan} data={data} saving={saving || !!pending}
          save={change => save({ request_id: crypto.randomUUID(), id: loan?.id, version: loan?.version ?? 0, change })} />)}
    </div>
    {loan && <>
      <article className="panel">
        <h2>{loan.name}</h2>
        {loan.account_grouped && <p><strong>계정 그룹화됨</strong> 계약 수정에서 말단 부채 계정으로 이전한 뒤 분개를 다시 연결하세요.</p>}
        <p>적용 연이율 {loan.annual_rate === null ? '미등록' : loan.annual_rate + '%'}</p>
        <dl className="loan-metrics">{([
          ['기말 원금', loan.closing_principal], ['이자 비용', loan.interest], ['한도 잔여', loan.remaining_limit],
          ['기초 원금', loan.opening_principal], ['인출', loan.drawdown], ['한도', loan.credit_limit],
          ['정기 원금', loan.regular_principal], ['추가 원금', loan.extra_principal],
        ]).map(([title, value]) => <div key={title}><dt>{title}</dt> <dd>{value === null ? '한도 없음' : won(value)}</dd></div>)}</dl>
        <div className="loan-actions">{(Object.keys(actions) as Mode[]).map(mode =>
          <button key={mode} className="btn secondary" disabled={locked || (mode === 'allocate' && loan.account_grouped)} onClick={() => edit(mode, mode === 'contract' ? String(loan.id) : undefined)}>
            {actions[mode]}
          </button>)}</div>
      </article>
      {account && <AccountDebt account={account} />}
      <article className="panel"><h2>금리 이력</h2>
        {loan.rates.map(row => <p key={row.effective_date}>{row.effective_date}부터 {row.annual_rate}% <button className="btn secondary" disabled={locked} onClick={() => edit('rate', row.effective_date)}>금리 수정</button></p>)}
      </article>
      <article className="panel"><h2>회차별 명세</h2>
        <p>명세일까지의 기말 원금에서 명세 잔액을 뺀 차이입니다. 회차 연결과 무관하게 실제 거래일로 계산합니다.</p>
        {loan.statements.map(row => <details key={row.statement_date}>
          <summary>{row.statement_date} · 명세 {won(row.statement_balance)} · 차이 {won(row.difference)}</summary>
          <p>기말 원금 {won(row.closing_principal)} · 참고 원금 {won(row.principal)} · 참고 이자 {won(row.interest)} · {row.memo}</p>
          <button className="btn secondary" disabled={locked} onClick={() => edit('statement', row.statement_date)}>명세 수정</button>
          <ul>{loan.allocations.filter(entry => entry.statement_date === row.statement_date).map(entryLine)}</ul>
        </details>)}
      </article>
      <article className="panel"><h2>기준일까지의 분개 배분</h2><ul>{loan.allocations.filter(row => row.posting_date <= date).map(entryLine)}</ul></article>
    </>}
  </section>;
}
