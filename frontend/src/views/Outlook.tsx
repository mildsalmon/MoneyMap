import { ChevronDown } from "lucide-react";
import type { SeriesPoint } from "../api";
import { fmtDelta, fmtWon } from "../format";

function Trend({ points }: { points: SeriesPoint[] }) {
  const start = points[0], end = points.at(-1)!;
  const values = points.map(point => point.net_worth);
  const low = Math.min(...values), high = Math.max(...values);
  const first = Date.parse(start.date), duration = Date.parse(end.date) - first;
  if (!(duration > 0)) return null;
  const path = points.map(({ date, net_worth }, i) => {
    const x = 5 + (Date.parse(date) - first) / duration * 490;
    const y = high === low ? 54 : 98 - (net_worth - low) / (high - low) * 88;
    return i ? `H${x}V${y}` : `M5,${y}`;
  }).join("");
  return <>
    <svg viewBox="0 0 500 110" aria-hidden="true">
      <defs><linearGradient id="forecast-fill" x2="0" y2="1">
        <stop stopColor="#3183ff" stopOpacity=".22" /><stop offset="1" stopColor="#3183ff" stopOpacity="0" />
      </linearGradient></defs>
      <path d={path + "V110H5Z"} fill="url(#forecast-fill)" />
      <path d={path} stroke="#2169de" strokeLinejoin="round" strokeWidth="3.5" fill="none" />
    </svg>
    <div className="outlook-axis"><span>{start.date}</span><span>{end.date}</span></div>
  </>;
}

export function Outlook({ current, points, loading }: {
  current?: bigint; points?: SeriesPoint[]; loading: boolean;
}) {
  const end = points?.at(-1);
  const delta = current !== undefined && end ? BigInt(end.net_worth) - current : undefined;
  return <div className="outlook">
    <div className="cell">
      <h1>현재 순자산</h1>
      <h2 className="hero" aria-label={`대시보드, 오늘 순자산 ${current === undefined ? "확인 중" : fmtWon(current)}`}>
        {current === undefined ? "—" : fmtWon(current)}
      </h2>
      {delta !== undefined && <p><strong>{fmtDelta(delta)}</strong> 예상 변화</p>}
      <button onClick={() => document.getElementById("balance-detail")?.focus()}>
        자산과 빚 살펴보기 <ChevronDown size={16} />
      </button>
    </div>
    <section aria-label="예상 순자산">
      {end && points ? <>
        <p>{end.date} 예상 <b>{fmtWon(end.net_worth)}</b></p>
        <Trend points={points} />
        <small>원화 거래와 반복 규칙 기준 · 직접 등록한 납부 일정은 통장 전망에서 확인하세요.</small>
      </> : <p>{loading ? "예상 순자산을 계산하고 있어요." : "표시할 예상 순자산이 없어요. 아래 자산의 흐름을 확인하세요."}</p>}
    </section>
  </div>;
}
