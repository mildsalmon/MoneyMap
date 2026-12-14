import { withLedger } from "./withLedger";
import { rankExpenses } from "../src/views/expenseRanks";
import { expect, test, type Page, type Route } from "./test";

const expenses = Array.from({ length: 12 }, (_, i) => ({
  id: 100 + i, name: i === 0 ? "아주 긴 이름의 생활용품과 가전제품 구매 비용 분류" : `비용 ${i + 1}`,
  type: "expense", archived: i === 8,
}));
const accounts = [
  { id: 1, name: "통장", type: "asset", archived: false },
  { id: 2, name: "수입", type: "income", archived: false },
  { id: 3, name: "카드", type: "liability", archived: false },
  ...expenses,
  { id: 999, name: "거래 없는 비용", type: "expense", archived: false },
].map(a => ({ ...a, currency: "KRW" }));
let nextId = 1;
const txn = (date: string, entries: [number, number][]) => ({
  id: nextId++, date, description: "합성 거래", scenario_id: 1,
  postings: entries.map(([account_id, amount]) => ({ account_id, amount: { amount, currency: "KRW" } })),
});
const transactions = [
  // Deliberately unsorted; preserve insertion order 101 → 102 for equal totals.
  ...[4, 5, 6, 7, 8, 9, 10, 11, 0, 1, 2, 3].map(i =>
    txn("2026-09-05", [[expenses[i].id, (12 - i) * 1000], [1, -(12 - i) * 1000]])),
  txn("2026-09-06", [[100, 500], [101, 500], [1, -1000]]), // split expense
  txn("2026-09-07", [[100, -500], [1, 500]]),
  txn("2026-09-08", [[101, -1500], [1, 1500]]), // same total as 102
  txn("2026-09-09", [[110, -2000], [1, 2000]]), // zero
  txn("2026-09-10", [[111, -3000], [1, 3000]]), // negative
  txn("2026-08-31", [[999, 900000], [1, -900000]]),
  txn("2026-10-01", [[999, 900000], [1, -900000]]),
  txn("2026-09-15", [[1, 50000], [2, -50000]]),
  txn("2026-09-15", [[3, 7000], [1, -7000]]),
];
const expectedAmounts = [12000, 10000, 10000, 9000, 8000, 7000, 6000, 5000, 4000, 3000, 0, -2000];
// Match the table, not the identically named summary metric. Also works before the title change.
const ledger = (page: Page) => page.getByRole("table").filter({ hasText: "이번 달 지출" });

async function setup(page: Page, txns = transactions) {
  await page.clock.setFixedTime(new Date("2026-09-15T12:00:00+09:00"));
  await page.addInitScript(() => localStorage.setItem("moneymap.opening_skipped", "1"));
  await page.route("**/api/materialize", r => r.fulfill({ json: { created: 0, transactions: [] } }));
  await page.route("**/api/accounts", r => r.fulfill({ json: accounts }));
  await page.route("**/api/transactions?*", r => r.fulfill({ json: txns }));
  await page.route("**/api/rules?*", r => r.fulfill({ json: [] }));
  await page.route("**/api/balances?*", r => r.fulfill({ json: {
    net_worth: 1500, accounts: [{ account_id: 1, name: "통장", type: "asset", reporting_type: "asset", balance: 1500 }],
  } }));
  await page.route("**/api/dashboard-projection?*", r => r.fulfill({ json: { series: [] } }));
}

