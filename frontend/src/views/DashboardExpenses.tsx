import { useState } from "react";
import { ChevronDown, ChevronRight } from "lucide-react";
import { AccountHistoryLink } from "./AccountHistoryLink";
import type { ExpenseRow } from "./expenseRanks";

const tabs = ["최상위 분류별", "세부 계정별"];
type Period = { start: string; end: string };

function ExpenseEntry({ row, depth, start, end }: Period & { row: ExpenseRow; depth: number }) {
  const [open, setOpen] = useState(false);
  const group = row.children.length > 0;
  const Icon = open ? ChevronDown : ChevronRight;
  return <>
    <tr>
      <td>
        <div className={depth > 0 ? "expense-entry nested" : "expense-entry"} style={{ paddingInlineStart: Math.min(depth, 4) * 10 }}>
          {group && <button type="button" aria-expanded={open}
            aria-label={row.label + (open ? " 접기" : " 펼치기")} onClick={() => setOpen(!open)}>
            <Icon size={18} aria-hidden="true" />
          </button>}
          <AccountHistoryLink accountId={row.id} start={start} end={end} includeChildren={group}>
            {row.label}
          </AccountHistoryLink>
        </div>
      </td>
      <td className="num">{row.amount.toLocaleString("ko-KR")}</td>
    </tr>
    {open && row.children.map(child =>
      <ExpenseEntry key={child.id} row={child} depth={depth + 1} start={start} end={end} />)}
  </>;
}

export function DashboardExpenses({ roots, details, start, end, ready }: Period & {
  roots: ExpenseRow[]; details: ExpenseRow[]; ready: boolean;
}) {
  const [tab, setTab] = useState(0);
  const rows = tab === 0 ? roots : details;
  return (
    <section className="dashboard-expenses" aria-label="이번 달 계정별 지출">
      <h2>지출 살펴보기</h2>
      <p className="dashboard-section-note">이번 달 순지출 · 환급 포함</p>
      <div role="tablist" aria-label="지출 순위 기준">
        {tabs.map((label, i) => (
          <button key={label} type="button" role="tab" id={`expense-tab-${i}`}
            aria-selected={tab === i} aria-controls="expense-panel" tabIndex={tab === i ? 0 : -1}
            onClick={() => setTab(i)}
            onKeyDown={event => {
              let next;
              if (event.key === "ArrowLeft" || event.key === "ArrowRight") next = 1 - i;
              else if (event.key === "Home") next = 0;
              else if (event.key === "End") next = 1;
              else return;
              event.preventDefault();
              setTab(next);
              document.getElementById(`expense-tab-${next}`)?.focus();
            }}>{label}</button>
        ))}
      </div>
      <div role="tabpanel" id="expense-panel" aria-labelledby={`expense-tab-${tab}`}>
        <table className="ledger">
          <thead><tr><th>이번 달 지출</th><th className="num">₩</th></tr></thead>
          <tbody key={tab}>
            {rows.map(row => <ExpenseEntry key={row.id} row={row} depth={0} start={start} end={end} />)}
            {ready && rows.length === 0 && (
              <tr><td colSpan={2} style={{ color: "var(--muted)" }}>이번 달 지출 기록이 없습니다</td></tr>
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
}
