export type Stage = "payment" | "settlement";
export type Allocation = {
  id: number; stage: Stage; transaction_id: number; allocated_date: string;
  allocated_amount: string; needs_relink: boolean;
};
export type Details = {
  title: string; amount: string; due_date: string; settlement_date: string | null;
  account_id?: number | null; category_id?: number | null; version: number;
};
export type Commitment = Details & {
  id: number; source_kind: "manual" | Source["kind"]; display_due: string; display_settlement: string | null; overdue: boolean;
  unpaid_remaining: string; unsettled_remaining: string; allocations: Allocation[];
};
type Source = {
  kind: "recurring_rule" | "installment" | "planned"; key: string; title: string;
  amount: string; due_date: string; source_id: string;
};
export type Report = {
  unpaid_total: string; overdue_total: string; unscheduled_settlement_total: string;
  rows: Commitment[]; cash: Record<string, string>;
  candidates: { status: string; needs_projection_decision: boolean; token: string; options: Source[] }[];
};
export type Outflow = {
  transaction_id: number; transaction_version: string; posting_id: number;
  amount: string; account: string; description: string; type: string; source_rule_id: number | null;
};