test("all monthly expense accounts retain exact totals, ties, refunds and archived rows", async ({ page }) => {
  await setup(page);
  await page.goto("/");
  const rows = ledger(page).locator("tbody tr");
  await expect(rows).toHaveCount(12);
  await expect(ledger(page).getByRole("columnheader", { name: "이번 달 지출", exact: true })).toBeVisible();
  for (let i = 0; i < expenses.length; i++) {
    await expect(rows.nth(i).locator("td")).toHaveText([expenses[i].name, expectedAmounts[i].toLocaleString("ko-KR")]);
  }
  await expect(ledger(page)).not.toContainText("거래 없는 비용");
  await expect(page.locator(".strip .cell").filter({ hasText: "이번 달 지출" })).toContainText("₩72,000");
  await expect(page.locator(".strip .cell").filter({ hasText: "이번 달 수입" })).toContainText("₩50,000");
  await expect(page.getByRole("heading", { name: "대시보드, 오늘 순자산 ₩1,500" })).toBeVisible();
  await expect(page.getByRole("button", { name: /더보기|전체 보기|접기/ })).toHaveCount(0);
});

test("a month without expenses shows the empty state and reload replaces it with current data", async ({ page }) => {
  await setup(page, transactions.filter(t => !t.date.startsWith("2026-09")));
  await page.goto("/");
  await expect(ledger(page)).toContainText("이번 달 지출 기록이 없습니다");
  await page.route("**/api/transactions?*", r => r.fulfill({ json: transactions }));
  await page.reload();
  await expect(ledger(page).locator("tbody tr")).toHaveCount(12);
  await expect(ledger(page)).not.toContainText("이번 달 지출 기록이 없습니다");
});

test("pending and failed transaction loads are not empty months and retry restores every row", async ({ page }) => {
  await setup(page);
  const held: Route[] = [];
  await page.route("**/api/transactions?*", r => { held.push(r); });
  await page.goto("/");
  await expect(page.getByText("장부 정보 확인 중…", { exact: true })).toBeVisible();
  await expect(ledger(page).locator("tbody tr")).toHaveCount(0);
  await expect.poll(() => held.length).toBeGreaterThan(0);
  await page.route("**/api/transactions?*", r => r.fulfill({ status: 503, json: { detail: "거래 조회 실패" } }));
  for (const route of held) await route.fulfill({ status: 503, json: { detail: "거래 조회 실패" } }).catch(() => {});
  const alert = page.getByRole("alert").filter({ hasText: "장부 정보를 불러오지 못했습니다." });
  await expect(alert).toBeVisible();
  await expect(ledger(page)).not.toContainText("이번 달 지출 기록이 없습니다");
  await page.route("**/api/transactions?*", r => r.fulfill({ json: transactions }));
  await alert.getByRole("button", { name: "다시 불러오기" }).click();
  await expect(ledger(page).locator("tbody tr")).toHaveCount(12);
  await expect(alert).toBeHidden();
});

