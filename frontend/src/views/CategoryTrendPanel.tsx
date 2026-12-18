import { useLayoutEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link } from "react-router-dom";
import { fmtAbbrev, fmtWon } from "../format";
import { historySearch } from "./historyQueryState";
import { ExpenseCalendar } from "./ExpenseCalendar";
import { monthEnd, offsetMonth, trendMonths, trendPoint, type Ledger, type Metric, type SeriesKey } from "./categoryTrends";
import type { Filters } from "./moneyFlowModel";
import "./categoryTrends.css";

type Series = SeriesKey & {
  name: string;
  color: string;
  points: ReturnType<typeof trendPoint>[];
};
type Mode = "summary" | "trend" | "compare";
const palette = ["var(--accent)", "var(--chart-baseline)", "#BC570F", "var(--chart-s1)", "var(--chart-s3)", "#A22B56"];
const format = (value: bigint, metric: Metric) => metric === "amount" ? fmtWon(value) : value.toLocaleString("ko-KR") + "건";

function pointLink(item: Series, month: string, today: string, v: bigint, metric: Metric) {
  const path = "/money-flow/history" + historySearch({
    accountId: String(item.id), accountScope: item.subtree ? "subtree" : "direct",
    start: month + "-01", end: monthEnd(month, today), page: 1, tag: "",
  });
  return { path, label: month + " " + item.name + " " + format(v, metric) };
}

function LinePlot({ series, months, today, metric, compare, average }: {
  series: Series[]; months: string[]; today: string; metric: Metric; compare: boolean; average: boolean;
}) {
  const [choices, setChoices] = useState<{ label: string; path: string }[]>([]);
  const viewport = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(0);
  useLayoutEffect(() => {
    const el = viewport.current!;
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    return () => observer.disconnect();
  }, []);
  const plotWidth = Math.max(width, months.length * 76);
  useLayoutEffect(() => {
    const el = viewport.current!;
    el.scrollLeft = el.scrollWidth;
  }, [width, months.length, months.at(-1)]);

  const lines = series.flatMap(item => {
    const fields = compare ? ["previous", "value"] as const : average ? ["average", "value"] as const : ["value"] as const;
    return fields.map(field => ({ item, field, values: item.points.map(p => p[field]) }));
  });
  let low = 0, high = 0;
  for (const { values } of lines) for (const v of values) {
    if (v === null) continue;
    low = Math.min(low, Number(v));
    high = Math.max(high, Number(v));
  }
  const step = Math.max(1, Math.ceil((high - low) / 4));
  low = Math.floor(low / step) * step;
  high = Math.max(low + step, Math.ceil(high / step) * step);
  const ticks = Array.from({ length: Math.round((high - low) / step) + 1 }, (_, i) => low + step * i);
  const labels = ticks.map(v => Math.abs(v) < 100_000 ? v.toLocaleString("ko-KR") : fmtAbbrev(v));
  const x = (i: number) => (i + .5) * plotWidth / months.length;
  const y = (v: number | bigint) => 18 + (high - Number(v)) / (high - low) * 188;

  function linksAt(index: number, center: number, radius: number) {
    return lines.flatMap(({ item, field, values }) => {
      const v = values[index];
      if (field === "average" || typeof v !== "bigint" || Math.abs(y(v) - center) > radius) return [];
      const month = field === "previous" ? offsetMonth(months[index], -12) : months[index];
      return [pointLink(item, month, today, v, metric)];
    });
  }

  return <><div className="ct-plot">
    <div aria-hidden="true" className="ct-axis">{ticks.map((v, i) => <span key={v} style={{ top: y(v) }}>{labels[i]}</span>)}</div>
    <div className="ct-scroll" ref={viewport}>
      <svg width={plotWidth} height="250" aria-label={metric === "amount" ? "월별 금액 (원)" : "월별 거래 건수 (건)"}>
        {ticks.map(v => <line key={v} x1={0} x2={plotWidth} y1={y(v)} y2={y(v)} stroke={v === 0 ? "var(--line-strong)" : "var(--line)"} />)}
        {months.map((m, i) => <text key={m} x={x(i)} y="234" textAnchor="middle">{m}</text>)}
        {lines.map(({ item, field, values }) => {
          const d = values.map((v, i) => v === null ? "" :
            `${i && values[i-1] !== null ? "L" : "M"}${x(i)},${y(v)}`).join(" ");
          return <path key={item.id + field} d={d} stroke={item.color} strokeWidth="2.5" fill="none"
            strokeDasharray={field === "value" ? undefined : "6 5"} />;
        })}
        {lines.map(({ item, field, values }) => values.map((v, i) => {
          if (v === null) return null;
          const key = item.id + field + i;
          if (field === "average" || typeof v === "number") return <circle key={key} cx={x(i)} cy={y(v)} r="3" fill={item.color} pointerEvents="none" />;
          const month = field === "previous" ? offsetMonth(months[i], -12) : months[i];
          const { label, path } = pointLink(item, month, today, v, metric);
          return <Link key={key} to={path} aria-label={label}
            onClick={event => {
              if (event.detail === 0 || event.ctrlKey || event.metaKey || event.shiftKey) return;
              const nearby = linksAt(i, y(v), window.matchMedia("(pointer: coarse)").matches ? 44 : 14);
              if (nearby.length > 1) {
                event.preventDefault();
                setChoices(nearby);
              }
            }}>
            <title>{label}</title>
            <circle className="ct-hit" cx={x(i)} cy={y(v)} r="22" fill="transparent" />
            <circle cx={x(i)} cy={y(v)} r={field === "previous" ? 7 : 5} stroke={item.color}
              fill={field === "previous" ? "var(--surface)" : item.color} strokeWidth="2" />
          </Link>;
        }))}
      </svg>
    </div>
  </div>
    {!!choices.length && <div role="group" aria-label="겹친 점의 거래 내역" className="mf-controls ct-links">
      {choices.map(c => <Link key={c.path} to={c.path}>{c.label}</Link>)}
      <button onClick={() => setChoices([])}>닫기</button>
    </div>}
  </>;
}

