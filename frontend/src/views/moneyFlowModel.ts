import { accountTree } from "../api/accountTree";
import type { Account, Txn } from "../api/types";

type Amount = { name: string; value: bigint };
type Category = Amount & { id: number; children: (Amount & { id: number })[] };
export type Filters = { salaryOnly: boolean; excludeTax: boolean };

const descending = (a: Amount, b: Amount) => a.value === b.value ? 0 : a.value > b.value ? -1 : 1;
const sum = (items: Amount[]) => items.reduce((total, item) => total + item.value, 0n);

type Totals = { amount: bigint; count: bigint };
type Bucket = { excluded: number; direct: Map<number, Totals>; roots: Map<number, Totals> };

function record(index: Map<number, Totals>, id: number, amount: bigint, seen: Set<number>) {
  const totals = index.get(id) ?? { amount: 0n, count: 0n };
  totals.amount += amount;
  if (!seen.has(id)) totals.count++;
  seen.add(id);
  index.set(id, totals);
}

export function ledger(accounts: Account[], transactions: Txn[], today: string) {
  const byId = new Map(accounts.map(a => [a.id, a]));
  const paths = new Map<number, { root: Account; label: string }>();
  const ancestors: Account[] = [];
  for (const { account, depth } of accountTree(accounts)) {
    ancestors.length = depth;
    ancestors.push(account);
    paths.set(account.id, {
      root: ancestors[0],
      label: ancestors.slice(1).map(a => a.name).join(" / ") || "직접 기록",
    });
  }

  // Keep a bucket even when only transfers were posted or all transactions were excluded.
  const months = new Map<string, Bucket>();
  for (const t of transactions) {
    if (t.scenario_id !== 1 || t.date > today) continue;
    const month = t.date.slice(0, 7);
    const bucket: Bucket = months.get(month) ?? { excluded: 0, direct: new Map(), roots: new Map() };
    months.set(month, bucket);
    if (t.fx_id || t.postings.some(posting => byId.get(posting.account_id)?.is_system)) continue;
    if (!t.postings.every(p => p.amount.currency === "KRW" && byId.get(p.account_id)?.currency === "KRW")) {
      bucket.excluded++;
      continue;
    }
    // A split can touch several children of one root, or the same child twice.
    const seenDirect = new Set<number>(), seenRoots = new Set<number>();
    for (const p of t.postings) {
      const type = byId.get(p.account_id)?.type;
      if (type !== "income" && type !== "expense") continue;
      const value = BigInt(p.exact_minor ?? p.amount.amount);
      const signed = type === "income" ? -value : value;
      record(bucket.direct, p.account_id, signed, seenDirect);
      record(bucket.roots, paths.get(p.account_id)!.root.id, signed, seenRoots);
    }
  }

  function statistics(month: string, id: number, subtree: boolean) {
    const bucket = months.get(month);
    if (!bucket) return null;
    return (subtree ? bucket.roots : bucket.direct).get(id) ?? { amount: 0n, count: 0n };
  }

  function report(period: string, filters: Filters, retained?: { ids: number[]; subtree: boolean }) {
    const selected = [...months].filter(([month]) => month.startsWith(period));
    const direct = new Map<number, bigint>();
    let excluded = 0;
    for (const [, bucket] of selected) {
      excluded += bucket.excluded;
      for (const [id, totals] of bucket.direct) direct.set(id, (direct.get(id) ?? 0n) + totals.amount);
    }
    const groups = new Map<number, Category>();
    for (const id of retained?.ids ?? []) {
      const root = paths.get(id)?.root;
      if (!root || root.type !== "expense" || (filters.excludeTax && root.name === "세금")) continue;
      if (retained?.subtree) groups.set(root.id, { id: root.id, name: root.name, value: 0n, children: [] });
      else if (!direct.has(id)) direct.set(id, 0n);
    }
    for (const [id, value] of direct) {
      const { root, label } = paths.get(id)!;
      if (root.type === "income" && filters.salaryOnly && root.name !== "급여") continue;
      if (root.type === "expense" && filters.excludeTax && root.name === "세금") continue;
      const group: Category = groups.get(root.id) ?? { id: root.id, name: root.name, value: 0n, children: [] };
      group.value += value;
      group.children.push({ id, name: label, value });
      groups.set(root.id, group);
    }
    const categories = [...groups.values()].sort(descending);
    const income = categories.filter(c => byId.get(c.id)?.type === "income");
    const expense = categories.filter(c => byId.get(c.id)?.type === "expense");
    const earned = sum(income), spent = sum(expense);
    return { income, expense, earned, spent, balance: earned - spent, excluded, recorded: selected.length > 0 };
  }

  const years = new Set([today.slice(0, 4), ...[...months.keys()].map(m => m.slice(0, 4))]);
  return { years: [...years].sort().reverse(), report, statistics, firstMonth: [...months.keys()].sort()[0] ?? today.slice(0, 7) };
}

export type Report = ReturnType<ReturnType<typeof ledger>["report"]>;
export type Stream = Amount & { kind: "income" | "expense" | "adjustment" | "surplus" | "deficit" };

function streams(items: Amount[], opposite: Amount[], kind: "income" | "expense", gap: bigint): Stream[] {
  // Negative categories reverse direction. Never draw a negative ribbon.
  const entries: Stream[] = [
    ...items.filter(a => a.value > 0n).map(a => ({ name: a.name, value: a.value, kind })),
    ...opposite.filter(a => a.value < 0n).map(a => ({
      name: a.name + " 차감", value: -a.value, kind: "adjustment" as const,
    })),
  ].sort(descending);
  const limit = gap > 0n ? 6 : 7;
  if (entries.length > limit) {
    const rest = entries.splice(limit - 1);
    const adjusted = rest.some(a => a.kind === "adjustment");
    entries.push({
      name: adjusted ? "기타(차감 포함)" : `그 외 ${rest.length}개`,
      value: sum(rest), kind: adjusted ? "adjustment" : kind,
    });
  }
  if (gap > 0n) entries.push(kind === "income"
    ? { name: "부족액", value: gap, kind: "deficit" }
    : { name: "남은 금액", value: gap, kind: "surplus" });
  return entries;
}

export function sankey(report: Report) {
  const left = streams(report.income, report.expense, "income", -report.balance);
  const right = streams(report.expense, report.income, "expense", report.balance);
  return { left, right, total: sum(left) };
}
