import { QuickEntry } from "./views/QuickEntry";
import { CalendarPage } from "./views/CalendarPage";
import { Tasks, TaskGuide } from "./views/Tasks";
import { Link, Routes, Route, useNavigate, useLocation, useMatch } from "react-router-dom";
import { useCallback, useEffect, useRef, useState } from "react";
import { Map as MapIcon, Plus, PenLine } from "lucide-react";
import { api } from "./api";
import { Valuations } from "./views/Valuations";
import { NetWorth } from "./views/NetWorth";
import { Dashboard } from "./views/Dashboard";
import { MoneyFlow } from "./views/MoneyFlow";
import { Allocations } from "./views/Allocations";
import { ExpenseReview } from "./views/ExpenseReview";
import { Statistics } from "./views/Statistics";
import { TxnInput } from "./views/TxnInput";
import { TxnEdit } from "./views/TxnEdit";
import { History, useHistoryDeletion } from "./views/History";
import { Projects } from "./views/Projects";
import { Salaries } from "./views/Salaries";
import { Reconciliation } from "./views/Reconciliation";
import { Loans } from "./views/Loans";
import { Accounts } from "./views/Accounts";
import { PositionsMonth } from "./views/PositionsMonth";
import { Fills } from "./views/Fills";
import { Dividends } from "./views/Dividends";
import { FxLedger } from "./views/FxLedger";
import { Installments } from "./views/Installments";
import { Commitments } from "./views/Commitments";
import { Rules } from "./views/Rules";
import { Compound } from "./views/scenarios/Compound";
import { Scenarios } from "./views/Scenarios";
import { ScenarioDetail } from "./views/scenarios/ScenarioDetail";
import { CashMonth } from "./views/scenarios/CashMonth";

export type View = "dashboard" | "statistics" | "flow" | "input" | "history" | "accounts" | "rules" | "scenarios" | "installments" | "fx";

const NAV: { id: View; label: string }[] = [
  { id: "dashboard", label: "대시보드" },
  { id: "statistics", label: "통계" },
  { id: "flow", label: "자금 흐름" },
  { id: "input", label: "거래 입력" },
  { id: "history", label: "거래 내역" },
  { id: "accounts", label: "계정·개시잔액" },
  { id: "fx", label: "외화 원장" },
  { id: "installments", label: "할부 관리" },
  { id: "rules", label: "반복 규칙" },
  { id: "scenarios", label: "시나리오" },
];

export interface Toast {
  msg: string;
  undo?: () => Promise<void>;
}