export type TrendState = {
  mode: Mode; kind: "expense" | "income"; metric: Metric; length: number; moving: boolean;
  parent: string; selection: number[] | null; calendar: string; weekStart: "sun" | "mon";
};
export const initialTrend: TrendState = {
  mode: "summary", kind: "expense", metric: "amount", length: 12, moving: false,
  parent: "", selection: null, calendar: "", weekStart: "sun",
};

export function CategoryTrendPanel({ data, today, end, filters, children, gen, state, update }: {
  data: Ledger; today: string; end: string; filters: Filters; children: ReactNode;
  gen: number; state: TrendState; update: (change: Partial<TrendState>) => void;
}) {
  const { mode, kind, metric, length, moving, parent, selection, calendar, weekStart } = state;
  const setSelection = (selection: number[] | null) => update({ selection });
  const tabs = <div className="ct-tabs">
    {(["summary", "trend", "compare"] as const).map((tab, i) =>
      <button key={tab} onClick={() => update({ mode: tab })} aria-pressed={mode === tab}>
        {["기간별 수지", "분류별 추이", "전년 동월 비교"][i]}
      </button>)}
  </div>;
  const compare = mode === "compare", average = !compare && moving;
  const firstMonth = calendar && calendar < data.firstMonth ? calendar : data.firstMonth;
  const months = useMemo(() => trendMonths(firstMonth, end, length), [firstMonth, end, length]);
  const { salaryOnly, excludeTax } = filters;
  const roots = useMemo(() => {
    if (mode === "summary") return [];
    const retained = calendar && selection ? { ids: selection, subtree: !parent } : undefined;
    return data.report("", { salaryOnly, excludeTax }, retained)[kind];
  }, [mode, data, salaryOnly, excludeTax, kind, calendar, selection, parent]);
  const nested = roots.filter(c => c.children.some(child => child.id !== c.id));
  const group = nested.find(c => String(c.id) === parent);
  const options = useMemo(() => (group ? group.children : roots).map(({ id, name }) => {
    const key = { id, subtree: !group };
    const points = months.map(m => trendPoint(data, key, m, metric));
    const total = points.reduce((sum, p) => sum + (p.value ?? 0n), 0n);
    return { ...key, name, points, total };
  }).sort((a, b) => a.total === b.total ? a.id - b.id : a.total > b.total ? -1 : 1), [group, roots, data, months, metric]);

  const byId = new Map(options.map(o => [o.id, o]));
  const available = selection?.filter(id => byId.has(id));
  const selected = available && (calendar || available.length || selection?.length === 0)
    ? available : options.slice(0, 3).map(o => o.id);
  // A new drill-down or "top 3" starts with a ranking. Pin its IDs before
  // the next refresh so deleting the last posting cannot switch the scope.
  useLayoutEffect(() => {
    if (mode !== "summary" && calendar && selection === null && selected.length) {
      update({ selection: selected });
    }
  }, [mode, calendar, selection, selected, update]);
  if (mode === "summary") return <>{tabs}{children}</>;
  const series: Series[] = selected.map((id, i) => ({
    ...byId.get(id)!, color: palette[i] ?? `hsl(${i * 137.5} 62% 36%)`,
  }));
  return <>{tabs}
    <section aria-label="분류별 그래프" className="ct-panel">
      <div className="mf-controls">
        <select aria-label="수입 또는 지출" value={kind} onChange={e => {
          update({ kind: e.target.value === "income" ? "income" : "expense", parent: "", selection: null, calendar: "" });
        }}><option value="expense">지출</option><option value="income">수입</option></select>
        <select aria-label="조회 기간" value={length} onChange={e => update({ length: Number(e.target.value) })}>
          <option value="6">최근 6개월</option><option value="12">최근 12개월</option><option value="0">전체 기간</option>
        </select>
        <select aria-label="표시 기준" value={metric} onChange={e => update({ metric: e.target.value === "count" ? "count" : "amount" })}>
          <option value="amount">금액</option><option value="count">거래 건수</option>
        </select>
        <select aria-label="세부 분류" value={group?.id ?? ""} onChange={e => update({ parent: e.target.value, selection: null })}>
          <option value="">대분류 전체</option>
          {nested.map(c => <option key={c.id} value={c.id}>{c.name} 세부</option>)}
        </select>
        {!compare && <label><input type="checkbox" checked={moving} onChange={e => update({ moving: e.target.checked })} />3개월 이동평균</label>}
        <div role="group" aria-label="분류 선택" className="mf-controls">
          <button disabled={!options.length} onClick={() => setSelection(null)}>상위 3개</button>
          <button disabled={selected.length === options.length} onClick={() => setSelection(options.map(o => o.id))}>모두 선택</button>
          <button disabled={!selected.length} onClick={() => setSelection([])}>모두 해제</button>
        </div>
      </div>
      <div className="ct-choices">{options.map(o => {
        const active = series.find(s => s.id === o.id);
        return <label key={o.id}><input type="checkbox" checked={!!active} style={{ accentColor: active?.color }}
          onChange={() => setSelection(active ? selected.filter(id => id !== o.id) : [...selected, o.id])} />{o.name}</label>;
      })}</div>
      {!months.length ? <p>해당 기간에 거래 기록이 없습니다.</p> : !series.length ? <p>{options.length ? "비교할 분류를 선택하세요." : "조건에 맞는 분류가 없습니다."}</p> : <>
        <div className="mf-row">
          <h2>{months[0]} ~ {end} · {metric === "count" ? "거래 건수 (건)" : "금액 (원)"}</h2>
          <span className="muted">{compare ? "실선은 선택 기간, 점선은 전년 동월" : average ? "점선은 3개월 이동평균" : "점을 누르면 해당 월의 거래 내역이 열립니다."}</span>
        </div>
        <LinePlot key={[kind, metric, mode, parent, end, length, ...selected].join(":")} {...{ series, months, today, metric, compare, average }} />
        <p className="muted">기록이 없는 달은 선이 끊깁니다. {end === today.slice(0, 7) && `이번 달은 ${today}까지입니다. `}
          {compare && "전년은 해당 월 전체를 표시합니다. "}
          {metric === "count" && "환불을 포함하며 한 거래는 분류마다 한 번만 셉니다."}</p>
        {kind === "expense" && months.includes(calendar) && <ExpenseCalendar month={calendar} ids={selected} subtree={!group}
          gen={gen} weekStart={weekStart} changeWeek={weekStart => update({ weekStart })}
          total={series.reduce((sum, item) => sum + (data.statistics(calendar, item.id, item.subtree)?.amount ?? 0n), 0n)} />}
        <div className="table-scroll ct-values">
          <table className="ledger" aria-label="월별 분류 값">
            <thead><tr><th>월</th>{series.map(s => <th className="num" key={s.id}><i style={{ color: s.color }} />{s.name}</th>)}</tr></thead>
            <tbody>{months.map((m, i) => <tr key={m}><th scope="row">
              {kind === "expense" ? <button aria-label={`${m} 지출 달력`} aria-expanded={calendar === m}
                onClick={() => update({ calendar: calendar === m ? "" : m, selection: selected })}>{m}</button> : m}
            </th>
              {series.map(s => {
                const p = s.points[i];
                const link = (month: string, v: bigint | null) => {
                  if (v === null) return "기록 없음";
                  const { path, label } = pointLink(s, month, today, v, metric);
                  return <Link aria-label={label} to={path}>{format(v, metric)}</Link>;
                };
                return <td className="num" key={s.id}>{link(m, p.value)}
                  {compare && <div>전년 {link(offsetMonth(m, -12), p.previous)}</div>}
                  {average && <div>평균 {p.average === null ? "—" : typeof p.average === "bigint" ? fmtWon(p.average) : p.average.toFixed(1) + "건"}</div>}
                </td>;
              })}</tr>).reverse()}</tbody>
          </table>
        </div>
      </>}
    </section>
  </>;
}
