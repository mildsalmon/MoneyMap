import { randomUUID } from "node:crypto";
import { execFileSync } from "node:child_process";
import { expect, test as baseTest, type APIRequestContext, type Page } from "./test";
import { withLedger } from "./withLedger";
import { ledger } from "../src/views/moneyFlowModel";
import { historyKey, historySearch, readHistoryQuery } from "../src/views/historyQueryState";
import { historyReturn } from "../src/views/transactionEditState";
import type { Account, Txn } from "../src/api/types";

const month = "2024-02";
const test = baseTest.extend<{ book: Awaited<ReturnType<typeof seed>> }>({
  book: async ({ page, request }, use, info) => {
    await withLedger(page, info.outputPath("calendar.db"), "empty", async base => use(await seed(request, base)));
  },
});

test("월간 표에서도 환전과 시스템 계정 거래를 제외한다", () => {
  const accounts = ["asset", "expense", "expense"].map((type, index) => ({
    id: index + 1, name: type, currency: "KRW", type, is_system: index === 2,
  })) as Account[];
  const entries = [2, 2, 3].map((id, index) => ({
    date: "2024-02-01", scenario_id: 1, fx_id: index === 1 ? 3 : undefined,
    postings: [id, 1].map(account_id => ({ account_id, amount: { currency: "KRW", amount: account_id === 1 ? -6 : 6 } })),
  })) as Txn[];
  const data = ledger(accounts, entries, "2024-02-29");
  expect(data.statistics(month, 2, true)).toEqual({ amount: 6n, count: 1n });
  expect(data.report(month, { excludeTax: false, salaryOnly: false }).spent).toBe(6n);
});

