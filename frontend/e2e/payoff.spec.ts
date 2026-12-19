import { execFileSync } from "node:child_process";
import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page } from "./test";
import { withLedger } from "./withLedger";

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

async function seed(request: APIRequestContext, api: string, cash: number) {
  async function post(path: string, data: object) {
    const response = await request.post(api + path, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  }
  const account = async (type: string) => (await post("/accounts", { name: type, type })).id;
  const debt = await account("liability"), bank = await account("asset"), income = await account("income");
  const sid = (await post("/scenarios", { name: "비교", fork_date: "2026-01-31" })).scenario.id;
  const path = `/scenarios/${sid}`;
  const loan = await post("/loans", { request_id: randomUUID(), version: 0, change: {
    action: "contract", account_id: debt, name: "검산", opening_principal: "100",
  } });
  await post("/loans", { ...loan, request_id: randomUUID(), change: {
    action: "rate", effective_date: "2026-02-01", annual_rate: "120",
  } });
  await post("/transactions", { date: "2026-02-01", description: "입금",
    postings: [{ account_id: income, amount: -cash }, { account_id: bank, amount: cash }] });
  return { post, path, loan, debt, bank, income };
}

function observeReads(page: Page, db: string) {
  const dump = () => execFileSync("uv", ["run", "--project", "../backend", "python", "-c",
    "import pathlib,sqlite3,sys;print(list(sqlite3.connect(pathlib.Path(sys.argv[1]).as_uri()+'?mode=ro',uri=True).iterdump()))", db], { encoding: "utf8" });
  const before = dump();
  const writes: string[] = [];
  page.on("request", r => {
    if (r.url().includes("/api/") && !["GET", "OPTIONS"].includes(r.method())) writes.push(r.url());
  });
  return { dump, before, writes };
}

test("추가 상환 비교 · 회차 선택과 오류 복구, 재진입에도 자동 기장 없음", async ({ page, request }, info) => {
  const db = info.outputPath("payoff.db");
  await withLedger(page, db, "empty", async api => {
    const { post, path, loan, debt, bank, income } = await seed(request, api, 49);
    await post(path + "/planned-transactions", { date: "2026-02-28", description: "기존 회차", scenario_version: 1,
      postings: [{ account_id: bank, amount: -10 }, { account_id: debt, amount: 10 }] });
    await post("/rules", { description: "자동 기장 감시", amount: 5, schedule: "monthly:1",
      start_date: "2025-12-01", end_date: "2025-12-01", from_account_id: income, to_account_id: bank });
    const { dump, before, writes } = observeReads(page, db);
    await page.goto(path);
    await page.getByRole("link", { name: "추가 상환 비교" }).click({ timeout: 5000 });
    await page.getByLabel("조회 월").fill("2026-02");
    await page.getByLabel("마감 기준일").fill("2026-02-01");
    await page.getByRole("button", { name: "asset", exact: true }).click();
    const area = page.getByRole("region", { name: "추가 상환 비교" });
    await area.getByLabel("대출 계약").selectOption(String(loan.id));
    await area.getByLabel("계산 방식").selectOption("monthly");
    await area.getByLabel("정기 원금").fill("0");
    await area.getByLabel("첫 납부일").fill("2026-02-28");
    await area.getByLabel("추가 상환일").fill("2026-02-01");
    await area.getByLabel("비교 종료일").fill("2026-02-28");
    const extra = area.getByLabel("추가 원금");
    const submit = area.getByRole("button", { name: "비교하기", exact: true });
    await extra.fill("50");
    await submit.click();
    const replace = async () => {
      await area.getByRole("button", { name: /기존 회차/ }).click();
      await area.getByRole("button", { name: "선택 반영" }).click();
    };
    await replace();
    const saved = area.getByText("절약 이자 ₩5", { exact: true });
    await expect(saved).toBeVisible();
    await expect(area).toContainText("연 120%");
    await expect(area).toContainText("−₩1");
    await expect(area).toContainText("첫 부족일 없음");
    await expect(area).toContainText("첫 부족일 2026-02-01");
    const url = page.url();
    await extra.fill("101");
    await expect(saved).toHaveCount(0);
    await submit.click();
    await expect(area.getByRole("alert")).toContainText("잔여 원금");
    await extra.fill("0");
    await submit.click();
    await replace();
    await expect(area).toContainText("절약 이자 ₩0");
    const old = new URL(page.url());
    old.searchParams.delete("payoff");
    old.searchParams.delete("month");
    const stale = await (await request.get(api + path + "/payoff-preview" + old.search)).json();
    // StrictMode can cancel a first read before the visible request completes.
    const preview = "**/api/scenarios/*/payoff-preview?*";
    await page.route(preview, route => route.fulfill({ json: stale }));
    await page.goto(url);
    await expect(area.getByRole("alert")).toContainText("응답");
    await expect(area.getByRole("table")).toHaveCount(0);
    await page.unroute(preview);
    await area.getByRole("button", { name: "다시 조회" }).click();
    await expect(saved).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    expect(await area.locator("button,input,select,summary").evaluateAll(nodes => nodes.filter(node => {
      const { width, height } = node.getBoundingClientRect();
      return width < 44 || height < 44;
    }).length)).toBe(0);
    expect(writes).toEqual([]);
    expect(dump()).toBe(before);
  });
});

test("선택한 실제 규칙을 같은 번호의 시나리오 규칙으로 교체하면 재확인한다", async ({ page, request }, info) => {
  const db = info.outputPath("origin.db");
  await withLedger(page, db, "empty", async api => {
    const { post, path, loan, debt, bank } = await seed(request, api, 35);
    const rule = { description: "납부", amount: 30, schedule: "monthly:10", start_date: "2026-02-10",
      end_date: "2026-02-10", from_account_id: bank, to_account_id: debt };
    const original = await post("/rules", rule);
    const { dump, before, writes } = observeReads(page, db);
    await page.goto(path + `/cash-month?month=2026-02&payoff=1&account_ids=${bank}&loan_id=${loan.id}` +
      "&as_of_date=2026-02-01&first_due=2026-02-10&through=2026-02-28&extra_date=2026-02-01&extra=50&regular=0&basis=monthly&strategy=shorten");
    const area = page.getByRole("region", { name: "추가 상환 비교" });
    const choice = area.getByRole("button", { name: /recurring_rule/ });
    await choice.click();
    expect(dump()).toBe(before);
    expect((await request.delete(api + "/rules/" + original.id)).ok()).toBeTruthy();
    const replacement = await post(path + "/rules", { ...rule, scenario_version: 1 });
    expect(replacement.rule.id).toBe(original.id);
    const after = dump();
    const apply = area.getByRole("button", { name: "선택 반영" });
    await apply.click();
    await expect(area.getByRole("alert")).toContainText("출처");
    await expect(area.getByRole("table")).toHaveCount(0);
    await area.getByRole("button", { name: "비교하기" }).click();
    await expect(choice).toHaveAttribute("aria-pressed", "false");
    await apply.click();
    const baseline = area.locator("article").first();
    await expect(baseline).toContainText("−₩5");
    await expect(baseline).toContainText("첫 부족일 2026-02-10");
    expect(writes).toEqual([]);
    expect(dump()).toBe(after);
  });
});
