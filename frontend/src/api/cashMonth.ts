import { req } from "./core";

export type Summary = { closing_balance: string; first_shortage_date: string | null; maximum_shortage: string };
type Day = {
  date: string; actual: string; actual_close: string | null; today_unsettled: string | null;
  confirmed: string; forecast: string; assumptions: string; baseline_balance: string; balance: string;
};
export type Notice = { id: number; title: string; amount: string; due_date: string; settlement_date: string | null };
type Report = {
  accounts: { id: number; name: string; path: string }[];
  scenario_name: string;
  baseline_name: string;
  scenario_opening_balance: string | null;
  warnings: string[];
  scenario_id: number;
  month: string;
  as_of_date: string;
  account_ids: number[];
  opening_balance: string | null;
  baseline: Summary | null;
  scenario: Summary | null;
  days: Day[];
  scheduled: Notice[];
  overdue_unsettled: Notice[];
  unscheduled_settlement: Notice[];
  unassigned: Notice[];
};

const integer = (value: unknown) => typeof value === "string" && /^-?\d+$/.test(value);
const day = (value: unknown) => typeof value === "string" && /^\d{4}-\d{2}-\d{2}$/.test(value);
const validId = (value: number) => Number.isSafeInteger(value) && value > 0;

function validReport(data: Report, query: URLSearchParams, sid: number) {
  const ids = new Set(query.getAll("account_ids").map(Number));
  if (data?.scenario_id !== sid || typeof data.scenario_name !== "string" || data.month !== query.get("month") ||
    data.as_of_date !== query.get("as_of_date") || !Array.isArray(data.accounts) || !Array.isArray(data.days) ||
    typeof data.baseline_name !== "string" || !Array.isArray(data.warnings) || !data.warnings.every(item => typeof item === "string") ||
    !data.accounts.every(row => validId(row?.id) && typeof row.name === "string" && typeof row.path === "string") ||
    new Set(data.accounts.map(row => row.id)).size !== data.accounts.length ||
    !Array.isArray(data.account_ids) || data.account_ids.length !== ids.size ||
    new Set(data.account_ids).size !== ids.size ||
    !data.account_ids.every(id => ids.has(id) && data.accounts.some(account => account.id === id))) return false;
  if (!ids.size) return data.days.length === 0 && data.opening_balance === null && data.baseline === null && data.scenario === null;
  const end = new Date(`${data.month}-01T00:00:00Z`);
  end.setUTCMonth(end.getUTCMonth() + 1, 0);
  return integer(data.opening_balance) && integer(data.scenario_opening_balance) && data.days.length === end.getUTCDate() &&
    data.days.every((row, index) => row?.date === `${data.month}-${String(index + 1).padStart(2, "0")}` &&
      [row.actual, row.confirmed, row.forecast, row.assumptions, row.balance, row.baseline_balance].every(integer) &&
      (row.date <= data.as_of_date ? integer(row.actual_close) : row.actual_close === null) &&
      (row.date === data.as_of_date ? integer(row.today_unsettled) : row.today_unsettled === null)) &&
    [data.baseline, data.scenario].every(summary => summary && integer(summary.closing_balance) && integer(summary.maximum_shortage) &&
      (summary.first_shortage_date === null || data.days.some(row => row.date === summary.first_shortage_date))) &&
    [data.scheduled, data.overdue_unsettled, data.unscheduled_settlement, data.unassigned].every(list => Array.isArray(list) &&
      list.every(row => validId(row?.id) && typeof row.title === "string" && integer(row.amount) &&
        day(row.due_date) && (row.settlement_date === null || day(row.settlement_date))));
}

export async function loadCashMonth(sid: number, query: URLSearchParams, signal: AbortSignal) {
  if (!query.getAll("account_ids").every(id => /^\d+$/.test(id) && validId(Number(id)))) {
    throw new Error("선택한 계정 번호를 확인하세요.");
  }
  const data = await req<Report>(`/scenarios/${sid}/cash-month?${query}`, { signal });
  if (!validReport(data, query, sid)) throw new Error("월간 현금표 응답을 확인할 수 없습니다.");
  return data;
}