async function seed(request: APIRequestContext, base: string) {
  const key = randomUUID().slice(0, 8);
  async function create(route: string, data: object): Promise<number> {
    const response = await request.post(`${base}/${route}`, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return (await response.json()).id;
  }
  const root = await create("accounts", { name: `생활${key}`, type: "expense", is_placeholder: true });
  const food = await create("accounts", { name: `식비${key}`, type: "expense", parent_id: root });
  const books = await create("accounts", { name: `책${key}`, type: "expense", parent_id: root });
  const other = await create("accounts", { name: `기타${key}`, type: "expense" });
  const cash = await create("accounts", { name: `현금${key}`, type: "asset" });
  const bank = await create("accounts", { name: `은행${key}`, type: "asset" });
  const post = (date: string, description: string, ...legs: [number, number][]) => create("transactions", {
    date, description: description + key, postings: legs.map(([account_id, amount]) => ({ account_id, amount })),
  });
  await post("2024-02-01", "분할", [food, 6], [books, 4], [bank, -10]);
  await post("2024-02-01", "다른 분류", [other, 20], [cash, -20]);
  const refund = await post("2024-02-02", "환불", [books, -3], [bank, 3]);
  await post("2024-02-02", "이체", [bank, -8], [cash, 8]);
  await post("2024-02-29", "지출", [food, 5], [cash, -5]);
  await post("2024-02-29", "전액 환불", [food, -5], [cash, 5]);
  await post("2024-03-01", "다음 달", [food, -6], [cash, 6]);
  return { key, root, food, books, refund, create, post, bank, cash, base };
}

async function openCalendar(page: Page, root: number) {
  await page.getByLabel("조회 연도").selectOption("2024");
  await page.getByLabel("조회 월").selectOption("02");
  await page.getByRole("button", { name: "분류별 추이" }).click();
  await page.getByLabel("세부 분류").selectOption(String(root));
  await page.getByRole("button", { name: "2024-02 지출 달력" }).click();
  return page.getByRole("region", { name: "2024-02 지출 달력" });
}

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

test("분할과 환불을 검산하고 선택한 날짜와 분류로 원거래를 연다", async ({ page, book }) => {
  const { root, key, food, books } = book;
  const writes: string[] = [];
  page.on("request", req => { if (["POST", "PUT", "PATCH", "DELETE"].includes(req.method())) writes.push(req.url()); });
  await page.goto("/money-flow");
  await page.reload();
  const calendar = await openCalendar(page, root);
  await expect(calendar).toContainText("일별 합계 ₩7 · 월간 표 ₩7 · 일치");
  const split = calendar.getByRole("link", { name: /2024-02-01/ });
  await expect(split).toHaveAccessibleName(/₩10 · 1건/);
  await expect(calendar.getByRole("link", { name: /2024-02-02/ })).toHaveAccessibleName(/−₩3 · 1건/);
  await expect(calendar.getByRole("link", { name: /2024-02-29/ })).toHaveAccessibleName(/₩0 · 2건/);
  await expect(calendar.getByText("2024-02-03 기록 없음")).toBeAttached();
  const all = new URL(await split.getAttribute("href") ?? "", page.url());
  expect(all.searchParams.get("account_ids")).toBe(`${food},${books}`);
  await page.getByRole("checkbox", { name: `책${key}` }).uncheck();
  await expect(calendar).toContainText("일별 합계 ₩6 · 월간 표 ₩6 · 일치");
  await expect(split).toHaveAccessibleName(/₩6 · 1건.*분할 거래/);
  await expect(calendar).toContainText("분할 거래(일부 분류만 합산)");
  await split.tap();
  await expect(page).toHaveURL(new RegExp(`/money-flow/history\\?start=2024-02-01&end=2024-02-01&account_ids=${food}&include_descendants=false`));
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await expect(page.locator("tbody")).toContainText(`분할${key}`);
  await expect(page.locator("tbody")).toContainText(`책${key}`);
  await expect(page.locator(".history-amount")).toContainText("₩6");
  await page.goto(all.href);
  await expect(page.locator(".history-amount")).toHaveText(/₩10/);
  await expect(page.locator("tbody tr")).toHaveCount(1);
  expect(writes).toEqual([]);
});

test("주 시작을 바꾸고 390px에서 터치 영역과 가로 넘침을 확인한다", async ({ page, book }) => {
  const { root } = book;
  await page.goto("/money-flow");
  const calendar = await openCalendar(page, root);
  const first = calendar.getByRole("link", { name: /2024-02-01/ });
  await expect(first).toHaveCSS("grid-column-start", "5");
  const week = calendar.getByLabel("주 시작 요일");
  await expect(week).toHaveValue("sun");
  await week.selectOption("mon");
  await expect(first).toHaveCSS("grid-column-start", "4");
  await expect(calendar.locator(".expense-grid > b").first()).toHaveText("월");
  await week.selectOption("sun");
  await expect(first).toHaveCSS("grid-column-start", "5");
  const controls = page.locator(":is(.side, .money-flow) :is(button,select,summary,input,label,a):visible");
  const small = await controls.evaluateAll(elements => elements.flatMap(element => {
    const { width, height } = element.getBoundingClientRect();
    return width < 44 || height < 44 ? [{ name: element.getAttribute("aria-label") ?? element.textContent, width, height }] : [];
  }));
  expect(small).toEqual([]);
  for (const selector of ["html", ".main", ".expense-grid"]) {
    expect(await page.locator(selector).evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0);
  }
  await page.getByRole("button", { name: "2024-02 지출 달력" }).tap();
  await expect(calendar).toHaveCount(0);
});

test("잘못된 200 응답은 다시 시도하고 월간 표 불일치를 알린다", async ({ page, book }) => {
  const { root, base } = book;
  let invalid = true;
  await page.route("**/api/expense-days?*", async route => {
    const data = await (await route.fetch({ url: `${base}/expense-days${new URL(route.request().url()).search}` })).json();
    data.days[0].net_amount = invalid ? "broken" : "11";
    data.net_amount = invalid ? "7" : "8";
    await route.fulfill({ json: data });
  });
  await page.goto("/money-flow");
  const calendar = await openCalendar(page, root);
  await expect(calendar.getByRole("alert")).toBeVisible();
  await expect(page.getByRole("button", { name: "기간별 수지" })).toBeVisible();
  invalid = false;
  await calendar.getByRole("button", { name: "다시 시도" }).click();
  await expect(calendar).toContainText("일별 합계 ₩8 · 월간 표 ₩7 · 불일치");
});

test("배너 삭제와 새로고침은 달력의 월·분류·주 시작을 유지하고 재조회한다", async ({ page, book }) => {
  const { root, refund, key } = book;
  await page.route("**/api/materialize", route => route.fulfill({ json: {
    created: 1, transactions: [{ id: refund, date: "2024-02-02", description: `환불${key}` }],
  } }));
  await page.goto("/accounts");
  const banner = page.locator(".banner.info").filter({ hasText: `환불${key}` });
  await expect(banner).toBeVisible();
  await page.getByRole("button", { name: "자금 흐름" }).click();
  const calendar = await openCalendar(page, root);
  await page.getByRole("checkbox", { name: `식비${key}` }).uncheck();
  await expect(calendar).toContainText("일별 합계 ₩1 · 월간 표 ₩1 · 일치");
  expect(await banner.getByRole("button").evaluateAll(buttons => buttons.every(button => {
    const { width, height } = button.getBoundingClientRect();
    return width >= 44 && height >= 44;
  }))).toBeTruthy();
  await calendar.getByLabel("주 시작 요일").selectOption("mon");
  for (const button of [banner.getByRole("button", { name: "삭제" }), page.getByRole("button", { name: "새로고침" })]) {
    const response = page.waitForResponse(/\/api\/expense-days\?/);
    await button.click();
    expect((await response).ok()).toBeTruthy();
    await expect(calendar).toContainText("일별 합계 ₩4 · 월간 표 ₩4 · 일치");
    await expect(calendar.getByLabel("주 시작 요일")).toHaveValue("mon");
    await expect(page.getByRole("checkbox", { name: `식비${key}` })).not.toBeChecked();
  }
});

test("대분류의 하위 계정 범위를 환불일 원거래에 유지한다", async ({ page, book }) => {
  const { root, key } = book;
  await page.goto("/money-flow");
  const calendar = await openCalendar(page, root);
  await page.getByLabel("세부 분류").selectOption("");
  await page.getByRole("checkbox", { name: `기타${key}` }).uncheck();
  await expect(calendar).toContainText("일별 합계 ₩7 · 월간 표 ₩7 · 일치");
  await calendar.getByRole("link", { name: /2024-02-02/ }).tap();
  await expect(page).toHaveURL(new RegExp(`start=2024-02-02&end=2024-02-02&account_ids=${root}&include_descendants=true`));
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await expect(page.locator(".history-amount")).toContainText("−₩3");
  await expect(page.locator("tbody")).toContainText(`환불${key}`);
});

test("마지막 기록을 지워도 다른 분류로 바꾸지 않는다", async ({ page, request, book }) => {
  const { root, key, bank, create, post, base } = book;
  const travel = await create("accounts", { type: "expense", name: `여행${key}`, parent_id: root });
  const id = await post("2024-02-05", "마지막 기록", [travel, 25], [bank, -25]);
  await page.goto("/money-flow");
  const calendar = await openCalendar(page, root);
  await page.getByRole("button", { name: "모두 해제" }).click();
  await page.getByRole("checkbox", { name: `여행${key}` }).check();
  await expect(calendar).toContainText("일별 합계 ₩25 · 월간 표 ₩25 · 일치");
  expect((await request.delete(`${base}/transactions/${id}`)).ok()).toBeTruthy();
  await page.getByRole("button", { name: "새로고침" }).click();
  await expect(calendar).toContainText("일별 합계 ₩0 · 월간 표 ₩0 · 일치");
  await expect(page.getByRole("checkbox", { name: `여행${key}` })).toBeChecked();
  await expect(calendar.getByRole("link")).toHaveCount(0);
});

test("int64를 넘는 합계도 월간 표와 일별 원 단위가 일치한다", async ({ page, book }, info) => {
  const { root, food, books, bank, cash } = book;
  execFileSync("uv", ["run", "python", "-c", `
import sys
from moneymap.adapters.sqlite import connect
from test_balance_history import insert
food, books, bank, cash = map(int, sys.argv[2:])
with connect(sys.argv[1]) as conn:
    insert(conn, (food, bank), 2**62, "2024-02-03")
    insert(conn, (books, cash), 2**62, "2024-02-03")
`, info.outputPath("calendar.db"), ...[food, books, bank, cash].map(String)], {
    cwd: "../backend", env: { ...process.env, PYTHONPATH: "tests", MONEYMAP_DB: info.outputPath("calendar.db") },
  });
  await page.goto("/money-flow");
  const calendar = await openCalendar(page, root);
  await expect(calendar).toContainText("일별 합계 ₩9,223,372,036,854,775,815 · 월간 표 ₩9,223,372,036,854,775,815 · 일치");
  const day = calendar.getByRole("link", { name: /2024-02-03/ });
  await expect(day).toHaveAccessibleName(/₩9,223,372,036,854,775,808 · 2건/);
  expect(await page.locator(".main").evaluate(element => element.scrollWidth - element.clientWidth)).toBe(0);
});

test("분류 집합은 조회·수정 복귀 시 보존하고 잘못된 URL은 거부한다", () => {
  const query = { start: "2024-02-02", end: "2024-02-02", expenseIds: "18,19", accountScope: "direct" as const, tag: "", page: 2 };
  expect(readHistoryQuery(new URLSearchParams(historySearch(query))).query).toEqual(query);
  expect(historyReturn({ query }).query).toEqual(query);
  expect(historyKey(query)).not.toBe(historyKey({ ...query, expenseIds: "18" }));
  for (const invalid of ["", "2,2", "1,0", "-3", "1&account_id=5", "2&account_ids=3"]) {
    expect(readHistoryQuery(new URLSearchParams(`account_ids=${invalid}`)).query).toBeUndefined();
  }
});

test("달력을 연 뒤 세부 분류와 상위 3개를 선택해도 삭제 후 다른 계정으로 바뀌지 않는다", async ({ page, book }) => {
  const { root, key, bank, create, post } = book;
  const travel = await create("accounts", { type: "expense", name: "여행" + key, is_placeholder: true });
  const room = await create("accounts", { type: "expense", name: "숙박" + key, parent_id: travel });
  const id = await post("2024-02-05", "숙박", [room, 33], [bank, -33]);
  await page.route("**/api/materialize", route => route.fulfill({ json: {
    created: 1, transactions: [{ id, date: "2024-02-05", description: "숙박" + key }],
  } }));
  await page.goto("/accounts");
  const banner = page.locator(".banner.info").filter({ hasText: "숙박" + key });
  await expect(banner).toBeVisible();
  await page.getByRole("button", { name: "자금 흐름" }).click();
  const calendar = await openCalendar(page, root);
  await page.getByLabel("세부 분류").selectOption(String(travel));
  await page.getByRole("button", { name: "상위 3개" }).click();
  await expect(calendar).toContainText("일별 합계 ₩33");
  const refresh = page.waitForResponse(/\/api\/expense-days\?/);
  await banner.getByRole("button", { name: "삭제" }).click();
  const params = new URL((await refresh).url()).searchParams;
  expect(params.get("account_ids")).toBe(String(room));
  expect(params.get("include_descendants")).toBe("false");
  await expect(calendar).toContainText("일별 합계 ₩0 · 월간 표 ₩0 · 일치");
  await expect(page.getByLabel("세부 분류")).toHaveValue(String(travel));
});

test("복수 분류를 벗어나는 수정 후 조회 조건 이탈을 알린다", async ({ page, book }) => {
  const { food, books, bank, post, key } = book;
  await post("2024-02-06", "수정할 거래", [food, 33], [bank, -33]);
  await page.goto(`/transactions?start=2024-02-06&end=2024-02-06&account_ids=${food},${books}&include_descendants=false`);
  await page.getByRole("button", { name: "수정", exact: true }).click();
  await page.getByRole("group", { name: "차변 계정", exact: true })
    .getByRole("radio", { name: new RegExp("기타" + key) }).check();
  await page.getByRole("button", { name: "변경사항 저장", exact: true }).click();
  await expect(page.getByText("수정한 거래가 현재 조회 조건에 해당하지 않아 목록에 표시되지 않습니다.", { exact: true })).toBeVisible();
});
