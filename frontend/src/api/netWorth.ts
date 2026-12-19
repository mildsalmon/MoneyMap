import { req } from "./core";
import { exactOrMissing } from "./valuations";

type Account = { account_id: number; name: string };
type Balance = Account & {
  currency: string; archived: boolean; minor: string; rate: string | null;
  book: string | null; manual: boolean; liability: boolean; include_cash: boolean | null;
  mismatch: boolean; value: string | null;
};
export type Close = {
  day: string; assets: string; liabilities: string; subtotal: string; net_worth: string | null;
  missing: number[]; accounts: Balance[];
};
export type Cause = Account & {
  kind: "valuation" | "exchange" | "income" | "equity" | "unresolved"; amount: string | null;
};
export type Comparison = {
  opening: Close; closing: Close; change: string | null; net_income: string | null;
  valuation_change: string | null; exchange_change: string | null; other: string | null;
  fill_mismatch: boolean; income_unconfirmed: boolean; changes: Cause[]; income_sources: Cause[]; equity_sources: Cause[]; unresolved: Cause[];
};

const validAccount = (a: Account) => Number.isSafeInteger(a?.account_id) && typeof a.name === "string";
const integer = (value: unknown) => value !== null && exactOrMissing(value);
const validClose = (c: Close, month: string) => c?.day?.slice(0, 7) === month &&
  [c.assets, c.liabilities, c.subtotal].every(integer) && exactOrMissing(c.net_worth) &&
  Array.isArray(c.missing) && Array.isArray(c.accounts) && c.accounts.every(a =>
    validAccount(a) && integer(a.minor) && exactOrMissing(a.book) && exactOrMissing(a.value)
    && /^[A-Z]{3}$/.test(a.currency) && typeof a.manual === "boolean" && typeof a.liability === "boolean");

export async function loadComparison(start: string, end: string, signal: AbortSignal) {
  if (start >= end) throw new Error("비교월은 기준월보다 뒤여야 합니다.");
  const result = await req<Comparison>(`/net-worth?start=${start}&end=${end}`, { signal });
  if (!validClose(result?.opening, start) || !validClose(result?.closing, end)
    || typeof result.income_unconfirmed !== "boolean"
    || ![result.change, result.net_income, result.valuation_change, result.exchange_change, result.other].every(exactOrMissing)
    || typeof result.fill_mismatch !== "boolean"
    || ![result.changes, result.income_sources, result.equity_sources, result.unresolved].every(rows =>
      Array.isArray(rows) && rows.every(row => validAccount(row) && exactOrMissing(row.amount)))) {
    throw new Error("결산 응답을 확인할 수 없습니다.");
  }
  return result;
}
