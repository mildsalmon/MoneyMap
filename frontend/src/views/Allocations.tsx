import { MonthSteps } from "./MonthSteps";
import { statisticsToday } from "./statisticsQuery";
import { useRef, useState } from "react";
import { Link, useBlocker, useSearchParams } from "react-router-dom";
import { ApiError, req } from "../api/core";
import { fmtWon, queryMonth } from "../format";
import { useQuery } from "./scenarios/useQuery";
import { monthEnd } from "./categoryTrends";
import { AccountHistoryLink } from "./AccountHistoryLink";
import "./allocations.css";

const labels = { spending: "소비", savings: "저축", investment: "투자", debt_principal: "원금 상환" };
type Purpose = keyof typeof labels;
type Amount = string | null;
type Row = {
  status: string;
  version: number;
  target_ratio: Amount;
  target_amount: Amount;
  account_ids: number[];
  commitment_ids: number[];
  actual: string;
  actual_ratio: Amount;
  goal: Amount;
  pending_planned: string;
  remaining: Amount;
  average: Amount;
  confirmed_months: number;
  duplicates: number[];
  net: Record<number, string>;
  account_averages: Record<number, Amount>;
};
type Report = {
  salary: string;
  non_salary_income: string;
  income: string;
  unallocated: string;
  rows: Record<Purpose, Row>;
  period: string[];
  expense_accounts: { id: number; name: string }[];
  accounts: { id: number; name: string; type: string; archived: number }[];
  payment_reviews: {
    status: "needs_review";
    commitment_id: number;
    transaction_id: number;
    account_id: number;
    bill_month: string;
    payment_month: string;
    amount: string;
  }[];
  plans: { id: number; title: string; amount: string; purposes: Purpose[]; status: string }[];
};
type Draft = {
  month: string;
  purpose: Purpose;
  version: number;
  goal?: { ratio: boolean; value: string };
  accounts?: number[];
  plans?: number[];
};

function validReport(data: Report) {
  const integer = (v: unknown) => typeof v === "string" && /^-?\d+$/.test(v);
  const decimal = (v: unknown) => v === null || (typeof v === "string" && /^-?\d+(\.\d+)?$/.test(v));
  const month = (v: unknown) => typeof v === "string" && /^\d{4}-(0[1-9]|1[0-2])$/.test(v);
  const ids = (v: unknown) => Array.isArray(v) && v.every(Number.isSafeInteger);
  if (
    !data?.rows ||
    ![data.salary, data.non_salary_income, data.income, data.unallocated].every(integer) ||
    !Array.isArray(data.period) ||
    !data.period.length ||
    !data.period.every((m) => typeof m === "string") ||
    !Array.isArray(data.expense_accounts) ||
    !data.expense_accounts.every((a) => Number.isSafeInteger(a?.id) && typeof a.name === "string") ||
    !Array.isArray(data.accounts) ||
    !data.accounts.every(
      (a) =>
        Number.isSafeInteger(a?.id) &&
        typeof a.name === "string" &&
        typeof a.type === "string" &&
        [0, 1].includes(a.archived),
    ) ||
    !Array.isArray(data.payment_reviews) ||
    !data.payment_reviews.every(
      (r) =>
        r?.status === "needs_review" &&
        [r.commitment_id, r.transaction_id, r.account_id].every(Number.isSafeInteger) &&
        month(r.bill_month) &&
        month(r.payment_month) &&
        integer(r.amount),
    ) ||
    !Array.isArray(data.plans) ||
    !data.plans.every(
      (p) =>
        Number.isSafeInteger(p?.id) &&
        typeof p.title === "string" &&
        integer(p.amount) &&
        typeof p.status === "string" &&
        Array.isArray(p.purposes) &&
        p.purposes.every((key) => Object.hasOwn(labels, key)),
    )
  )
    return false;
  return (Object.keys(labels) as Purpose[]).every((key) => {
    const r = data.rows[key];
    return (
      r &&
      typeof r.status === "string" &&
      Number.isSafeInteger(r.version) &&
      Number.isSafeInteger(r.confirmed_months) &&
      ids(r.account_ids) &&
      ids(r.commitment_ids) &&
      ids(r.duplicates) &&
      [r.actual, r.pending_planned].every(integer) &&
      [r.target_amount, r.goal, r.remaining].every((v) => v === null || integer(v)) &&
      [r.target_ratio, r.average, r.actual_ratio].every(decimal) &&
      r.net &&
      typeof r.net === "object" &&
      r.account_averages &&
      typeof r.account_averages === "object" &&
      r.account_ids.every((id) => r.duplicates.includes(id) || (integer(r.net[id]) && decimal(r.account_averages[id])))
    );
  });
}

function won(value: Amount) {
  if (value === null) return "—";
  const [whole, fraction] = value.split(".");
  return (whole === "-0" ? "−" : "") + fmtWon(BigInt(whole)) + (fraction ? "." + fraction : "");
}

