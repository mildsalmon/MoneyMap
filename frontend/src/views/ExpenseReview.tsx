import { useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ApiError, req } from '../api/core';
import { useQuery } from './scenarios/useQuery';
import { statisticsPreset } from './statisticsQuery';
import './auxiliary.css';

const statuses = { candidate: '후보', excluded: '제외', unknown: '미확인' };
type Status = keyof typeof statuses;
type Posting = {
  transaction_id: number;
  transaction_version: string;
  posting_id: number;
  account: string;
  date: string;
  description: string;
  category: string | null;
  methods: string[];
  amount: string;
  state: Status;
  reason: string;
  version: number;
  recheck: boolean;
  refund_posting_id: number | null;
  unsettled?: string;
  settled_on?: string;
  settlement_transaction?: number;
};
type Settlement = {
  id: number;
  version: number;
  token: string;
  recheck: boolean;
  title: string;
  transaction_id: number;
  date: string;
  amount: string;
  unassigned: string;
  targets: (Posting & { allocated: string })[];
};
type Report = Record<Status, string> & {
  total: string;
  groups: Record<string, string>;
  rows: Posting[];
  purchases: Posting[];
  settlements: Settlement[];
  unassigned: string;
  unlinked: Posting[];
};
type Save = (version: number, change: object) => void;
const won = (n: string) => BigInt(n).toLocaleString('ko-KR') + '원';
const history = (d: string) => '/transactions?start=' + d + '&end=' + d;
const reference = (r: Posting) => ({ posting_id: r.posting_id, transaction_version: r.transaction_version });
const describe = (r: Posting) =>
  r.date +
  ' · 거래 #' +
  r.transaction_id +
  ' ' +
  r.description +
  ' · ' +
  r.account +
  ' ' +
  won(r.amount) +
  ' (분개 ' +
  r.posting_id +
  ')';

