import { req } from "./core";

type ExpenseHint = { account_id: number; category_id: number | null };
export type EntryHints = { payments: number[]; expenses: ExpenseHint[] };

const validId = (id: unknown) => typeof id === "number" && Number.isSafeInteger(id) && id > 0;
const maxHints = 5;

export async function entryHints(memo: string, date: string, signal: AbortSignal) {
  const query = new URLSearchParams({ memo, date });
  const result = await req<EntryHints>(`/transaction-input/entry-hints?${query}`, { signal });
  if (!Array.isArray(result?.payments) || result.payments.length > maxHints || !result.payments.every(validId)
    || !Array.isArray(result.expenses) || result.expenses.length > maxHints
    || !result.expenses.every(hint => validId(hint?.account_id) && (hint.category_id === null || validId(hint.category_id)))) {
    throw new Error("잘못된 거래 추천 응답입니다.");
  }
  return result;
}