for (const width of [1440, 390]) {
  test(`all expense rows and long names remain readable at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 800 });
    await setup(page, transactions.map(t => ({ ...t, postings: t.postings.map(p => ({
      ...p, amount: { ...p.amount, amount: p.amount.amount * 100000 },
    })) })));
    await page.goto("/");
    const rows = ledger(page).locator("tbody tr");
    await expect(rows).toHaveCount(12);
    await expect(rows.first().locator("td").last()).toHaveText("1,200,000,000");
    await rows.last().scrollIntoViewIfNeeded();
    await expect(rows.last()).toBeInViewport();
    const boxes = await rows.first().locator("td").evaluateAll(cells => cells.map(c => {
      const r = c.getBoundingClientRect();
      return { left: r.left, right: r.right, scrollWidth: c.scrollWidth, clientWidth: c.clientWidth };
    }));
    expect(boxes[0].right).toBeLessThanOrEqual(boxes[1].left + 1);
    expect(boxes[1].right).toBeLessThanOrEqual(width);
    expect(boxes[0].scrollWidth).toBeLessThanOrEqual(boxes[0].clientWidth + 1);
    const tables = await page.locator(".two > *").evaluateAll(tables => tables.map(t => {
      const r = t.getBoundingClientRect(); return { top: r.top, bottom: r.bottom };
    }));
    if (width > 720) expect(Math.abs(tables[0].top - tables[1].top)).toBeLessThan(1);
    else expect(tables[1].top).toBeGreaterThan(tables[0].bottom);
  });
}

const tree = [
  { id: 10, name: "생활", parent_id: null },
  { id: 11, name: "식비", parent_id: 10 },
  { id: 12, name: "외식", parent_id: 11 },
  { id: 13, name: "주말", parent_id: 12 },
  { id: 14, name: "아주 긴 이름의 가족 모임 저녁 식사", parent_id: 13 },
  { id: 15, name: "장보기", parent_id: 11 },
  { id: 16, name: "교통", parent_id: null },
  { id: 17, name: "여행", parent_id: null },
  { id: 18, name: "숙박", parent_id: 17 },
  { id: 19, name: "기록 없음", parent_id: 10 },
].map(a => ({ ...a, type: "expense" as const, archived: a.id !== 16, currency: "KRW", is_placeholder: false }));

test("rank expenses: direct and subtree totals reconcile across archived groups, zero and refunds", () => {
  const { roots, details } = rankExpenses(new Map(tree.map(a => [a.id, a])), new Map([
    [10, 300n], [14, 800n], [15, 0n], [16, 900n], [18, -200n],
  ]));
  expect(roots.map(r => r.amount)).toEqual([1100n, 900n, -200n]);
  expect(roots[0].children.map(r => r.amount)).toEqual([800n, 300n]);
  expect(roots[0].children[0].children.map(r => r.amount)).toEqual([800n, 0n]);
  expect(details.map(r => r.amount)).toEqual([900n, 800n, 300n, 0n, -200n]);
  for (const rows of [roots, details]) expect(rows.reduce((sum, r) => sum + r.amount, 0n)).toBe(1800n);
});

test("rank expenses: a group with only its own fully refunded posting still expands", () => {
  const group = { ...tree[0], is_placeholder: true };
  const { roots, details } = rankExpenses(new Map([[group.id, group]]), new Map([[group.id, 0n]]));
  expect(roots).toMatchObject([{ amount: 0n, children: [{ label: "생활 직접 기록", amount: 0n }] }]);
  expect(details).toMatchObject([{ label: "생활", amount: 0n }]);
});

for (const width of [375, 390]) {
  test(`rank expenses: keyboard, paths and history at ${width}px`, async ({ page }) => {
    await page.setViewportSize({ width, height: 812 });
    await setup(page, [
      txn("2026-09-01", [[10, 300], [1, -300]]),
      txn("2026-09-10", [[14, 1234567890], [15, 400], [1, -1234568290]]),
      txn("2026-09-11", [[15, -400], [1, 400]]),
      txn("2026-09-12", [[16, 900], [1, -900]]),
      txn("2026-09-30", [[18, -200], [1, 200]]),
    ]);
    await page.route("**/api/accounts", r => r.fulfill({ json: [accounts[0], ...tree] }));
    await page.goto("/");
    const section = page.locator(".dashboard-expenses");
    const top = section.getByRole("tab", { name: "최상위 분류별" });
    const detail = section.getByRole("tab", { name: "세부 계정별" });
    await expect(top).toHaveAttribute("aria-selected", "true");
    await expect(page.locator(".strip .cell").filter({ hasText: "이번 달 지출" })).toContainText("₩1,234,568,890");
    const amounts = section.locator("tbody td.num");
    await expect(amounts).toHaveText(["1,234,568,190", "900", "-200"]);
    const link = (name: string) => section.getByRole("link", { name, exact: true });
    await expect(link("생활")).toHaveAttribute("href", /start=2026-09-01&end=2026-09-30&account_id=10&include_descendants=true/);
    const root = section.getByRole("button", { name: /생활/ });
    await root.press("Space");
    await expect(root).toHaveAttribute("aria-expanded", "true");
    await root.press("Enter");
    await expect(root).toHaveAttribute("aria-expanded", "false");
    for (const name of ["생활", "식비", "외식", "주말"]) {
      await section.getByRole("button", { name: name + " 펼치기" }).press("Enter");
    }
    await expect(amounts).toHaveText(["1,234,568,190", "1,234,567,890", "1,234,567,890", "1,234,567,890", "1,234,567,890", "0", "300", "900", "-200"]);
    await expect(link("생활 직접 기록")).toHaveAttribute("href", /account_id=10&include_descendants=false/);
    await expect(link(tree[4].name)).toHaveAttribute("href", /account_id=14&include_descendants=false/);
    async function checkLayout() {
      expect(await section.evaluate(el => document.documentElement.scrollWidth <= innerWidth
        && el.scrollWidth <= el.clientWidth && [...el.querySelectorAll("tbody tr")].every(row => {
        const a = row.querySelector("a")!.getBoundingClientRect();
        const button = row.querySelector("button")?.getBoundingClientRect();
        const amount = document.createRange();
        amount.selectNodeContents(row.lastElementChild!);
        return (!button || button.right <= a.left) && a.right <= row.lastElementChild!.getBoundingClientRect().left
          && amount.getClientRects().length === 1;
      }))).toBe(true);
    }
    await checkLayout();
    await top.press("ArrowRight");
    await expect(detail).toBeFocused();
    await expect(section.getByRole("tabpanel", { name: "세부 계정별" })).toBeVisible();
    await expect(amounts).toHaveText(["1,234,567,890", "900", "300", "0", "-200"]);
    await expect(link("생활 > 식비 > 외식 > 주말 > " + tree[4].name)).toBeVisible();
    await expect(link("생활")).toHaveAttribute("href", /account_id=10&include_descendants=false/);
    await checkLayout();
    await detail.press("ArrowLeft");
    await expect(top).toBeFocused();
    await top.press("End");
    await expect(detail).toBeFocused();
    await detail.press("Home");
    await expect(top).toBeFocused();
    await top.press("Tab");
    await expect(root).toBeFocused();
    await root.press("Tab");
    await expect(link("생활")).toBeFocused();
    const history = page.waitForRequest(/\/api\/transaction-history\?/);
    await page.keyboard.press("Enter");
    expect((await history).url()).toContain("start=2026-09-01&end=2026-09-30&account_id=10&include_descendants=true");
  });
}

test("rank expenses: real history separates former leaf postings from its children", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("expenses.db"), "empty", async api => {
    const date = new Intl.DateTimeFormat("sv-SE", { timeZone: "Asia/Seoul" }).format(new Date());
    await page.clock.setFixedTime(new Date(date + "T12:00:00Z"));
    const create = async (name: string, type: string, parent_id?: number) => {
      const response = await request.post(api + "/accounts", { data: { name, type, parent_id } });
      expect(response.status()).toBe(201);
      return (await response.json()).id;
    };
    const bank = await create("통장", "asset");
    const record = async (account_id: number, description: string) => {
      const response = await request.post(api + "/transactions", { data: {
        date, description, postings: [{ account_id, amount: 100 }, { account_id: bank, amount: -100 }],
      } });
      expect(response.status()).toBe(201);
    };
    const parent = await create("생활", "expense");
    await record(parent, "그룹 전환 전");
    await record(await create("식비", "expense", parent), "그룹 전환 후");

    const section = page.locator(".dashboard-expenses");
    for (const [label, count] of [["생활", 2], ["생활 직접 기록", 1], ["식비", 1]] as const) {
      await page.goto("/");
      if (count === 1) await section.getByRole("button", { name: "생활 펼치기" }).click();
      await section.getByRole("link", { name: label, exact: true }).click();
      await expect(page.locator("#history-result-title")).toContainText(count + "건");
      await expect(page.locator(".history-scroll")).toContainText(label === "식비" ? "그룹 전환 후" : "그룹 전환 전");
    }
  });
});