function toggle(ids: number[], id: number) {
  return ids.includes(id) ? ids.filter((i) => i !== id) : [...ids, id];
}

export function Allocations({ gen }: { gen: number }) {
  const [params, setParams] = useSearchParams();
  const month = queryMonth(params.get("month"), statisticsToday());
  const [months, setMonths] = useState("3");
  const [basis, setBasis] = useState("salary_only");
  const [rounding, setRounding] = useState("half_up");
  const [draft, setDraft] = useState<Draft>();
  const [saving, setSaving] = useState(false);
  useBlocker(
    ({ currentLocation, nextLocation }) =>
      saving ||
      (!!draft && currentLocation.pathname === nextLocation.pathname && currentLocation.search !== nextLocation.search),
  );
  const [message, setMessage] = useState("");
  const retry = useRef({ body: "", id: "" });
  const path = "/allocations?" + new URLSearchParams({ month, months, income_basis: basis, rounding });
  const { data, error, reload } = useQuery(path + ":" + gen, async (signal) => {
    const result = await req<Report>(path, { signal });
    if (!validReport(result)) throw new Error("배분표 응답을 확인할 수 없습니다.");
    return result;
  });
  const start = month + "-01";
  const end = monthEnd(month);
  const name = (id: number) => data?.accounts.find((a) => a.id === id)?.name ?? "계정 #" + id;
  const unsettled = data?.plans.filter(
    (p) => ["pending_duplicate", "pending_unmapped"].includes(p.status) && p.amount !== "0",
  );
  const review = data?.plans.filter(
    (p) => p.status === "needs_review" && !data.payment_reviews.some((r) => r.commitment_id === p.id),
  );

  function editor(edit: Draft, row: Row) {
    const goal = edit.goal ?? { ratio: row.target_ratio !== null, value: row.target_ratio ?? row.target_amount ?? "" };
    const accounts = edit.accounts ?? row.account_ids;
    const plans = edit.plans ?? row.commitment_ids;
    const conflict = edit.version !== row.version;
    async function save() {
      const command = {
        month: edit.month,
        purpose: edit.purpose,
        version: row.version,
        account_ids: accounts,
        commitment_ids: plans,
        ...(goal.ratio ? { target_ratio: goal.value } : { target_amount: goal.value }),
      };
      const body = JSON.stringify(command);
      if (retry.current.body !== body) retry.current = { body, id: crypto.randomUUID() };
      setSaving(true);
      setMessage("");
      try {
        const receipt = await req<{ id: number; version: number }>("/allocations", {
          method: "POST",
          signal: AbortSignal.timeout(15000),
          body: JSON.stringify({ ...command, request_id: retry.current.id }),
        });
        if (!Number.isSafeInteger(receipt?.id) || receipt.id <= 0 || receipt.version !== row.version + 1)
          throw new Error("저장 결과를 확인하지 못했습니다. 같은 내용으로 다시 시도하세요.");
        retry.current.body = "";
        setDraft(undefined);
        setMessage("목표를 저장했습니다.");
        reload();
      } catch (e) {
        if (e instanceof ApiError && e.status === 409) reload();
        setMessage(
          e instanceof DOMException && e.name === "TimeoutError"
            ? "저장 시간이 초과됐습니다. 같은 내용으로 다시 저장하세요."
            : e instanceof ApiError && e.status === 422
              ? "금액은 원 단위 정수로, 비율은 0~100 사이로 입력하세요."
              : (e as Error).message,
        );
      } finally {
        setSaving(false);
      }
    }
    return (
      <form
        onSubmit={(e) => {
          e.preventDefault();
          void save();
        }}
      >
        <fieldset disabled={saving}>
          <legend>{labels[edit.purpose]} 목표</legend>
          {conflict && (
            <p role="alert">
              최신본 · {row.target_ratio !== null ? row.target_ratio + "%" : won(row.target_amount)}
              {" · 계정 "}
              {row.account_ids.map(name).join(", ") || "없음"}
              {" · 일정 "}
              {row.commitment_ids.map((id) => "#" + id).join(", ") || "없음"}. 수정하지 않은 항목은 최신본을 유지합니다.
            </p>
          )}
          <div className="allocation-fields">
            <label>
              목표 방식
              <select
                value={goal.ratio ? "ratio" : "amount"}
                onChange={(e) => setDraft({ ...edit, goal: { ratio: e.target.value === "ratio", value: "" } })}
              >
                <option value="amount">고정 금액</option>
                <option value="ratio">소득 비율</option>
              </select>
            </label>
            <label>
              {goal.ratio ? "목표 비율 (%)" : "목표 금액 (원)"}
              <input
                required
                inputMode={goal.ratio ? "decimal" : "numeric"}
                value={goal.value}
                onChange={(e) => setDraft({ ...edit, goal: { ...goal, value: e.target.value } })}
              />
            </label>
          </div>
          {edit.purpose !== "spending" && (
            <>
              <h3>순납입 계정</h3>
              <div className="allocation-options">
                {accounts
                  .filter((id) => !data?.accounts.some((a) => a.id === id))
                  .map((id) => (
                    <button
                      key={id}
                      type="button"
                      onClick={() => setDraft({ ...edit, accounts: toggle(accounts, id) })}
                    >
                      계정 #{id} 연결 해제
                    </button>
                  ))}
                {data?.accounts
                  .filter(
                    (a) =>
                      a.type === (edit.purpose === "debt_principal" ? "liability" : "asset") &&
                      (!a.archived || row.account_ids.includes(a.id) || accounts.includes(a.id)),
                  )
                  .map((a) => (
                    <button
                      key={a.id}
                      type="button"
                      aria-pressed={accounts.includes(a.id)}
                      onClick={() => setDraft({ ...edit, accounts: toggle(accounts, a.id) })}
                    >
                      {a.name}
                      {a.archived ? " (보관)" : ""} #{a.id}
                    </button>
                  ))}
              </div>
            </>
          )}
          {!!data?.plans.length && (
            <>
              <h3>일정 직접 지정</h3>
              <p>직접 지정한 목적을 먼저 적용합니다. 중복되면 한 목적에만 남겨 주세요.</p>
              <div className="allocation-options">
                {data.plans.map((p) => (
                  <button
                    key={p.id}
                    type="button"
                    aria-pressed={plans.includes(p.id)}
                    onClick={() => setDraft({ ...edit, plans: toggle(plans, p.id) })}
                  >
                    #{p.id} {p.title} · {won(p.amount)} · {p.purposes.map((i) => labels[i]).join(", ") || "미지정"}
                  </button>
                ))}
              </div>
            </>
          )}
          <div>
            <button className="btn primary">{conflict ? "최신본에 내 초안 저장" : "저장"}</button>
            <button
              className="btn secondary"
              type="button"
              onClick={() => {
                setDraft(undefined);
                setMessage("");
              }}
            >
              취소
            </button>
          </div>
        </fieldset>
      </form>
    );
  }

  return (
    <div className="allocations">
      <h1>월 배분표</h1>
      <div className="allocation-fields">
        <label>
          배분 월
          <input
            type="month"
            value={month}
            disabled={!!draft}
            onChange={(e) => {
              if (e.target.value) {
                setParams({ month: e.target.value });
                setMessage("");
              }
            }}
          />
        </label>
        <MonthSteps month={month} disabled={!!draft} choose={value => { setParams({ month: value }); setMessage(""); }} />
        <label>
          소득 기준
          <select value={basis} disabled={saving} onChange={(e) => setBasis(e.target.value)}>
            <option value="salary_only">급여만</option>
            <option value="total_income">급여와 기타 수입</option>
          </select>
        </label>
        <label>
          원 단위
          <select value={rounding} disabled={saving} onChange={(e) => setRounding(e.target.value)}>
            <option value="half_up">반올림</option>
            <option value="floor">내림</option>
          </select>
        </label>
        <label>
          평균 기간
          <select value={months} disabled={saving} onChange={(e) => setMonths(e.target.value)}>
            {[1, 2, 3, 6, 12].map((n) => (
              <option key={n} value={n}>
                최근 {n}개월
              </option>
            ))}
          </select>
        </label>
      </div>
      {message && <p role="status">{message}</p>}
      {!data && !error && <p role="status">배분 내역을 불러오는 중입니다.</p>}
      {error && (
        <p role="alert">
          {error} <button onClick={reload}>다시 조회</button>
        </p>
      )}
      {data && (
        <>
          <dl className="allocation-summary">
            <div>
              <dt>실수령 급여</dt>
              <dd>{won(data.salary)}</dd>
            </div>
            <div>
              <dt>급여 외 수입</dt>
              <dd>{won(data.non_salary_income)}</dd>
            </div>
            <div>
              <dt>기준 소득</dt>
              <dd>{won(data.income)}</dd>
            </div>
            <div>
              <dt>미배분액</dt>
              <dd>{won(data.unallocated)}</dd>
            </div>
          </dl>
          <details className="calculation">
            <summary>남은 돈과 월평균 계산 방법</summary>
          <p>
            입금월 기준 소득에서 실제와 미결 예정을 뺀 금액입니다. 소비에는 이자와 환불을 반영하고, 나머지는 선택한
            자산의 순납입과 부채 원금 상환액을 합산합니다. 실제 금액은 한 계정이면 해당 계정으로, 여러 계정이면 월 전체
            거래로 연결됩니다. 계정명을 누르면 해당 계정만 볼 수 있습니다.
          </p>
          <p>
            {data.period[0]} ~ {month} · 목표를 저장한 달은 확인된 0원도 평균에 포함합니다. 목표가 없거나 확인이 필요한
            달은 제외합니다.
          </p>
          </details>
          {data.income === "0" && <p>기준 소득이 0원이어서 비율을 계산할 수 없습니다. <Link to={"/transactions/salaries?pick=" + month}>이달 급여 등록하기</Link></p>}
          {data.payment_reviews.map((r) => (
            <div role="alert" key={r.commitment_id + "-" + r.transaction_id}>
              <p>
                할부 배분 확인 필요 · {name(r.account_id)} · {r.bill_month} 청구 · {r.payment_month} 납부 #
                {r.transaction_id} {won(r.amount)}
              </p>
              <p>원금과 비용을 구분할 때까지 이 금액은 실적에서 빼고 납부월은 원금 상환 월평균에서 제외합니다.</p>
              <div className="allocation-links">
                <Link to="/installments">할부 배분 확인</Link>
                <Link to={"/rules/commitments?month=" + r.bill_month}>청구 일정 확인</Link>
              </div>
            </div>
          ))}
          {!!review?.length && (
            <p role="alert">
              납부 확인 필요 · {review.map((p) => p.title + " #" + p.id).join(", ")} · 이전 일정의 납부 이력이 불분명해
              합산에서 제외했습니다.
              <Link to={"/rules/commitments?month=" + month}>일정에서 납부 내역 확인</Link>
            </p>
          )}
          {!!unsettled?.length && (
            <p role="alert">
              합산 보류 · {unsettled.map((p) => p.title + " #" + p.id + " " + won(p.amount)).join(", ")} · 목표 설정에서
              일정을 한 목적에 지정하세요.
            </p>
          )}
          <div className="allocation-grid">
            {(Object.keys(labels) as Purpose[]).map((p) => {
              const r = data.rows[p];
              const contributing = r.account_ids.filter((id) => id in r.net);
              const drillIds = p === "spending" ? data.expense_accounts.map((a) => a.id) : contributing;
              const actual = (
                <>
                  실제 {won(r.actual)} ({r.actual_ratio === null ? "—" : r.actual_ratio + "%"})
                </>
              );
              return (
                <article key={p} data-purpose={p}>
                  <h2>{labels[p]}</h2>
                  {r.status === "needs_review" && (
                    <p>상환액 확인 중 · 아래 실적과 미배분액에는 확인된 금액만 반영합니다.</p>
                  )}
                  {r.duplicates.length > 0 && (
                    <p role="alert">중복 보류 · {r.duplicates.map(name).join(", ")} · 한 목적에만 남겨 주세요.</p>
                  )}
                  <dl>
                    <div>
                      <dt>목표</dt>
                      <dd>
                        {won(r.goal)} {r.target_ratio !== null && "(" + r.target_ratio + "%)"}
                      </dd>
                    </div>
                    <div>
                      <dt>잔여</dt>
                      <dd>{won(r.remaining)}</dd>
                    </div>
                    <div>
                      <dt>월평균</dt>
                      <dd>
                        {won(r.average)} · {r.confirmed_months}개월 확인
                      </dd>
                    </div>
                  </dl>
                  <div className="allocation-links">
                    {drillIds.length === 1 ? (
                      <AccountHistoryLink accountId={drillIds[0]} start={start} end={end} includeChildren={false}>
                        {actual}
                      </AccountHistoryLink>
                    ) : (
                      <Link to={`/transactions?start=${start}&end=${end}`}>{actual}</Link>
                    )}
                    <Link to={"/rules/commitments?month=" + month}>예정 {won(r.pending_planned)}</Link>
                  </div>
                  {p === "spending" && (
                    <div className="allocation-links">
                      {data.expense_accounts.map((a) => (
                        <AccountHistoryLink key={a.id} accountId={a.id} start={start} end={end} includeChildren={false}>
                          {a.name}
                        </AccountHistoryLink>
                      ))}
                    </div>
                  )}
                  {contributing.map((id) => (
                    <div key={id}>
                      <AccountHistoryLink accountId={id} start={start} end={end} includeChildren={false}>
                        {name(id)}
                      </AccountHistoryLink>
                      {" 순납입 "}
                      {won(r.net[id])} · 월평균 {won(r.account_averages[id])}
                    </div>
                  ))}
                  {draft?.purpose === p ? (
                    editor(draft, r)
                  ) : (
                    <button
                      className="btn secondary"
                      disabled={!!draft}
                      onClick={() => {
                        setDraft({ month, purpose: p, version: r.version });
                        setMessage("");
                      }}
                    >
                      목표 설정
                    </button>
                  )}
                </article>
              );
            })}
          </div>
        </>
      )}
    </div>
  );
}
