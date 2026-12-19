import { statisticsToday } from "./statisticsQuery";
import { HomeCash } from "./HomeCash";
import { Outlook } from "./Outlook";
import { Shortcuts } from "./Tasks";
import { Link } from "react-router-dom";
import { DashboardExpenses } from "./DashboardExpenses";
import { rankExpenses } from "./expenseRanks";
import { historyPreset } from "./historyQueryState";
import { useMemo, useState } from "react";
import { ArrowDownLeft, ArrowUpRight, CalendarDays, PenLine, Repeat, ScrollText, Wallet } from "lucide-react";
import "./dashboard.css";
import { DashboardBalances } from "./DashboardBalances";
import { api, chartToggles } from "../api";
import { fmtWon } from "../format";
import { ProjectionChart } from "../chart/ProjectionChart";
import type { ViewProps } from "../App";
import { useQuery } from "./scenarios/useQuery";

const FUTURE = [
  { m: 3, label: "3개월" },
  { m: 6, label: "6개월" },
  { m: 12, label: "1년" },
];

function ClosingLinks() {
  return <div className="closing-links">
    <Link to="/valuations">투자 계정 평가</Link>
    <Link to="/net-worth">월말 순자산 비교</Link>
  </div>;
}

export function Dashboard({ gen, go }: ViewProps) {
  const [months, setMonths] = useState(3);
  const today = statisticsToday();
  const supportQuery = useQuery(`dashboard-inputs:${today}:${gen}`, signal => Promise.all([api.accounts(signal), api.transactions(1, signal, true), api.rules(1, signal)]));
  const balancesQuery = useQuery(`dashboard-balances:${today}:${gen}`, api.dashboardBalances);
  const projectionQuery = useQuery(`dashboard-projection:${today}:${months}:${gen}`, signal => api.projection(months, chartToggles.get(), signal));
  const accounts = supportQuery.data?.[0] ?? [];
  const txns = supportQuery.data?.[1] ?? [];
  const rulesCount = supportQuery.data?.[2].length ?? 0;
  const balances = balancesQuery.data;
  const series = projectionQuery.data?.series.filter(series => series.points.length > 0);

  const period = historyPreset("this-month", today);
  const month = period.start.slice(0, 7);
  const accountById = useMemo(() => new Map(accounts.map(a => [a.id, a])), [accounts]);

  const { income, expense, ranks } = useMemo(() => {
    let income = 0n, expense = 0n;
    const byExpense = new Map<number, bigint>();
    for (const t of txns) {
      if (!t.date.startsWith(month)) continue;
      if (!t.postings.every(p => p.amount.currency === "KRW" && accountById.get(p.account_id)?.currency === "KRW")) continue;
      for (const p of t.postings) {
        const ty = accountById.get(p.account_id)?.type;
        const minor = BigInt(p.exact_minor ?? p.amount.amount);
        if (ty === "income") income -= minor; // 수익은 대변(−)
        if (ty === "expense") {
          expense += minor;
          byExpense.set(p.account_id, (byExpense.get(p.account_id) ?? 0n) + minor);
        }
      }
    }
    return { income, expense, ranks: rankExpenses(accountById, byExpense) };
  }, [txns, month, accountById]);

  // 온보딩 (D11): 3단계 완료 전에는 빈 차트를 보여주지 않는다
  const hasAccounts = accounts.some((a) => (a.type === "asset" || a.type === "liability") && !a.archived);
  // 개시잔액: 실제 기록(거래) 또는 0원 확인이 하나라도 있으면 완료로 본다
  // (0원 확인은 거래를 만들 수 없어 localStorage 표시 — 계정 화면의 "기록" 버튼)
  const [zeroConfirmed] = useState<number[]>(() => {
    try {
      return JSON.parse(localStorage.getItem("moneymap.opening_zero") ?? "[]");
    } catch {
      return [];
    }
  });
  const hasOpening =
    txns.length > 0 ||
    zeroConfirmed.length > 0 ||
    localStorage.getItem("moneymap.opening_skipped") === "1"; // 구버전 호환
  const hasRules = rulesCount > 0;
  if (balances && supportQuery.data && !(hasAccounts && hasOpening)) {
    const steps = [
      { done: hasAccounts, label: "계정 만들기 — 통장·카드·대출 등록", goTo: "accounts" as const },
      { done: hasOpening, label: "개시잔액 입력 — 잔액이 0원이어도 '기록'으로 확인", goTo: "accounts" as const },
      { done: hasRules, label: "반복 규칙 등록 — 월급·월세·카드값", goTo: "rules" as const },
    ];
    const next = steps.find((s) => !s.done);
    return (
      <div className="empty-wrap">
        <div className="empty">
          <h1 style={{ fontSize: 19, marginBottom: 6 }}>장부를 시작해볼까요?</h1>
          <p style={{ color: "var(--muted)", fontSize: 13.5 }}>세 단계면 첫 미래 자산 곡선을 볼 수 있습니다.</p>
          <div className="steps">
            {steps.map((s, i) => (
              <div key={i} className={`step ${s.done ? "done" : ""}`}>
                <span className="n">{s.done ? "✓" : i + 1}</span>
                <span>{s.label}</span>
              </div>
            ))}
          </div>
          {next && (
            <button className="btn primary" onClick={() => go(next.goTo)}>
              {steps.indexOf(next) + 1}단계 — {next.label.split(" — ")[0]} →
            </button>
          )}
          <p style={{ color: "var(--faint)", fontSize: 12, marginTop: 10 }}>완료하면 이 자리에 순자산 차트가 나타납니다</p>
          <Shortcuts />
          <ClosingLinks />
        </div>
      </div>
    );
  }

  return (
    <div className="dashboard-page">
      <header className="dashboard-heading">
        <div>
          <p>원화(KRW) 기준 · 모든 항목과 계정이 원화인 거래만 합산해요.</p>
        </div>
        <time dateTime={today}><CalendarDays size={16} aria-hidden="true" />{new Intl.DateTimeFormat("ko-KR", { year: "numeric", month: "long", day: "numeric", weekday: "short" }).format(new Date(`${today}T12:00:00`))}</time>
      </header>
      {supportQuery.error && <p className="banner err" role="alert">장부 정보를 불러오지 못했습니다. {supportQuery.error} <button className="btn secondary" onClick={supportQuery.reload}>다시 불러오기</button></p>}
      {!supportQuery.data && !supportQuery.error && <p role="status">장부 정보 확인 중…</p>}
      <div className="strip">
        <Outlook current={balances?.net_worth} points={series?.find(row => row.kind === "baseline")?.points}
          loading={!projectionQuery.data && !projectionQuery.error} />
        <Shortcuts />
        {hasAccounts && hasOpening && <HomeCash gen={gen} today={today} />}
        <div className="monthly-totals">
            <div className="cell">
              <span className="dashboard-metric-icon" aria-hidden="true"><ArrowDownLeft size={23} /></span>
              <span className="metric-label">이번 달 수입</span>
              <div className="v num">{supportQuery.data ? fmtWon(income) : "…"}</div>
            </div>
            <div className="cell">
              <span className="dashboard-metric-icon" aria-hidden="true"><ArrowUpRight size={23} /></span>
              <span className="metric-label">이번 달 지출</span>
              <div className="v num">{supportQuery.data ? fmtWon(expense) : "…"}</div>
            </div>
            <div className="cell">
              <span className="dashboard-metric-icon" aria-hidden="true"><Wallet size={23} /></span>
              <span className="metric-label">이번 달 순수입</span>
              <div className="v num">{supportQuery.data ? fmtWon(income - expense) : "…"}</div>
            </div>
        </div>
      </div>
      <ClosingLinks />
      <div className="dashboard-workspace">
        <div className="dashboard-overview">
          <section className="dashboard-projection" aria-labelledby="dashboard-projection-heading">
            <div className="dashboard-panel-heading">
              <div><h2 id="dashboard-projection-heading">자산의 흐름</h2><p>기록에서 시작해 앞으로의 순자산까지</p></div>
              <div className="filters">
                <span>미래</span>
                <div className="seg" role="group" aria-label="미래 전망 기간">
                  {FUTURE.map((f) => (
                    <button key={f.m} className={months === f.m ? "on" : ""} aria-pressed={months === f.m} onClick={() => setMonths(f.m)}>
                      {f.label}
                    </button>
                  ))}
                </div>
              </div>
            </div>
            <p className="dashboard-chart-note">실제는 기록 시작일부터 오늘까지, 미래는 원화 거래와 원화 반복 규칙 기준입니다. 시나리오 탭에서 최대 3개를 선택할 수 있습니다.</p>
            <p id="dashboard-chart-scroll-hint" className="dashboard-chart-scroll-hint">차트는 좌우로 스크롤할 수 있습니다. 표로도 확인할 수 있어요.</p>
            <div className="dashboard-chart-content" role="region" aria-label="자산 흐름 차트와 표" aria-describedby="dashboard-chart-scroll-hint" tabIndex={0}>
              {projectionQuery.data?.warnings?.map(w => <p className="banner info" key={w}>{w}</p>)}
              {projectionQuery.error && <p role="alert">전망을 불러오지 못했습니다. {projectionQuery.error} <button className="btn secondary" onClick={projectionQuery.reload}>다시 계산</button></p>}
              {!projectionQuery.data && !projectionQuery.error && <p role="status">전망 계산 중…</p>}
              {projectionQuery.data && series?.length === 0 && <p>표시할 전망이 없습니다.</p>}
              {series && series.length > 0 && <ProjectionChart series={series} today={today} />}
            </div>
          </section>
        </div>

        <aside className="dashboard-context" aria-label="장부 관리">
          <section className="dashboard-rules-summary">
            <span className="dashboard-context-icon" aria-hidden="true"><Repeat size={22} /></span>
            <h2>반복되는 돈의 흐름</h2>
            <p>등록한 반복 규칙</p>
            <div className="dashboard-rule-count">{supportQuery.data ? <>{rulesCount.toLocaleString("ko-KR")}<span>개</span></> : "…"}</div>
            <p className="dashboard-context-note">월급과 고정 지출을 관리하고 미래 자산 전망에 반영하세요.</p>
            <button className="btn primary" onClick={() => go("rules")}>반복 규칙 관리</button>
          </section>
          <section className="dashboard-quick-actions" aria-labelledby="dashboard-quick-heading">
            <h2 id="dashboard-quick-heading">바로 시작하기</h2>
            <button onClick={() => go("input")}><span className="dashboard-context-icon" aria-hidden="true"><PenLine size={18} /></span><span>새 거래 기록<small>오늘의 수입과 지출 남기기</small></span><ArrowUpRight size={16} aria-hidden="true" /></button>
            <button onClick={() => go("history")}><span className="dashboard-context-icon" aria-hidden="true"><ScrollText size={18} /></span><span>거래 모두 보기<small>지난 기록 확인하고 수정하기</small></span><ArrowUpRight size={16} aria-hidden="true" /></button>
          </section>
        </aside>
      </div>

      {/* 모든 계정과 월별 지출을 생략 없이 표시한다. */}
      <div className="two" id="balance-detail" tabIndex={-1}>
        <DashboardBalances accounts={accounts} balances={balances}
          ready={!!supportQuery.data && !!balances} unavailable={!!supportQuery.error || !!balancesQuery.error}
          error={balancesQuery.error} reload={balancesQuery.reload} />
        <DashboardExpenses {...ranks} start={period.start} end={period.end} ready={!!supportQuery.data} />
      </div>
    </div>
  );
}
