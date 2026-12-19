import { req } from "./core";
import { isTransactionDetail } from "./transactionEditResponse";
import type { Txn, HistoryPage, OpeningBalanceRecord, LastPair, RecentInput, TransactionDetail, TransactionEditBody, TransactionEditResult } from "./types";

type CreateTransactionBody = {
  date: string;
  description?: string;
  memo?: string;
  tags?: string[];
  postings: { category_id?: number | null; account_id: number; amount: number }[];
};

const pendingCreates = new Map<string, Promise<Txn>>();

function createKey(body: CreateTransactionBody) {
  return JSON.stringify([
    body.date,
    body.description ?? "",
    body.memo ?? "",
    body.tags ?? [],
    body.postings.map(posting => [posting.account_id, posting.amount, posting.category_id ?? null]),
  ]);
}

function createTransaction(body: CreateTransactionBody, signal?: AbortSignal) {
  const key = createKey(body);
  const existing = pendingCreates.get(key);
  if (existing) return existing;
  const pending = req<Txn>("/transactions", {
    signal,
    method: "POST",
    body: JSON.stringify(body),
  }).finally(() => {
    if (pendingCreates.get(key) === pending) pendingCreates.delete(key);
  });
  pendingCreates.set(key, pending);
  return pending;
}

export const transactionsApi = {
  transaction: async (id: number, signal?: AbortSignal) => {
    const result = await req<TransactionDetail>(`/transactions/${id}`, { signal });
    if (!isTransactionDetail(result, id)) throw new Error("거래 응답 형식을 확인할 수 없습니다");
    return result;
  },
  // A timeout is an unknown outcome, never permission to resend the write.
  editTransaction: (id: number, body: TransactionEditBody) => req<TransactionEditResult>(`/transactions/${id}`, { method: "PUT", body: JSON.stringify(body), signal: AbortSignal.timeout(15_000) }),
  resolveTransactionEdit: (id: number, body: TransactionEditBody) => req<TransactionEditResult>(`/transactions/${id}/edit-result`, { method: "POST", body: JSON.stringify(body), signal: AbortSignal.timeout(15_000) }),
  lastPair: (item: string, signal?: AbortSignal, day?: string) => req<LastPair>(`/transaction-input/last-pair?item=${encodeURIComponent(item)}${day ? `&on=${encodeURIComponent(day)}` : ""}`, { signal }),
  recentInputs: (signal?: AbortSignal, beforeId?: number, limit = 5) => req<RecentInput[]>(`/transaction-input/recent?limit=${limit}${beforeId === undefined ? "" : `&before_id=${beforeId}`}`, { signal }),
  transactions: (scenarioId = 1, signal?: AbortSignal, exactMinor = false, month?: string) =>
    req<Txn[]>(`/transactions?scenario_id=${scenarioId}${exactMinor ? "&exact_minor=true" : ""}${month ? "&month=" + encodeURIComponent(month) : ""}`, { signal }),
  transactionHistory: (search: string, signal?: AbortSignal) => req<HistoryPage>(`/transaction-history${search}`, { signal }),
  tags: (signal?: AbortSignal) => req<string[]>("/tags", { signal }),
  openingBalances: (signal?: AbortSignal) => req<OpeningBalanceRecord[]>("/opening-balances", { signal }),
  createOpeningBalance: (
    id: number,
    b: { date: string; amount: number; state: "positive" | "negative" },
  ) => req<Txn>(`/accounts/${id}/opening-balance`, {
    method: "POST",
    body: JSON.stringify(b),
  }),
  createTransaction,
  deleteTransaction: (id: number, signal?: AbortSignal) => req<{ deleted: number }>(`/transactions/${id}`, { method: "DELETE", signal }),

};
