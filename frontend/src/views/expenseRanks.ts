import type { Account } from "../api";

type ExpenseAccount = Pick<Account, "id" | "name" | "parent_id" | "is_placeholder">;

export interface ExpenseRow {
  id: number;
  label: string;
  amount: bigint;
  children: ExpenseRow[];
}

function descending(a: ExpenseRow, b: ExpenseRow) {
  return a.amount > b.amount ? -1 : a.amount < b.amount ? 1 : 0;
}

/** Start from recorded accounts so a zero net amount is distinct from no activity. */
export function rankExpenses(byId: ReadonlyMap<number, ExpenseAccount>, direct: ReadonlyMap<number, bigint>) {
  const parents = new Set(Array.from(byId.values(), a => a.parent_id));
  const groups = new Map<number, ExpenseRow>();
  const roots: ExpenseRow[] = [];
  const details: ExpenseRow[] = [];

  for (const [id, amount] of direct) {
    const account = byId.get(id)!;
    const path = [account];
    const seen = new Set([id]);
    let parentId = account.parent_id;
    while (parentId != null && !seen.has(parentId)) {
      const parent = byId.get(parentId);
      if (!parent) break;
      seen.add(parentId);
      path.push(parent);
      parentId = parent.parent_id;
    }
    path.reverse();
    details.push({ id, label: path.map(a => a.name).join(" > "), amount, children: [] });

    // A former leaf can have both direct postings and descendants today.
    const isGroup = parents.has(id) || account.is_placeholder;
    if (!isGroup) path.pop();
    let siblings = roots;
    for (const ancestor of path) {
      let group = groups.get(ancestor.id);
      if (!group) {
        group = { id: ancestor.id, label: ancestor.name, amount: 0n, children: [] };
        groups.set(ancestor.id, group);
        siblings.push(group);
      }
      group.amount += amount;
      siblings = group.children;
    }
    siblings.push({ id, label: isGroup ? account.name + " 직접 기록" : account.name, amount, children: [] });
  }
  for (const group of groups.values()) group.children.sort(descending);
  return { roots: roots.sort(descending), details: details.sort(descending) };
}