export function App() {
  const navigate = useNavigate();
  const location = useLocation();
  const paths: Record<View, string> = { dashboard: "/", statistics: "/statistics", flow: "/money-flow", input: "/transactions/new", history: "/transactions", accounts: "/accounts", rules: "/rules", scenarios: "/scenarios", fx: "/fx", installments: "/installments" };
  const onReconciliation = useMatch("/accounts/reconciliation/*") !== null;
  const onFlow = useMatch("/money-flow/*") !== null;
  const projects = useMatch("/transactions/projects");
  const historyList = useMatch("/transactions") !== null;
  const onHistory = historyList || !!projects;
  const salaryAlias = useMatch("/salaries");
  const onSalaries = useMatch("/transactions/salaries") !== null || !!salaryAlias;
  const onRules = useMatch("/rules/*") !== null;
  const onNetWorth = useMatch("/net-worth") !== null;
  const onClosing = useMatch("/valuations") !== null || onNetWorth;
  const onStatistics = useMatch("/statistics/*") !== null;
  const quick = useMatch("/quick");
  const view = quick ? "input" : onStatistics ? "statistics" : location.pathname.startsWith("/fx/") ? "fx" : onClosing ? "dashboard" : onRules ? "rules" : onFlow ? "flow" : onReconciliation ? "accounts" : location.pathname.startsWith("/scenarios") ? "scenarios" : onHistory || onSalaries || /^\/transactions\/\d+\/edit$/.test(location.pathname) ? "history" : (Object.keys(paths) as View[]).find(key => paths[key] === location.pathname);
  const setView = (next: View) => navigate(paths[next]);
  const activeMenu = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    activeMenu.current?.scrollIntoView({ block: "nearest", inline: "center" });
  }, [view]);
  const main = useRef<HTMLElement>(null);
  useEffect(() => { if (!historyList) main.current?.scrollTo(0, 0); }, [location.pathname, historyList]);
  const [online, setOnline] = useState(true);
  const [status, setStatus] = useState<Awaited<ReturnType<typeof api.status>> | null>(null);
  const [banner, setBanner] = useState<{ id: number; date: string; description: string }[]>([]);
  const [toast, setToast] = useState<Toast | null>(null);
  const [gen, setGen] = useState(0); // 데이터 변경 세대 — 뷰 리프레시 트리거
  // Undo callbacks outlive routes. Invalidate pending recalls synchronously,
  // including before React renders the new refresh generation.
  const inputUndoVersion = useRef(0);
  const historyDeletion = useHistoryDeletion();

  const refresh = useCallback((reason?: "input-undo") => {
    if (reason === "input-undo") inputUndoVersion.current++;
    setGen((g) => g + 1);
    api.health().then(() => setOnline(true)).catch(() => setOnline(false));
    api.status().then(setStatus).catch(() => {});
  }, []);

  const onInput = useMatch(paths.input) !== null;
  const onScenarioList = useMatch("/scenarios") !== null;
  const scenarioOverview = useMatch("/scenarios/:id");
  const cashMonth = useMatch("/scenarios/:id/cash-month");
  const onScenarioReport = onScenarioList || !!cashMonth || (!!scenarioOverview && scenarioOverview.params.id !== "archived");
  const onTasks = useMatch("/tasks") !== null;
  const readOnlyEntry = onTasks || !!quick || onInput || view === "dashboard" || onRules || onHistory || onSalaries
    || onFlow || onStatistics || onReconciliation || view === "fx" || onScenarioReport;
  const didMaterialize = useRef(false);
  useEffect(() => {
    if (didMaterialize.current) return;
    if (readOnlyEntry) {
      // 읽기 화면에 직접 진입하면 자동 기장은 첫 일반 화면까지 미룬다.
      let active = true;
      api.status().then(value => { if (active) setStatus(value); })
        .catch(() => { if (active) setOnline(false); });
      return () => { active = false; };
    }
    didMaterialize.current = true;
    api
      .materialize()
      .then((m) => {
        if (m.created > 0) setBanner(m.transactions);
        refresh();
      })
      .catch(() => setOnline(false));
  }, [readOnlyEntry, refresh]);

  useEffect(() => {
    const t = setInterval(() => {
      api.health().then(() => setOnline(true)).catch(() => setOnline(false));
    }, 15_000);
    return () => clearInterval(t);
  }, []);

  const showToast = useCallback((msg: string, undo?: () => Promise<void>) => {
    const next = { msg, undo };
    setToast(next);
    setTimeout(() => setToast((cur) => (cur === next ? null : cur)), 6_000);
  }, []);

  const viewProps = { gen, refresh, inputUndoVersion, showToast, go: setView };

  return (
    <div className="shell">
      <aside className="side">
        <Link className="logo" to="/"><MapIcon size={25} aria-hidden="true" />MoneyMap</Link>
        <Link className="all-tasks" to="/tasks" aria-current={onTasks ? "page" : undefined}>전체 기능</Link>
        <nav aria-label="주 메뉴">
          {NAV.map(({ id, label }) => (
            <button key={id} ref={view === id ? activeMenu : undefined} className={view === id ? "on" : ""}
              aria-current={view === id ? "page" : undefined} onClick={() => setView(id)}>
              {label}
            </button>
          ))}
        </nav>
        <Link className="record-entry" to="/quick"><Plus size={17} aria-hidden="true" />거래 기록</Link>
        <details className="book-status">
          <summary>{status && !status.trial_balance_ok ? "검산 불일치" : "장부 상태"}</summary>
          <div className="health">
            {status ? (
              <>
                {status.trial_balance_ok ? "✓ 검산 정상" : <span style={{ color: "var(--danger)" }}>✗ 검산 불일치</span>}
                <br />
                {status.last_backup ? `✓ 백업: ${status.last_backup}` : <span className="m">백업 없음</span>}
                <br />
                <span className="m">마지막 입력: {status.last_entry ?? "—"}</span>
              </>
            ) : (
              <span className="m">상태 확인 중…</span>
            )}
          </div>
        </details>
      </aside>

      <main className="main" ref={main}>
        {!online && (
          <div className="banner err">
            백엔드에 연결할 수 없습니다 — <code>scripts/dev.sh</code>가 실행 중인지 확인하세요.
          </div>
        )}

        {banner.length > 0 && (
          <div className="banner info">
            <PenLine size={14} /> 반복 거래 {banner.length}건이 생성되었습니다:
            {banner.map((t) => (
              <span key={t.id} className="badge auto">
                {t.date} {t.description}{" "}
                <button
                  style={{ border: "none", background: "none", color: "inherit", textDecoration: "underline" }}
                  onClick={async () => {
                    await api.deleteTransaction(t.id);
                    setBanner((b) => b.filter((x) => x.id !== t.id));
                    refresh();
                    showToast("자동 생성 거래를 삭제했습니다");
                  }}
                >
                  삭제
                </button>
              </span>
            ))}
            <button className="btn sm secondary" style={{ marginLeft: "auto" }} onClick={() => setBanner([])}>
              확인
            </button>
          </div>
        )}

        <TaskGuide />
        <Routes>
          <Route path="/quick" element={<QuickEntry key={new URLSearchParams(location.search).get("type")} {...viewProps} />} />
          <Route path="/tasks" element={<Tasks />} />
          <Route path="/valuations" element={<Valuations gen={gen} />} />
          <Route path="/net-worth" element={<NetWorth gen={gen} />} />
          <Route path="/" element={<Dashboard {...viewProps} />} />
          <Route path="/money-flow/calendar" element={<CalendarPage gen={gen} />} />
          <Route path="/money-flow" element={<MoneyFlow gen={gen} />} />
          <Route path="/statistics/expense-review" element={<ExpenseReview />} />
          <Route path="/statistics/allocations" element={<Allocations gen={gen} />} />
          <Route path="/salaries" element={<Salaries gen={gen} />} />
          <Route path="/statistics" element={<Statistics {...viewProps} />} />
          <Route path="/money-flow/history" element={<History {...viewProps} deletion={historyDeletion} readOnly />} />
          <Route path="/transactions/projects" element={<Projects />} />
          <Route path="/transactions/salaries" element={<Salaries gen={gen} />} />
          <Route path="/transactions/new" element={<TxnInput {...viewProps} />} />
          <Route path="/transactions/:id/edit" element={<TxnEdit {...viewProps} />} />
          <Route path="/transactions" element={<History {...viewProps} deletion={historyDeletion} />} />
          <Route path="/accounts/reconciliation/history" element={<History {...viewProps} deletion={historyDeletion} readOnly />} />
          <Route path="/accounts/reconciliation" element={<Reconciliation refresh={refresh} gen={gen} />} />
          <Route path="/accounts/reconciliation/loans" element={<Loans gen={gen} />} />
          <Route path="/accounts" element={<Accounts {...viewProps} />} />
          <Route path="/fx/positions" element={<PositionsMonth gen={gen} />} />
          <Route path="/fx/fills" element={<Fills gen={gen} />} />
          <Route path="/fx/dividends" element={<Dividends gen={gen} />} />
          <Route path="/fx" element={<FxLedger refresh={refresh} />} />
          <Route path="/installments" element={<Installments {...viewProps} />} />
          <Route path="/rules/commitments" element={<Commitments gen={gen} />} />
          <Route path="/rules" element={<Rules {...viewProps} />} />
          <Route path="/scenarios/compound" element={<Compound />} />
          <Route path="/scenarios" element={<Scenarios {...viewProps} />} />
          <Route path="/scenarios/archived" element={<Scenarios {...viewProps} archived />} />
          <Route path="/scenarios/:id" element={<ScenarioDetail {...viewProps} />} />
          <Route path="/scenarios/:id/cash-month" element={<CashMonth gen={gen} />} />
          <Route path="/scenarios/:id/:tab" element={<ScenarioDetail {...viewProps} />} />
          <Route path="*" element={<section><h1>페이지를 찾을 수 없습니다</h1><button className="btn" onClick={() => navigate("/")}>대시보드로</button></section>} />
        </Routes>
      </main>

      {toast && (
        <div className="toast">
          <span className="toast-message">{toast.msg}</span>
          {toast.undo && (
            <button
              onClick={async () => {
                await toast.undo!();
                // An undo failure may replace this toast with recovery guidance.
                setToast(current => current === toast ? null : current);
              }}
            >
              실행취소
            </button>
          )}
        </div>
      )}
    </div>
  );
}

export interface ViewProps {
  gen: number;
  refresh: (reason?: "input-undo") => void;
  inputUndoVersion?: { readonly current: number };
  showToast: (msg: string, undo?: () => Promise<void>) => void;
  go: (v: View) => void;
}
