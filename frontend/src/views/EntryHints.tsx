import { useEffect, useRef, useState } from "react";
import { entryHints, type EntryHints } from "../api/entryHints";
import type { LivingCategory } from "../api/livingCategories";
import type { AccountPickerModel } from "./TransactionAccountPicker";
import { chooseAccount, type Draft, type Side } from "./transactionInputState";

type Props = {
  memo: string;
  draft: Draft;
  model: AccountPickerModel;
  categories?: LivingCategory[];
  change: (update: (draft: Draft) => Draft) => void;
};

type Target = { id: Side | number; label: string };
type Choice = { account: number; categoryId?: number | null; label: string };

function applyHint(draft: Draft, target: Target["id"], choice: Choice): Draft {
  const { account, categoryId } = choice;
  if (typeof target === "number") {
    return { ...draft, revision: draft.revision + 1, rows: draft.rows.map(row =>
      row.id === target ? { ...row, account, categoryId } : row) };
  }
  const next = chooseAccount(draft, target, account);
  return { ...next, [target]: { ...next[target], categoryId } };
}

function HintGroup({ title, targets, choices, change }: {
  title: string; targets: Target[]; choices: Choice[]; change: Props["change"];
}) {
  const [selected, setSelected] = useState("");
  if (!targets.length || !choices.length) return null;
  const target = targets.length === 1 ? targets[0] : targets.find(row => String(row.id) === selected);
  return <div role="group" aria-label={title}>
    <strong>{title}</strong>
    {targets.length === 1 ? <span>{target?.label}에 적용</span> :
      <select aria-label={`${title} 적용 행`} value={selected} onChange={event => setSelected(event.target.value)}>
        <option value="">적용할 행 선택</option>
        {targets.map(row => <option key={row.id} value={row.id}>{row.label}</option>)}
      </select>}
    {choices.map(choice => <button type="button" className="btn secondary" disabled={!target}
      key={`${choice.account}:${choice.categoryId}`}
      onClick={() => target && change(current => applyHint(current, target.id, choice))}>{choice.label}</button>)}
  </div>;
}

function useEntryHints(memo: string, date: string, epoch: number) {
  const sequence = useRef(0);
  const [result, setResult] = useState<{ epoch: number; hints: EntryHints | null }>();
  useEffect(() => {
    const request = ++sequence.current;
    const controller = new AbortController();
    const complete = (hints: EntryHints | null) => {
      if (!controller.signal.aborted && request === sequence.current) setResult({ epoch, hints });
    };
    const timer = setTimeout(() => {
      entryHints(memo, date, controller.signal).then(complete, () => complete(null));
    }, 200);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [memo, date, epoch]);
  return result?.epoch === epoch ? result.hints : undefined;
}

export function EntryHintPanel({ memo, draft, model, categories, change }: Props) {
  const hints = useEntryHints(memo, draft.date, draft.epoch);
  if (hints === null) return <p role="status">최근 거래 추천을 불러오지 못했습니다. 계정과 분류는 직접 선택할 수 있습니다.</p>;
  if (!hints) return null;
  const isPayment = (id: number) => ["asset", "liability"].includes(model.byId.get(id)?.type ?? "");
  const isExpense = (id: number) => model.byId.get(id)?.type === "expense";
  const payments = hints.payments.filter(id => model.available.has(id) && isPayment(id))
    .map(account => ({ account, label: model.paths.get(account)! }));
  const expenses = hints.expenses.flatMap(({ account_id: account, category_id: categoryId }) => {
    const name = categoryId === null ? "미분류" : categories?.find(category => category.id === categoryId)?.name;
    return name && model.available.has(account) && isExpense(account)
      ? [{ account, categoryId, label: `${model.paths.get(account)} · ${name}` }] : [];
  });
  const rows = draft.mode === "basic" ? [
    { id: "debit" as const, label: "차변", account: draft.debit.account, debit: true },
    { id: "credit" as const, label: "대변", account: draft.credit.account, debit: false },
  ] : draft.rows.map((row, index) => ({ ...row, label: `${index + 1}행` }));
  const paymentRows = rows.filter(row => !row.debit && (row.account === null || isPayment(row.account)));
  const expenseRows = rows.filter(row => row.debit && (row.account === null || isExpense(row.account)));
  if ((!payments.length || !paymentRows.length) && (!expenses.length || !expenseRows.length)) return null;
  return <section className="entry-hints" aria-label="최근 거래 추천">
    <h2>최근 거래 추천</h2>
    <HintGroup title="결제수단" targets={paymentRows} choices={payments} change={change}
      key={`payment:${paymentRows.map(row => row.id)}`} />
    <HintGroup title="비용 분류" targets={expenseRows} choices={expenses} change={change}
      key={`expense:${expenseRows.map(row => row.id)}`} />
  </section>;
}
