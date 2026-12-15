import { req } from './core';

export const kinds = { drawdown: '인출', regular_principal: '정기 원금', extra_principal: '추가 원금', interest: '이자' };
export type Account = { id: number; name: string; archived: boolean; grouped: boolean; ledger_balance: string; contract_total: string; unallocated: string };
type Source = { transaction_id: number; transaction_version: string };
export type Posting = Source & { posting_id: number; date: string; account_id: number; account: string; description: string; amount: string; type: string };
export type Entry = Source & {
  id: number; original_posting_id: number; live_posting_id: number | null; description: string | null;
  posting_date: string; allocated_amount: string; statement_date: string | null; kind: keyof typeof kinds; needs_relink: boolean;
};
type Statement = { statement_date: string; statement_balance: string; principal: string | null; interest: string | null;
  memo: string; difference: string; closing_principal: string };
export type Loan = Record<keyof typeof kinds, string> & {
  id: number; name: string; account_id: number; account_grouped: boolean; version: number; opening_principal: string; credit_limit: string | null;
  annual_rate: string | null; closing_principal: string; remaining_limit: string | null;
  rates: { effective_date: string; annual_rate: string }[]; statements: Statement[]; allocations: Entry[];
};
export type Report = { as_of_date: string; accounts: Account[]; loans: Loan[]; postings: Posting[] };

const id = (value: number) => Number.isSafeInteger(value) && value > 0;
const text = (value: unknown) => typeof value === 'string';
const integer = (value: string) => text(value) && /^-?\d+$/.test(value);
const optional = (value: string | null) => value === null || integer(value);
const day = (value: string) => text(value) && /^\d{4}-\d{2}-\d{2}$/.test(value);
const rate = (value: string) => text(value) && /^\d+(\.\d+)?$/.test(value);
const source = (row: Source) => id(row?.transaction_id) && text(row.transaction_version);

function validLoan(loan: Loan) {
  return id(loan?.id) && id(loan.account_id) && typeof loan.account_grouped === 'boolean' && id(loan.version) && text(loan.name) &&
    [loan.opening_principal, loan.closing_principal, loan.drawdown, loan.regular_principal, loan.extra_principal, loan.interest].every(integer) &&
    optional(loan.credit_limit) && optional(loan.remaining_limit) && (loan.annual_rate === null || rate(loan.annual_rate)) &&
    Array.isArray(loan.rates) && loan.rates.every(row => day(row?.effective_date) && rate(row.annual_rate)) &&
    Array.isArray(loan.statements) && loan.statements.every(row => day(row?.statement_date) && text(row.memo) &&
      [row.difference, row.statement_balance, row.closing_principal].every(integer) && optional(row.interest) && optional(row.principal)) &&
    Array.isArray(loan.allocations) && loan.allocations.every(row => source(row) && id(row.id) && id(row.original_posting_id) &&
      (row.live_posting_id === null || id(row.live_posting_id)) && (row.description === null || text(row.description)) &&
      day(row.posting_date) && (row.statement_date === null || day(row.statement_date)) && typeof row.needs_relink === 'boolean' &&
      text(row.kind) && Object.hasOwn(kinds, row.kind) && integer(row.allocated_amount));
}

export async function loadLoans(date: string, postings: boolean, signal: AbortSignal) {
  const data = await req<Report>(`/loans?as_of_date=${encodeURIComponent(date)}&include_postings=${postings}`, { signal });
  if (data?.as_of_date !== date || !Array.isArray(data.loans) || !data.loans.every(validLoan) ||
    !Array.isArray(data.accounts) || !data.accounts.every(row => id(row?.id) && text(row.name) && typeof row.archived === 'boolean' && typeof row.grouped === 'boolean' &&
      [row.ledger_balance, row.contract_total, row.unallocated].every(integer)) ||
    !Array.isArray(data.postings) || !data.postings.every(row => source(row) && id(row.posting_id) && id(row.account_id) &&
      day(row.date) && text(row.description) && text(row.account) && ['expense', 'liability'].includes(row.type) && integer(row.amount))) {
    throw new Error('대출 계약 응답을 확인할 수 없습니다.');
  }
  return data;
}
