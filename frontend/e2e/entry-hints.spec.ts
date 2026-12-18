import { randomUUID } from "node:crypto";
import { expect, test as baseTest, type APIRequestContext, type Page, type Route } from "./test";
import { withLedger } from "./withLedger";

const test = baseTest.extend<{ data: Awaited<ReturnType<typeof seed>> }>({
  data: async ({ page, request }, use, info) => {
    await withLedger(page, info.outputPath("entry-hints.db"), "empty", async api => {
      await use(await seed(request, api));
    });
  },
});
const endpoint = "**/api/transaction-input/entry-hints?*";
const item = (page: Page) => page.getByLabel("아이템 (선택)", { exact: true });
const panel = (page: Page) => page.getByRole("region", { name: "최근 거래 추천" });
const save = (page: Page) => page.getByRole("button", { name: "저장 (Enter)", exact: true });

async function seed(request: APIRequestContext, api: string) {
  const suffix = randomUUID().slice(0, 8);
  async function create(path: string, data: object): Promise<number> {
    const result = await request.post(`${api}/${path}`, { data });
    expect(result.status()).toBe(201);
    return (await result.json()).id;
  }
  const account = (name: string, type: string) => create("accounts", { name: name + suffix, type });
  const food = await account("식비", "expense"), travel = await account("교통", "expense");
  const bank = await account("통장", "asset"), card = await account("카드", "liability");
  const dining = await create("living-categories", { name: "외식" + suffix });
  const taxi = await create("living-categories", { name: "택시" + suffix });
  const description = "출장" + suffix;
  await create("transactions", { date: "2020-03-01", description, postings: [
    { account_id: food, amount: 300, category_id: dining },
    { account_id: travel, amount: 200, category_id: taxi },
    { account_id: bank, amount: -500 },
  ] });
  await create("transactions", { date: "2020-03-02", description, postings: [
    { account_id: travel, amount: 400, category_id: taxi }, { account_id: card, amount: -400 },
  ] });
  return { api, suffix, description, food, travel, bank, card, dining, taxi };
}

const savedTransaction = (page: Page) => page.waitForResponse(response =>
  response.url().endsWith("/api/transactions") && response.status() === 201);

function accountRadio(page: Page, side: string, account: number) {
  return page.getByRole("group", { name: `${side} 계정`, exact: true })
    .locator(`[data-account="${account}"]`);
}

test("direct entry, reload and repeated suggestions leave the ledger unchanged", async ({ page, request, data }) => {
  const ledger = async () => (await request.get(`${data.api}/transactions`)).json();
  const before = await ledger();
  const writes: string[] = [];
  page.on("request", req => { if (req.method() === "POST") writes.push(req.url()); });
  await page.goto("/transactions/new");
  for (let attempt = 0; attempt < 2; attempt++) {
    if (attempt) await page.reload();
    await item(page).fill(data.description);
    await expect(panel(page).getByRole("button", { name: /택시/ })).toBeVisible();
    await item(page).clear();
    await expect(panel(page)).toBeHidden();
    await item(page).fill(data.description);
    await expect(panel(page).getByRole("button", { name: /택시/ })).toBeVisible();
  }
  expect(writes).toEqual([]);
  expect(await ledger()).toEqual(before);
  const materialized = page.waitForRequest("**/api/materialize");
  await page.getByRole("button", { name: "계정·개시잔액", exact: true }).click();
  await materialized;
});

test("latest expense changes one posting without changing a manual payment or amount", async ({ page, data }) => {
  await page.goto("/transactions/new");
  await accountRadio(page, "대변", data.bank).check();
  await accountRadio(page, "차변", data.food).check();
  await page.getByLabel("금액", { exact: true }).fill("1234");
  await item(page).fill(data.description);
  const expenses = panel(page).getByRole("group", { name: "비용 분류" }).getByRole("button");
  await expect(expenses).toHaveText([/택시/, /외식/]);
  await expect(page.getByLabel("차변 생활 분류")).toHaveValue("");
  await expenses.first().click();
  await expect(page.getByLabel("차변 생활 분류")).toHaveValue(String(data.taxi));
  await expect(page.getByLabel("금액", { exact: true })).toHaveValue("1,234");
  await page.getByLabel("메모 (선택)").press("Tab");
  await expect(page.getByLabel("금액", { exact: true })).toBeFocused();
  const saved = savedTransaction(page);
  await save(page).click();
  expect((await saved).request().postDataJSON().postings).toEqual([
    { account_id: data.travel, category_id: data.taxi, amount: 1234 },
    { account_id: data.bank, amount: -1234 },
  ]);
});

