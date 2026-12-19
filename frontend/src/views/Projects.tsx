import { useEffect, useState } from 'react';
import { Link } from 'react-router-dom';
import { req, ApiError } from '../api/core';
import './auxiliary.css';

type Revision = { id: number; version: number };
type PostingKey = { transaction_id: number; transaction_version: string; posting_id: number };
type Posting = PostingKey & { account: string; description: string; date: string; amount: string };
type Payment = PostingKey & { amount: string; source: string; purpose: string; reference: string };
type Stage = {
  name: string;
  due_date: string;
  required: string;
  funding: string[];
  schedule: Revision | null;
  payments: Payment[];
};
type Project = { title: string; stages: Stage[]; sources: { name: string; limit: string }[] };
type Totals = {
  shortfall: string;
  remaining: string;
  paid: string;
  missing: number;
  recheck: number[];
  schedule_changed: boolean;
};
type Record = Revision & { project: Project; totals: Totals[] };
type Data = {
  projects: Record[];
  postings: Posting[];
  schedules: (Revision & { title: string; due_date: string; amount: string })[];
};
const tabs = ['계획', '실제', '소명'] as const;
const emptyStage = (n: number): Stage => ({
  name: '',
  required: '',
  funding: Array(n).fill('0'),
  due_date: '',
  payments: [],
  schedule: null,
});
const blank = (): Project => ({ title: '', sources: [], stages: [emptyStage(0)] });
const won = (n: string) => BigInt(n).toLocaleString('ko-KR') + '원';
const describe = (p: Posting) =>
  '#' +
  p.transaction_id +
  ' · ' +
  p.date +
  ' ' +
  p.description +
  ' · ' +
  p.account +
  ' ' +
  won(p.amount) +
  ' (분개 ' +
  p.posting_id +
  ')';
const load = (signal?: AbortSignal) => req<Data>('/projects', { signal });

function Amount({ label, value, change }: { label: string; value: string; change: (s: string) => void }) {
  return (
    <label>
      {label} (원)
      <input inputMode="numeric" value={value} onChange={(e) => change(e.target.value)} />
    </label>
  );
}

