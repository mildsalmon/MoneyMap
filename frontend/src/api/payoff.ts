import { req } from "./core";
import type { Summary } from "./cashMonth";

export type Plan = Summary & { remaining: string; interest: string };
export type Review = {
  token: string;
  candidates: { date: string; title: string; required: boolean; source_key: string; amount: string }[];
};
export type Comparison = {
  actual_close: string; opening_principal: string; saved_interest: string;
  rates: { effective_date: string; annual_rate: string }[];
  baseline: Plan; payoff: Plan; warnings: string[];
  days: { date: string; baseline: string; payoff: string }[];
  periods: {
    date: string; source_key: string | null; baseline_principal: string; payoff_principal: string;
    baseline_interest: string; payoff_interest: string; saved: string;
  }[];
};

const money = (v: unknown) => typeof v === "string" && /^-?\d+$/.test(v);
const date = (v: unknown) => typeof v === "string" && /^\d{4}-\d{2}-\d{2}$/.test(v);

function valid(data: Comparison | Review, query: URLSearchParams) {
  if (!data || typeof data !== "object") return false;
  if ("candidates" in data) return typeof data.token === "string" && Array.isArray(data.candidates) &&
    data.candidates.every(c => date(c?.date) && typeof c.required === "boolean" && typeof c.title === "string" && typeof c.source_key === "string" && money(c.amount));
  return [data.actual_close, data.opening_principal, data.saved_interest].every(money) &&
    Array.isArray(data.rates) && data.rates[0]?.effective_date === query.get("as_of_date") &&
    data.rates.every(row => date(row?.effective_date) && typeof row.annual_rate === "string" && /^\d+(\.\d+)?$/.test(row.annual_rate)) &&
    Array.isArray(data.warnings) && data.warnings.every(s => typeof s === "string") &&
    Array.isArray(data.days) && data.days[0]?.date === query.get("as_of_date") && data.days.at(-1)?.date === query.get("through") &&
    data.days.every(d => date(d?.date) && money(d.baseline) && money(d.payoff)) &&
    [data.baseline, data.payoff].every(p => p && [p.interest, p.remaining, p.closing_balance, p.maximum_shortage].every(money)
      && (p.first_shortage_date === null || date(p.first_shortage_date))) &&
    Array.isArray(data.periods) && data.periods.length > 0 && data.periods.every(r => date(r?.date) &&
      (r.source_key === null || typeof r.source_key === "string") &&
      [r.baseline_principal, r.payoff_principal, r.baseline_interest, r.payoff_interest, r.saved].every(money));
}

type Identity = { scenario_id: number; inputs: Record<string, unknown> };

function matches(data: Identity, sid: number, query: URLSearchParams) {
  const inputs = data?.inputs;
  if (data?.scenario_id !== sid || !inputs) return false;
  const list = (key: string) => {
    const values = inputs[key];
    const sent = query.getAll(key);
    return Array.isArray(values) && values.length === sent.length && values.every((v, i) => String(v) === sent[i]);
  };
  return list("account_ids") && list("replace") && inputs.review === query.get("review") &&
    ["as_of_date", "through", "extra_date", "basis", "strategy", "first_due"].every(k => inputs[k] === query.get(k)) &&
    ["loan_id", "regular", "extra"].every(k => String(inputs[k]) === query.get(k)?.replace(/^0+(?=\d)/, ""));
}

export async function loadPayoff(sid: number, params: URLSearchParams, signal: AbortSignal) {
  const query = new URLSearchParams(params);
  query.delete("payoff");
  query.delete("month");
  const data = await req<(Comparison | Review) & Identity>(`/scenarios/${sid}/payoff-preview?${query}`, { signal });
  if (!matches(data, sid, query) || !valid(data, query)) throw new Error("상환 비교 응답을 확인할 수 없습니다.");
  return data;
}
