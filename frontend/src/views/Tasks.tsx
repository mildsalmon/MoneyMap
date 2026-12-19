import { Link, useLocation, useSearchParams } from "react-router-dom";
import { useState } from "react";
import { ChevronRight, Search, Star, LayoutGrid } from "lucide-react";
import { groups, tasks, taskIds, type TaskId, type Task } from "./taskCatalog";
import { queryMonth } from "../format";
import { monthEnd, offsetMonth } from "./categoryTrends";
import { statisticsToday } from "./statisticsQuery";
import "./tasks.css";

const normalize = (text: string) => text.normalize().replace(/\s/g, "").toLowerCase();

const storageKey = "moneymap.favorites";

function favorites(): TaskId[] {
  try {
    const raw: unknown = JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    return Array.isArray(raw) ? taskIds.filter(id => raw.includes(id)) : [];
  } catch { return []; }
}

export function Shortcuts() {
  const ids = new Set<TaskId>([...favorites(), "salary", "loan", "bills", "returns"]);
  return <nav className="task-shortcuts" aria-label="자주 쓰는 기능">
    {Array.from(ids).slice(0, 4).map(id => {
      const { icon: Icon, to, label } = tasks[id];
      return <Link key={id} to={to}><Icon aria-hidden="true" />{label}</Link>;
    })}
    <Link to="/tasks" aria-label="전체 기능 찾아보기"><LayoutGrid aria-hidden="true" />전체 기능</Link>
  </nav>;
}

export function Tasks() {
  const [saved, setSaved] = useState(favorites);
  const [failed, setFailed] = useState(false);
  const [only, setOnly] = useState(false);
  function toggle(id: TaskId) {
    const changed = saved.includes(id) ? saved.filter(key => key !== id) : [...saved, id];
    try {
      localStorage.setItem(storageKey, JSON.stringify(changed));
      setSaved(changed);
      setFailed(false);
    } catch { setFailed(true); }
  }
  const [params, setParams] = useSearchParams();
  const query = params.get("q") ?? "";
  const term = normalize(query);
  const selected = params.get("group");
  const ids = Object.entries(groups).find(([name]) => name === selected)?.[1] ?? taskIds;
  const visible = ids.filter(id => {
    const { title, label, screen, keywords, example, next }: Task = tasks[id];
    return (!only || saved.includes(id)) && normalize([title, label, screen, keywords, example, next].join(" ")).includes(term);
  });
  return <section className="tasks">
    <h1>무엇을 하고 싶으세요?</h1>
    <label className="task-search"><Search size={20} />
      <input type="search" aria-label="기능 검색" placeholder="월급, 카드값, 대출, 배당 등으로 검색" value={query}
        onChange={e => setParams(e.target.value ? { q: e.target.value } : {}, { replace: true })} />
    </label>
    <div className="task-filters">
      {["전체", ...Object.keys(groups)].map(name =>
        <button key={name} className="btn secondary" aria-pressed={name === (selected ?? "전체")}
          onClick={() => setParams(name === "전체" ? {} : { group: name }, { replace: true })}>{name}</button>)}
    </div>
    <div className="task-meta">
      <button className="btn secondary" aria-pressed={only} onClick={() => setOnly(!only)}>즐겨찾기만 보기</button>
      <p role="status">{visible.length}개 기능 · 즐겨찾기는 이 기기의 홈에 최대 4개까지 보여요.</p>
    </div>
    {failed && <p role="alert">이 브라우저에 즐겨찾기를 저장할 수 없습니다.</p>}
    {Object.entries(groups).map(([name, items]) => {
      const matches = items.filter(id => visible.includes(id));
      if (!matches.length) return null;
      return <section key={name}>
        <h2>{name}</h2>
        <div className="task-list">{matches.map(id => {
          const { icon: Icon, title, label, to, screen } = tasks[id];
          return <article key={id}>
            <Link to={to} aria-label={title}><Icon aria-hidden="true" /><span><small>{screen}</small>{title}</span></Link>
            <button aria-label={label + " 즐겨찾기"} aria-pressed={saved.includes(id)} onClick={() => toggle(id)}>
              <Star size={19} fill={saved.includes(id) ? "currentColor" : "none"} />
            </button>
          </article>;
        })}</div>
      </section>;
    })}
    {!visible.length && <p>{only ? "별을 누른 기능이 여기에 표시돼요." : "일치하는 기능이 없어요. 다른 단어로 검색해 보세요."}</p>}
    {!visible.length && <button className="btn secondary" onClick={() => { setOnly(false); setParams({}); }}>검색 지우고 전체 보기</button>}
  </section>;
}

function nextLink(id: TaskId, search: string) {
  const params = new URLSearchParams(search);
  const { href } = tasks[id];
  const today = statisticsToday();
  const month = queryMonth(params.get("month"), today);
  switch (id) {
    case "calendar":
      return href + "?" + new URLSearchParams({ start: month + "-01", end: monthEnd(month, today), basis: "settlement" });
    case "cash":
    case "bills":
    case "budget":
      return href + "?month=" + month;
    case "returns":
      return href + "?end=" + month;
    case "worth":
      return href + "?month=" + queryMonth(params.get("end"), offsetMonth(today.slice(0, 7), -1));
    case "spending": {
      const start = queryMonth(params.get("start")?.slice(0, 7) ?? null, today);
      const end = queryMonth(params.get("end")?.slice(0, 7) ?? null, today);
      return start === end ? href + "?month=" + start : href;
    }
    default:
      return href;
  }
}

export function TaskGuide() {
  const location = useLocation();
  const pathname = location.pathname.toLowerCase().replace(/\/+$/, "");
  const search = location.search;
  const payoff = new URLSearchParams(search).get("payoff") === "1";
  const id = /^\/scenarios\/\d+\/cash-month$/.test(pathname) ? (payoff ? "payoff" : "cash")
    : pathname === "/salaries" ? "salary" : taskIds.find(key => tasks[key].to === pathname);
  if (!id || id === "home" || id === "quick") return null;
  const { title, example, next, action, icon: Icon } = tasks[id];
  return <section className="task-guide" aria-label="사용 방법">
    <details key={id}>
      <summary><Icon size={18} aria-hidden="true" />{title}<small>예시</small></summary>
      <p><strong>예시</strong> {example}</p>
      <p><strong>다음</strong> {next}</p>
    </details>
    <Link to={nextLink(id, search)}>{action}<ChevronRight size={16} /></Link>
  </section>;
}
