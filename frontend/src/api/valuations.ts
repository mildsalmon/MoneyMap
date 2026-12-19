import { req } from "./core";

type Entry = {
  transaction_id: number; date: string; description: string; amount: string; currency: string;
  fill_earnings: string | null; fill_mismatch: boolean;
  rate: string | null; won: string | null; kind: "transfer" | "earnings" | "unknown";
};
export type Mark = {
  account_id: number; month: string; version: number; amount: string | null;
  include_cash: boolean; cash_amount: string | null; income_confirmed: boolean;
  opening: string | null; closing: string | null; net_deposit: string | null;
  realized: string | null; performance: string | null; valuation_gain: string | null;
  sources: Entry[];
};

export const exactOrMissing = (value: unknown) => value === null || (typeof value === "string" && /^-?\d+$/.test(value));

export async function loadMark(id: number, month: string, signal: AbortSignal) {
  const m = await req<Mark>(`/valuations?account_id=${id}&month=${month}`, { signal });
  if (m?.account_id !== id || m.month !== month || !Number.isSafeInteger(m.version) ||
    ![m.amount, m.cash_amount, m.opening, m.closing, m.net_deposit, m.realized, m.performance, m.valuation_gain].every(exactOrMissing)
    || typeof m.include_cash !== "boolean" || typeof m.income_confirmed !== "boolean"
    || !Array.isArray(m.sources) || !m.sources.every(s => s && exactOrMissing(s.won) &&
      exactOrMissing(s.fill_earnings) && typeof s.fill_mismatch === "boolean" &&
      typeof s.amount === "string" && exactOrMissing(s.amount) && /^[A-Z]{3}$/.test(s.currency)
      && Number.isSafeInteger(s.transaction_id) && typeof s.date === "string" && typeof s.description === "string")) {
    throw new Error("월말 평가 응답을 확인할 수 없습니다.");
  }
  return m;
}