test("a late last-pair cannot overwrite individually accepted suggestions", async ({ page, data }) => {
  let pair: Route | undefined;
  await page.route("**/api/transaction-input/last-pair?*", route => { pair = route; });
  await page.goto("/transactions/new");
  await item(page).fill(data.description);
  await expect.poll(() => !!pair).toBe(true);
  await panel(page).getByRole("button", { name: /외식/ }).click();
  await panel(page).getByRole("button", { name: /통장/ }).click();
  await pair!.fallback();
  await expect(page.locator(".txn-recall")).toContainText("선택한 계정을 유지합니다");
  await expect(page.getByLabel("차변 생활 분류")).toHaveValue(String(data.dining));
  await expect(accountRadio(page, "차변", data.food)).toBeChecked();
  await expect(accountRadio(page, "대변", data.bank)).toBeChecked();
});

test("IME defers lookup and late item and date responses never replace current hints", async ({ page, data }) => {
  await page.addInitScript(() => {
    const original = window.fetch;
    window.fetch = (input, init) => {
      if (!String(input).includes("/transaction-input/entry-hints?")) return original(input, init);
      init?.signal?.addEventListener("abort", () => document.body.dataset.aborts = (document.body.dataset.aborts ?? "") + "!");
      return original(input, { ...init, signal: undefined });
    };
  });
  const held: Route[] = [];
  await page.route(endpoint, route => {
    if (held.length < 2) held.push(route);
    else return route.fallback();
  });
  await page.goto("/transactions/new");
  await page.getByLabel("금액", { exact: true }).fill("6500");
  await item(page).dispatchEvent("compositionstart");
  await item(page).fill("이전" + data.suffix);
  await page.waitForTimeout(350);
  expect(held).toHaveLength(0);
  await item(page).dispatchEvent("compositionend");
  await expect.poll(() => held.length).toBe(1);
  await item(page).fill(data.description);
  await expect.poll(() => held.length).toBe(2);
  await page.getByLabel("날짜", { exact: true }).fill("2020-03-01");
  await expect(panel(page).getByRole("button", { name: /통장/ })).toBeVisible();
  await expect(page.locator("body")).toHaveAttribute("data-aborts", "!!");
  for (const route of held.reverse()) {
    const received = page.waitForResponse(route.request().url());
    await route.fulfill({ json: { payments: [data.card], expenses: [] } });
    await (await received).finished();
  }
  await expect(panel(page).getByRole("button", { name: /카드/ })).toHaveCount(0);
  await expect(panel(page).getByRole("button", { name: /통장/ })).toBeVisible();
  await expect(item(page)).toHaveValue(data.description);
  await expect(page.getByLabel("금액", { exact: true })).toHaveValue("6,500");
});

for (const mode of ["empty", "error", "malformed"]) {
  test(`${mode} suggestions never block manual saving`, async ({ page, data }) => {
    if (mode !== "empty") await page.route(endpoint, route => route.fulfill(mode === "error"
      ? { status: 503, json: {} }
      : { json: { payments: [data.card], expenses: [null] } }));
    await page.goto("/transactions/new");
    const response = page.waitForResponse(endpoint);
    await item(page).fill("새 아이템" + data.suffix);
    await response;
    if (mode !== "empty") await expect(page.getByText("최근 거래 추천을 불러오지 못했습니다.", { exact: false })).toBeVisible();
    await expect(panel(page)).toBeHidden();
    await accountRadio(page, "차변", data.food).check();
    await accountRadio(page, "대변", data.bank).check();
    await page.getByLabel("금액", { exact: true }).fill("730");
    await save(page).click();
    await expect(page.getByText(new RegExp(`${data.suffix} .*730 저장됨`))).toBeVisible();
  });
}

