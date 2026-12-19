import { useState } from "react";
import { Link } from "react-router-dom";
import { ApiError, req } from "../api/core";
import { scales } from "../api/fx";
import { fmtMoney } from "../format";
import { useQuery } from "./scenarios/useQuery";

type LinkKey = { posting_id: number; transaction_id: number; transaction_version: string };
type Cash = LinkKey & { description: string; amount: string; currency: string };
export type Asset = { id: number; name: string; currency: string };
export type Entry = {
  id?: number;
  version: number;
  account_id: number;
  symbol: string;
  currency: string;
  fee: string;
  link: LinkKey | null;
};
export type RecordFields = LinkKey & {
  id: number;
  actual: string | null;
  actual_currency: string | null;
  needs_relink: boolean;
  name: string;
  description: string | null;
  linked_day: string | null;
};

export function linked(row: RecordFields) {
  if (row.actual === null) return null;
  const { posting_id, transaction_id, transaction_version } = row;
  return { posting_id, transaction_id, transaction_version };
}

export function Evidence({ row }: { row: RecordFields & { currency: string; account_id: number } }) {
  if (row.actual === null || !row.actual_currency)
    return <span>{row.needs_relink ? "원거래 변경 · 재연결 필요" : "미연결"}</span>;
  return (
    <Link
      to={"/transactions?start=" + row.linked_day + "&end=" + row.linked_day + "&account_id=" + row.account_id}
    >
      #{row.transaction_id} · {row.linked_day} {row.description}{" "}
      {fmtMoney(BigInt(row.actual), row.actual_currency)}
    </Link>
  );
}

export function AssetPicker({
  assets,
  value,
  onSelect,
}: {
  assets: Asset[];
  value: number;
  onSelect: (id: number) => void;
}) {
  return (
    <label>
      투자 계정
      <select required value={value || ""} onChange={(e) => onSelect(Number(e.target.value))}>
        <option value="">계정 선택</option>
        {assets.map((a) => (
          <option key={a.id} value={a.id}>
            {a.name} · #{a.id}
          </option>
        ))}
      </select>
    </label>
  );
}

export function Instrument({
  assets,
  entry,
  update,
}: {
  assets: Asset[];
  entry: Entry;
  update: (patch: Partial<Entry>) => void;
}) {
  return (
    <>
      <AssetPicker
        assets={assets}
        value={entry.account_id}
        onSelect={(account_id) => update({ account_id, link: null })}
      />
      <label>
        종목 코드
        <input placeholder="예: 005930" required maxLength={60} value={entry.symbol} onChange={(e) => update({ symbol: e.target.value })} />
      </label>
      <label>
        명세 통화
        <select value={entry.currency} onChange={(e) => update({ currency: e.target.value, link: null })}>
          {["KRW", ...Object.keys(scales)].map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
      </label>
    </>
  );
}

export function CashPicker({
  entry,
  day,
  inflow,
  hadLink,
  select,
  reportKey,
}: {
  entry: Entry;
  day: string;
  inflow: boolean;
  hadLink: boolean;
  select: (v: LinkKey | null) => void;
  reportKey: string;
}) {
  const options = useQuery([entry.account_id, day, reportKey].join("/"), (signal) =>
    entry.account_id && day
      ? req<Cash[]>("/fx/cash-postings?account_id=" + entry.account_id + "&day=" + day, { signal })
      : Promise.resolve([]),
  );
  const rows = (options.data ?? []).filter(
    (p) => (p.currency === entry.currency || p.currency === "KRW") && BigInt(p.amount) > 0n === inflow,
  );
  const outdated = !!options.data && !!entry.link && !rows.some(
    p => p.posting_id === entry.link?.posting_id && p.transaction_version === entry.link.transaction_version,
  );
  return (
    <>
      <label>
        {inflow ? "입금" : "출금"} 분개
        <select
          value={outdated ? "" : entry.link?.posting_id ?? ""}
          required={outdated}
          onChange={(e) => {
            const p = rows.find((x) => x.posting_id === Number(e.target.value));
            select(
              p
                ? {
                    posting_id: p.posting_id,
                    transaction_id: p.transaction_id,
                    transaction_version: p.transaction_version,
                  }
                : null,
            );
          }}
        >
          <option value="">{outdated ? "분개 다시 선택" : "연결 안 함"}</option>
          {rows.map((p) => (
            <option key={p.posting_id} value={p.posting_id}>
              #{p.transaction_id} {p.description} · {fmtMoney(BigInt(p.amount), p.currency)} (분개 {p.posting_id})
            </option>
          ))}
        </select>
      </label>
      {hadLink && !entry.link && (
        <label className="unlink" key={entry.id}>
          <input type="checkbox" required />
          기존 분개 연결 해제 (유지하려면 분개를 다시 선택하세요)
        </label>
      )}
      {options.error && (
        <p role="alert">
          {options.error}{" "}
          <button type="button" onClick={options.reload}>
            다시 조회
          </button>
        </p>
      )}
      {outdated && (
        <p role="alert">
          분개를 다시 확인하세요.{" "}
          <button type="button" onClick={() => select(null)}>
            연결 해제
          </button>
        </p>
      )}
    </>
  );
}

export function useStatement<T extends Entry>(path: string, blank: () => T, gen: number) {
  const [draft, setDraft] = useState(blank);
  const [request, setRequest] = useState(() => crypto.randomUUID());
  const [revision, setRevision] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [hadLink, setHadLink] = useState(false);
  function replace(next: T, original?: RecordFields) {
    // Keep the original evidence flag even when the posting is stale or the report reloads.
    setHadLink(original?.posting_id != null);
    change(next);
  }
  function change(next: T) {
    setDraft(next);
    setRequest(crypto.randomUUID());
    setError("");
  }
  async function submit() {
    if (busy) return;
    setBusy(true);
    setError("");
    try {
      const receipt = await req<{ id: number; version: number }>(path, {
        method: "POST",
        signal: AbortSignal.timeout(15000),
        body: JSON.stringify({ ...draft, request_id: request }),
      });
      if (!receipt.id || receipt.version !== draft.version + 1) throw new Error();
      replace(blank());
      setRevision((v) => v + 1);
      return true;
    } catch (e) {
      setError(
        e instanceof ApiError
          ? e.status === 422
            ? "금액과 날짜, 소수 자릿수를 확인하세요."
            : e.message
          : "저장 결과를 확인하지 못했습니다. 같은 내용으로 다시 저장하세요.",
      );
      if (e instanceof ApiError && e.status === 409) setRevision((v) => v + 1);
    } finally {
      setBusy(false);
    }
  }
  return {
    draft,
    hadLink,
    replace,
    busy,
    error,
    submit,
    key: gen + "/" + revision,
    update: (patch: Partial<T>) => change({ ...draft, ...patch }),
  };
}
