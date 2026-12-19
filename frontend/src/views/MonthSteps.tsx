import { ChevronLeft, ChevronRight } from "lucide-react";
import { queryMonth } from "../format";
import { offsetMonth } from "./categoryTrends";
import { statisticsToday } from "./statisticsQuery";

export function MonthSteps({ month, choose, disabled, max = "9999-12" }: {
  month: string; choose: (next: string) => void; disabled?: boolean; max?: string;
}) {
  const current = statisticsToday().slice(0, 7);
  const invalid = !queryMonth(month, "");
  return <div className="month-steps" role="group" aria-label="월 이동">
    <button type="button" aria-label="이전 달" disabled={disabled || invalid || month <= "0001-01"}
      onClick={() => choose(offsetMonth(month, -1))}><ChevronLeft size={18} /></button>
    <button type="button" disabled={disabled || month === current || current > max} onClick={() => choose(current)}>이번 달</button>
    <button type="button" aria-label="다음 달" disabled={disabled || invalid || month >= max}
      onClick={() => choose(offsetMonth(month, 1))}><ChevronRight size={18} /></button>
  </div>;
}
