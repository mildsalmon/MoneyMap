import type { ledger } from "./moneyFlowModel";

export type Ledger = ReturnType<typeof ledger>;
export type Metric = "amount" | "count";
export type SeriesKey = { id: number; subtree: boolean };

export function offsetMonth(month: string, offset: number) {
  const date = new Date(month + "-01T00:00:00Z");
  date.setUTCMonth(date.getUTCMonth() + offset);
  return date.toISOString().slice(0, 7);
}

export function monthEnd(month: string, today?: string) {
  if (month === today?.slice(0, 7)) return today;
  const date = new Date(month + "-01T00:00:00Z");
  date.setUTCMonth(date.getUTCMonth() + 1, 0);
  return date.toISOString().slice(0, 10);
}

export function trendMonths(first: string, end: string, length: number) {
  const start = length ? offsetMonth(end, 1 - length) : first;
  const months: string[] = [];
  for (let m = start; m <= end; m = offsetMonth(m, 1)) months.push(m);
  return months;
}

export function trendPoint(data: Ledger, key: SeriesKey, month: string, metric: Metric) {
  const read = (offset: number) => data.statistics(offsetMonth(month, offset), key.id, key.subtree)?.[metric] ?? null;
  const value = read(0), last = read(-1), before = read(-2);
  const sum = value === null || last === null || before === null ? null : value + last + before;
  // Integer division truncates toward zero. A third of a won never produces a tie.
  const average = sum === null ? null : metric === "count" ? Number(sum) / 3 :
    (sum + (sum < 0n ? -1n : 1n)) / 3n;
  return { value, average, previous: read(-12) };
}