test.describe("touch", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });

  test("split payments and expenses require an explicit row and keep other postings intact", async ({ page, data }) => {
    await page.goto("/transactions/new");
    await item(page).fill(data.description);
    await expect(page.locator(".txn-recall")).toContainText("마지막으로 저장한 계정을 선택했습니다");
    await page.getByLabel("금액", { exact: true }).fill("2200");
    await page.getByRole("button", { name: "분할 입력", exact: true }).tap();
    for (const row of [3, 4]) {
      await page.getByRole("button", { name: "+ 행 추가" }).tap();
      await page.getByLabel(`${row}행 금액`).fill("100");
    }
    await page.getByLabel("4행 차변 또는 대변").selectOption("c");
    const expense = panel(page).getByRole("button", { name: /외식/ });
    const payment = panel(page).getByRole("button", { name: /통장/ });
    await expect(expense).toBeDisabled();
    await expect(payment).toBeDisabled();
    await panel(page).getByLabel("비용 분류 적용 행").selectOption("3");
    await expense.tap();
    await expect(page.getByLabel("3행 생활 분류")).toHaveValue(String(data.dining));
    await expect(page.getByLabel("1행 생활 분류")).toHaveValue("");
    await panel(page).getByLabel("결제수단 적용 행").selectOption("4");
    await payment.tap();
    await expect(page.locator("#split-account-4")).toContainText("통장" + data.suffix);
    await expect(page.locator("#split-account-2")).toContainText("카드" + data.suffix);
    await expect(panel(page).locator("button, select")).toHaveCount(6);
    const sizes = await panel(page).locator("button, select").evaluateAll(elements => elements.map(element => {
      const { width, height } = element.getBoundingClientRect();
      return { width, height };
    }));
    console.log("390×844 hint controls", sizes);
    for (const size of sizes) {
      expect(size.width).toBeGreaterThanOrEqual(44);
      expect(size.height).toBeGreaterThanOrEqual(44);
    }
    expect(await page.evaluate(() => Math.max(...[document.documentElement, document.querySelector(".main")!]
      .map(element => element.scrollWidth - element.clientWidth)))).toBe(0);
    await page.getByLabel("메모 (선택)").press("Tab");
    await expect(page.getByLabel("1행 금액")).toBeFocused();
    const saved = savedTransaction(page);
    await save(page).tap();
    expect((await saved).request().postDataJSON().postings).toEqual([
      { account_id: data.travel, amount: 2200 }, { account_id: data.card, amount: -2200 },
      { account_id: data.food, category_id: data.dining, amount: 100 }, { account_id: data.bank, amount: -100 },
    ]);
  });
});

test("최근 환불의 역방향 분개에 지출 추천을 적용하지 않는다", async ({ page, request, data }) => {
  const refund = await request.post(data.api + "/transactions", { data: {
    date: "2020-03-03", description: data.description, postings: [
      { account_id: data.bank, amount: 100 }, { account_id: data.food, amount: -100 },
    ],
  } });
  expect(refund.ok()).toBeTruthy();
  await page.goto("/transactions/new");
  const response = page.waitForResponse(endpoint);
  await item(page).fill(data.description);
  await response;
  await expect(accountRadio(page, "차변", data.bank)).toBeChecked();
  await expect(accountRadio(page, "대변", data.food)).toBeChecked();
  await expect(panel(page)).toBeHidden();
  await page.getByLabel("금액", { exact: true }).fill("1234");
  await page.getByRole("button", { name: "분할 입력", exact: true }).click();
  await expect(panel(page)).toBeHidden();
  await page.getByLabel("2행 차변 또는 대변").selectOption("d");
  await expect(panel(page).getByRole("group", { name: "비용 분류" })).toBeVisible();
  await expect(panel(page).getByRole("group", { name: "결제수단" })).toBeHidden();
});