export function Projects() {
  const [data, setData] = useState<Data>();
  const [saved, setSaved] = useState<Record>();
  const [draft, setDraft] = useState<Project>(blank);
  const [tab, setTab] = useState<(typeof tabs)[number]>('계획');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState('');
  const dirty = JSON.stringify(draft) !== JSON.stringify(saved?.project ?? blank());

  function open(record?: Record) {
    setSaved(record);
    setDraft(record?.project ?? blank());
    setError('');
  }
  useEffect(() => {
    const controller = new AbortController();
    load(controller.signal)
      .then((d) => {
        if (!controller.signal.aborted) {
          setData(d);
          open(d.projects[0]);
        }
      })
      .catch(() => {
        if (!controller.signal.aborted) setError('프로젝트를 불러오지 못했습니다.');
      });
    return () => controller.abort();
  }, []);
  function edit(change: (p: Project) => void) {
    const next = structuredClone(draft);
    change(next);
    setDraft(next);
    setError('');
  }
  async function save() {
    const body =
      pending ||
      JSON.stringify({ id: saved?.id, version: saved?.version ?? 0, request_id: crypto.randomUUID(), project: draft });
    setBusy(true);
    setError('');
    try {
      const receipt = await req<Revision>('/projects', { method: 'POST', body, signal: AbortSignal.timeout(15000) });
      const updated = await load(AbortSignal.timeout(15000));
      const record = updated.projects.find((p) => p.id === receipt.id);
      if (!record || record.version < receipt.version) throw Error();
      setData(updated);
      setPending('');
      open(record);
    } catch (e) {
      if (e instanceof ApiError && [409, 422].includes(e.status)) {
        setPending('');
        setError(
          e.status === 422 ? '계획과 실제 탭에서 이름, 마감일, 원 단위 금액과 출금 분개를 확인하세요.' : e.message,
        );
      } else {
        setPending(body);
        setError('저장 결과를 확인하지 못했습니다.');
      }
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="auxiliary">
      <h1>목돈 프로젝트</h1>
      <Link to="/transactions">거래 내역으로 돌아가기</Link>
      {data && (
        <fieldset disabled={busy || !!pending}>
          <div className="fields">
            {saved && <button className="btn primary" disabled={dirty} onClick={() => {
              open();
              setTab('계획');
            }}>새 목돈 계획</button>}
            <label>
              프로젝트 선택
              <select
                value={saved?.id ?? ''}
                disabled={dirty}
                onChange={(e) => {
                  open(data.projects.find((p) => p.id === Number(e.target.value)));
                  setTab('계획');
                }}
              >
                <option value="">새 프로젝트</option>
                {data.projects.map((r) => (
                  <option key={r.id} value={r.id}>
                    #{r.id} {r.project.title}
                  </option>
                ))}
              </select>
            </label>
            {tabs.map((t) => (
              <button
                key={t}
                className={tab === t ? 'btn primary' : 'btn secondary'}
                aria-pressed={tab === t}
                onClick={() => setTab(t)}
              >
                {t}
              </button>
            ))}
          </div>
          {tab === '계획' && (
            <section className="panel">
              <label>
                프로젝트 이름
                <input placeholder="예: 이사 준비" value={draft.title} maxLength={100} onChange={(e) => edit((p) => (p.title = e.target.value))} />
              </label>
              <h2>돈을 마련할 곳</h2>
              {draft.sources.map((s, j) => (
                <div className="fields" key={j}>
                  <label>
                    조달원 이름
                    <input
                      placeholder="예: 적금 만기" value={s.name}
                      maxLength={100}
                      onChange={(e) => edit((p) => (p.sources[j].name = e.target.value))}
                    />
                  </label>
                  <Amount label="한도" value={s.limit} change={(n) => edit((p) => (p.sources[j].limit = n))} />
                  <button
                    className="btn secondary"
                    onClick={() =>
                      edit((p) => {
                        p.sources.splice(j, 1);
                        p.stages.forEach((t) => t.funding.splice(j, 1));
                      })
                    }
                  >
                    조달원 제외
                  </button>
                </div>
              ))}
              <button
                className="btn secondary"
                onClick={() =>
                  edit((p) => {
                    p.sources.push({ name: '', limit: '' });
                    p.stages.forEach((s) => s.funding.push('0'));
                  })
                }
              >
                조달원 추가
              </button>
            </section>
          )}
          {draft.stages.map((stage, i) => {
            const total = dirty ? undefined : saved?.totals[i];
            const update = (change: (s: Stage) => void) => edit((p) => change(p.stages[i]));
            const schedule = data.schedules.find(
              (s) => s.id === stage.schedule?.id && s.version === stage.schedule.version,
            );
            return (
              <section className="panel" key={i}>
                <h2>
                  {i + 1}단계 · {stage.name || '새 단계'}
                </h2>
                {total && (
                  <div className="totals">
                    <strong>계획 부족 {won(total.shortfall)}</strong>
                    <span>실제 지급 {won(total.paid)}</span>
                    <span>남은 지급액 {won(total.remaining)}</span>
                    <span>소명 누락 {total.missing}건</span>
                    {!!total.recheck.length && (
                      <strong>원거래 재확인 {total.recheck.length}건 · 지급액에서 제외</strong>
                    )}
                  </div>
                )}
                {stage.schedule && !schedule && (
                  <p role="alert">일정 #{stage.schedule.id} 변경 · 계획에서 다시 연결하세요.</p>
                )}
                {tab === '계획' ? (
                  <>
                    <div className="fields">
                      <label>
                        단계 이름
                        <input
                          placeholder="예: 계약금" value={stage.name}
                          maxLength={100}
                          onChange={(e) => update((s) => (s.name = e.target.value))}
                        />
                      </label>
                      <label>
                        마감일
                        <input
                          type="date"
                          value={stage.due_date}
                          onChange={(e) => update((s) => (s.due_date = e.target.value))}
                        />
                      </label>
                      <Amount label="필요액" value={stage.required} change={(n) => update((s) => (s.required = n))} />
                      <label>
                        연결 일정
                        <select
                          value={schedule?.id ?? (stage.schedule ? 'stale' : '')}
                          onChange={(e) =>
                            update((s) => {
                              const item = data.schedules.find((r) => r.id === Number(e.target.value));
                              s.schedule = item ? { id: item.id, version: item.version } : null;
                            })
                          }
                        >
                          <option value="">연결 안 함</option>
                          {stage.schedule && !schedule && (
                            <option value="stale" disabled>
                              재확인 필요
                            </option>
                          )}
                          {data.schedules.map((s) => (
                            <option key={s.id} value={s.id}>
                              #{s.id} {s.due_date} {s.title} {won(s.amount)}
                            </option>
                          ))}
                        </select>
                      </label>
                      <Link to="/rules/commitments">납부 일정 보기</Link>
                    </div>
                    <div className="fields">
                      {draft.sources.map((s, j) => (
                        <Amount
                          key={j}
                          label={(s.name || '조달원') + ' 배정액'}
                          value={stage.funding[j]}
                          change={(n) => update((t) => (t.funding[j] = n))}
                        />
                      ))}
                      {draft.stages.length > 1 && (
                        <button className="btn secondary" onClick={() => edit((p) => p.stages.splice(i, 1))}>
                          단계 제외
                        </button>
                      )}
                    </div>
                  </>
                ) : (
                  <>
                    {!stage.payments.length && <p>실제 탭에서 원화 출금 분개와 지급액을 연결하세요.</p>}
                    {stage.payments.map((pay, j) => {
                      const posting = data.postings.find(
                        (p) => p.posting_id === pay.posting_id && p.transaction_version === pay.transaction_version,
                      );
                      const change = (patch: Partial<Payment>) => update((s) => Object.assign(s.payments[j], patch));
                      return (
                        <div className="fields" key={j}>
                          {tab === '실제' ? (
                            <>
                              <label>
                                출금 분개
                                <select
                                  value={posting?.posting_id ?? ''}
                                  onChange={(e) => {
                                    const p = data.postings.find((p) => p.posting_id === Number(e.target.value));
                                    if (p)
                                      change({
                                        posting_id: p.posting_id,
                                        transaction_id: p.transaction_id,
                                        transaction_version: p.transaction_version,
                                      });
                                  }}
                                >
                                  <option value="" disabled>
                                    {pay.transaction_id ? '원거래 #' + pay.transaction_id + ' 재확인' : '분개 선택'}
                                  </option>
                                  {data.postings.map((p) => (
                                    <option key={p.posting_id} value={p.posting_id}>
                                      {describe(p)}
                                    </option>
                                  ))}
                                </select>
                              </label>
                              <Amount label="지급액" value={pay.amount} change={(amount) => change({ amount })} />
                              <button className="btn secondary" onClick={() => update((s) => s.payments.splice(j, 1))}>
                                지급 제외
                              </button>
                            </>
                          ) : (
                            <>
                              <span>
                                {posting ? describe(posting) : '실제 탭에서 원거래 재확인'} · {pay.amount}원 지급
                              </span>
                              <label>
                                자금 출처
                                <input
                                  maxLength={100}
                                  value={pay.source}
                                  onChange={(e) => change({ source: e.target.value })}
                                />
                              </label>
                              <label>
                                사용 용도
                                <input
                                  maxLength={100}
                                  value={pay.purpose}
                                  onChange={(e) => change({ purpose: e.target.value })}
                                />
                              </label>
                              <label>
                                증빙 참조
                                <input
                                  maxLength={250}
                                  placeholder="파일 대신 외부 참조 키"
                                  value={pay.reference}
                                  onChange={(e) => change({ reference: e.target.value })}
                                />
                              </label>
                            </>
                          )}
                          {posting && (
                            <Link to={'/transactions?start=' + posting.date + '&end=' + posting.date}>
                              원거래 날짜 보기
                            </Link>
                          )}
                        </div>
                      );
                    })}
                    {tab === '실제' && (
                      <button
                        className="btn secondary"
                        onClick={() =>
                          update((s) =>
                            s.payments.push({
                              amount: '',
                              transaction_id: 0,
                              posting_id: 0,
                              transaction_version: '',
                              source: '',
                              purpose: '',
                              reference: '',
                            }),
                          )
                        }
                      >
                        지급 추가
                      </button>
                    )}
                  </>
                )}
              </section>
            );
          })}
          {tab === '계획' && (
            <button className="btn secondary" onClick={() => edit((p) => p.stages.push(emptyStage(p.sources.length)))}>
              단계 추가
            </button>
          )}
          <div className="fields">
            <button className="btn primary" disabled={!dirty} onClick={save}>
              프로젝트 저장
            </button>
            {dirty && (
              <button className="btn secondary" onClick={() => open(saved)}>
                변경 취소
              </button>
            )}
            <span role="status">{dirty ? '저장하면 새 합계가 표시됩니다.' : '저장된 기준입니다.'}</span>
          </div>
        </fieldset>
      )}
      {error && (
        <div role="alert">
          {error}{' '}
          {pending ? (
            <button className="btn" onClick={save} disabled={busy}>
              같은 요청으로 재시도
            </button>
          ) : (
            <button className="btn secondary" onClick={() => window.location.reload()}>
              다시 불러오기
            </button>
          )}
        </div>
      )}
    </div>
  );
}