function ReviewRow({ row, purchases, save }: { row: Posting; purchases: Posting[]; save: Save }) {
  const [state, setState] = useState(row.state);
  const [reason, setReason] = useState(row.reason);
  const [refund, setRefund] = useState(row.recheck ? '' : String(row.refund_posting_id ?? ''));
  const negative = BigInt(row.amount) < 0;
  const [search, setSearch] = useState('');
  const source = purchases.find((p) => p.posting_id === Number(refund));
  const options = negative
    ? purchases
        .filter((p) => p.date <= row.date && p !== source && (!search || describe(p).includes(search)))
        .slice(0, 100)
    : [];
  return (
    <section className="panel">
      <h2>
        {row.account} · {won(row.amount)} · {statuses[row.state]}
      </h2>
      <Link to={history(row.date)}>
        {row.date} · 거래 #{row.transaction_id} {row.description} · 분개 {row.posting_id}
      </Link>
      <p>
        {row.category || '미분류'} · 결제 계정 {row.methods.join(', ') || '미확인'}
      </p>
      {row.recheck && <p role="alert">연결한 거래가 변경됐습니다. 다시 확인하세요.</p>}
      {row.unsettled && BigInt(row.unsettled) > 0n && <p>결제일 미확인 {won(row.unsettled)}</p>}
      {row.settled_on ? (
        <>
          <Link to={history(row.settled_on)}>
            결제일 {row.settled_on} · 거래 #{row.settlement_transaction}
          </Link>
          <p>{reason}</p>
        </>
      ) : (
        <div className="fields">
          {negative ? (
            <>
              <label>
                환불 원거래 검색
                <input value={search} placeholder="일치하는 최근 100건" onChange={(e) => setSearch(e.target.value)} />
              </label>
              <label>
                환불 원분개
                <select value={refund} onChange={(e) => setRefund(e.target.value)}>
                  <option value="">미연결</option>
                  {source && <option value={source.posting_id}>{describe(source)}</option>}
                  {options.map((p) => (
                    <option key={p.posting_id} value={p.posting_id}>
                      {describe(p)}
                    </option>
                  ))}
                </select>
              </label>
            </>
          ) : (
            <label>
              {row.account} 판정
              <select value={state} onChange={(e) => setState(e.target.value as Status)}>
                {Object.entries(statuses).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
          )}
          <label>
            {row.account} 사유
            <input value={reason} maxLength={250} onChange={(e) => setReason(e.target.value)} />
          </label>
          <button
            className="btn secondary"
            onClick={() =>
              save(row.version, {
                action: 'classify',
                ...reference(row),
                state: negative ? 'unknown' : state,
                reason,
                refund_for: source ? reference(source) : null,
              })
            }
          >
            {negative ? '환불 연결' : row.account} 저장
          </button>
        </div>
      )}
    </section>
  );
}

function Distribution({ item, save }: { item: Settlement; save: Save }) {
  const [mode, setMode] = useState('direct');
  const [values, setValues] = useState(item.targets.map((t) => t.allocated));
  return (
    <section className="panel">
      <h2>
        {item.title} · {item.date} 결제 {won(item.amount)}
      </h2>
      <Link to={history(item.date)}>결제 거래 #{item.transaction_id}</Link> · 잔여 {won(item.unassigned)}
      {item.recheck && <p role="alert">납부 또는 결제 연결이 바뀌어 기존 배분을 제외했습니다.</p>}
      {!item.targets.length ? (
        <p>미확인 · 납부 일정에서 비용 거래를 연결하세요.</p>
      ) : (
        <>
          <div className="fields">
            <label>
              배분 방식
              <select value={mode} onChange={(e) => setMode(e.target.value)}>
                <option value="direct">직접 배분</option>
                <option value="proportional">잔여 비용에 비례 배분</option>
              </select>
            </label>
          </div>
          {mode === 'proportional' && (
            <p>남은 납부액과 비용 한도 안에서 나눕니다. 1원 미만의 나머지가 큰 분개부터 1원씩 더합니다.</p>
          )}
          {item.targets.map((t, i) => (
            <div key={t.posting_id} className="fields">
              <span>{describe(t)}</span>
              <label>
                {t.account} 배분액 (원)
                <input
                  inputMode="numeric"
                  value={values[i]}
                  disabled={mode !== 'direct'}
                  onChange={(e) => setValues(values.map((x, j) => (j === i ? e.target.value : x)))}
                />
              </label>
            </div>
          ))}
          <button
            className="btn"
            onClick={() =>
              save(item.version, {
                action: 'distribute',
                settlement_id: item.id,
                token: item.token,
                mode,
                amounts:
                  mode === 'direct'
                    ? item.targets.flatMap((t, i) =>
                        values[i] && values[i] !== '0' ? [{ posting_id: t.posting_id, amount: values[i] }] : [],
                      )
                    : [],
              })
            }
          >
            배분 저장
          </button>
        </>
      )}
    </section>
  );
}

export function ExpenseReview() {
  const [params, setParams] = useSearchParams();
  const defaults = statisticsPreset('this-month');
  const start = params.get('start') ?? defaults.start,
    end = params.get('end') ?? defaults.end;
  const basis = params.get('basis') ?? 'transaction';
  const query = new URLSearchParams({ start, end, basis });
  const selected = params.getAll('groups');
  selected.forEach((id) => query.append('groups', id));
  const [revision, reload] = useState(0);
  const key = query.toString() + '|' + revision;
  const { data, error } = useQuery(key, (signal) => req<Report>('/expense-review?' + query, { signal }));
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState('');
  const [problem, setProblem] = useState('');
  const [limit, setLimit] = useState(30);
  const [edit, setEdit] = useState<{ query: string; id: string }>();
  const active = edit?.query === key ? edit.id : undefined;
  function editor(id: string, content: React.ReactNode) {
    return (
      <fieldset key={id} disabled={!!active && active !== id} onChange={() => setEdit({ query: key, id })}>
        {content}
        {active === id && (
          <button
            className="btn secondary"
            onClick={() => {
              setEdit(undefined);
              setProblem('');
              reload((n) => n + 1);
            }}
          >
            수정 취소
          </button>
        )}
      </fieldset>
    );
  }
  async function submit(body: string) {
    setBusy(true);
    setProblem('');
    try {
      await req('/expense-review', { method: 'POST', body, signal: AbortSignal.timeout(15000) });
      setPending('');
      setEdit(undefined);
      reload((n) => n + 1);
    } catch (e) {
      if (e instanceof ApiError && e.status < 500) {
        setPending('');
        setProblem(e.status === 422 ? '금액과 입력 항목을 확인하세요.' : e.message);
      } else {
        setPending(body);
        setProblem('저장 결과를 확인하지 못했습니다.');
      }
    } finally {
      setBusy(false);
    }
  }
  const save: Save = (version, change) =>
    void submit(JSON.stringify({ request_id: crypto.randomUUID(), version, change }));
  return (
    <div className="auxiliary">
      <h1>지출 검토</h1>
      <Link to={'/statistics?' + new URLSearchParams({ start, end })}>통계로 돌아가기</Link> ·{' '}
      <Link to="/rules/commitments">납부 일정 연결</Link>
      <p>기장한 원화 비용만 표시합니다. 공제 후보는 직접 표시하며 자격이나 세액을 계산하지 않습니다.</p>
      {problem && (
        <p role="alert">
          {problem}{' '}
          {pending ? (
            <button className="btn" disabled={busy} onClick={() => submit(pending)}>
              같은 요청으로 재시도
            </button>
          ) : (
            <button
              className="btn secondary"
              onClick={() => {
                reload((n) => n + 1);
                setProblem('');
              }}
            >
              최신 내용 조회
            </button>
          )}
        </p>
      )}
      <fieldset disabled={busy || !!pending}>
        <fieldset disabled={!!active}>
          <form
            key={query.toString()}
            onSubmit={(e) => {
              e.preventDefault();
              const form = new FormData(e.currentTarget);
              const next = new URLSearchParams();
              form.forEach((v, k) => next.append(k, String(v)));
              setProblem('');
              setParams(next);
              setLimit(30);
              reload((n) => n + 1);
            }}
          >
            <div className="start-actions">
              <button type="button" className="btn secondary" onClick={e => {
                const form = e.currentTarget.form!;
                const select = form.elements.namedItem("basis") as HTMLSelectElement;
                select.value = basis === "transaction" ? "settlement" : "transaction";
                form.requestSubmit();
              }}>{basis === "transaction" ? "돈이 빠진 날로 다시 보기" : "카드를 쓴 날로 다시 보기"}</button>
            </div>
            <div className="fields">
              <label>
                시작일
                <input required name="start" type="date" defaultValue={start} />
              </label>
              <label>
                종료일
                <input required name="end" type="date" defaultValue={end} />
              </label>
              <label>
                날짜 기준
                <select name="basis" defaultValue={basis}>
                  <option value="transaction">거래일</option>
                  <option value="settlement">결제일</option>
                </select>
              </label>
              <button className="btn primary">조회</button>
            </div>
            {data && (
              <details>
                <summary>분류 선택 · {selected.length ? selected.length + '개' : '전체'}</summary>
                <p>여러 분류에 속한 비용은 한 번만 합산합니다. 모두 해제하면 전체가 표시됩니다.</p>
                <div className="fields">
                  {Object.entries(data.groups).map(([id, name]) => (
                    <label key={id} style={{ display: 'flex', alignItems: 'center' }}>
                      <input type="checkbox" name="groups" value={id} defaultChecked={selected.includes(id)} />
                      {name}
                    </label>
                  ))}
                </div>
              </details>
            )}
          </form>
        </fieldset>
        {error && <p role="alert">{error}</p>}
        {data && (
          <div key={key}>
            <h2>
              {start} ~ {end} · {basis === 'transaction' ? '거래일' : '결제일'}
            </h2>
            <div className="totals">
              <strong>합계 {won(data.total)}</strong>
              <span>후보 {won(data.candidate)}</span>
              <span>제외 {won(data.excluded)}</span>
              <span>미확인 {won(data.unknown)}</span>
              {basis === 'settlement' && <span>미배분 {won(data.unassigned)}</span>}
            </div>
            {basis === 'settlement' && (
              <>
                <p>
                  결제일에는 실제 배분한 금액만 반영합니다. 분류를 선택해도 해당 결제의 배분은 전체 비용을 기준으로
                  합니다.
                </p>
                {data.settlements.map((s) => editor('settlement/' + s.id, <Distribution item={s} save={save} />))}
                {!!data.unlinked.length && (
                  <details>
                    <summary>일정 미연결 · 부채 상환 거래의 출금 분개 {data.unlinked.length}건 (합계 제외)</summary>
                    {data.unlinked.map((r) => (
                      <div key={r.posting_id}>
                        <Link to={history(r.date)}>{describe(r)} · 미확인</Link>
                      </div>
                    ))}
                  </details>
                )}
              </>
            )}
            {!data.rows.length && <p>해당 기준으로 합산한 지출이 없습니다.</p>}
            {data.rows
              .slice(0, limit)
              .map((r, i) => editor('review/' + i, <ReviewRow row={r} purchases={data.purchases} save={save} />))}
            {limit < data.rows.length && (
              <button className="btn secondary" onClick={() => setLimit(limit + 30)}>
                30건 더 보기
              </button>
            )}
          </div>
        )}
      </fieldset>
    </div>
  );
}
