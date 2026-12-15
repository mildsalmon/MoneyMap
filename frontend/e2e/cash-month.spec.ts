import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page } from "./test";
import { withLedger } from "./withLedger";

test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

async function touch(page: Page) {
  const sizes = await page.locator("a:visible,button:visible,select:visible,input:visible,summary:visible,[role=button]:visible,[tabindex='0']:visible").evaluateAll(nodes =>
    nodes.map(node => {
      const { width, height } = node.getBoundingClientRect();
      return { width, height, element: node.outerHTML.slice(0, 96) };
    }));
  expect(sizes.filter(({ width, height }) => width < 44 || height < 44)).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
}

async function sample(request: APIRequestContext, api: string) {
  const tag = randomUUID().slice(0, 8);
  async function post(path: string, data: object) {
    const response = await request.post(api + path, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  }
  const account = async (name: string, type: string) => (await post("/accounts", { name: tag + name, type })).id;
  const bank = await account("은행", "asset"), savings = await account("저축", "asset");
  const expense = await account("비용", "expense"), income = await account("수익", "income");
  const sid = (await post("/scenarios", { name: tag, fork_date: "2026-01-31" })).scenario.id;
  const path = `/scenarios/${sid}`;
  const transaction = (date: string, from: number, to: number, amount: number, planned = false) =>
    post(planned ? path + "/planned-transactions" : "/transactions", {
      date, description: tag, ...(planned ? { scenario_version: 1 } : {}),
      postings: [{ account_id: from, amount: -amount }, { account_id: to, amount }],
    });
  const rule = (day: number, from: number, to: number, amount: number) =>
    post("/rules", { description: tag, amount, schedule: `monthly:${day}`, start_date: "2026-02-01",
      end_date: "2026-02-08", from_account_id: from, to_account_id: to });
  await transaction("2026-01-31", income, bank, 10);
  await transaction("2026-02-01", bank, savings, 7);
  await transaction("2026-02-02", bank, expense, 4);
  await rule(3, bank, expense, 8);
  await rule(4, income, bank, 5);
  await rule(5, savings, bank, 7);
  const snapshot = () => Promise.all(["/transactions", "/balances", path + "/planned-transactions"].map(async endpoint => {
    const result = await request.get(api + endpoint);
    expect(result.ok()).toBeTruthy();
    return result.json();
  }));
  return { bank, savings, income, expense, path, post, tag, snapshot, transaction };
}

test("동명 계정 경로, 정규화한 선택과 중복 응답 차단", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("paths.db"), "empty", async api => {
    const { path, tag, post, transaction } = await sample(request, api);
    const deposit = async (name: string) => {
      const parent = await post("/accounts", { name: tag + name, type: "asset", is_placeholder: true });
      return (await post("/accounts", { name: "예금", type: "asset", parent_id: parent.id })).id;
    };
    const first = await deposit("그룹A"), second = await deposit("그룹B");
    const card = (await post("/accounts", { name: tag + "카드", type: "liability" })).id;
    await post("/rules", { description: tag, amount: 30, schedule: "monthly:10", start_date: "2026-02-10",
      end_date: "2026-02-10", from_account_id: first, to_account_id: card });
    await transaction("2026-02-10", first, card, 30, true);
    await page.goto(`${path}/cash-month?month=2026-02&as_of_date=2026-02-02&account_ids=0${first}&account_ids=${first}&account_ids=${second}`);
    const button = page.getByRole("button", { name: `${tag}그룹A / 예금` });
    await expect(button).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByRole("button", { name: `${tag}그룹B / 예금` })).toHaveAttribute("aria-pressed", "true");
    await expect(page.getByText(/중복 후보/)).toBeVisible();
    await expect(page.locator("tbody tr").last().locator("td").last()).toHaveText("−₩30");
    await touch(page);
    const response = await request.get(`${api}${path}/cash-month?month=2026-02&as_of_date=2026-02-02&account_ids=${first}&account_ids=${second}`);
    expect(response.ok()).toBeTruthy();
    const json = await response.json();
    await page.route("**/api/scenarios/*/cash-month?*", route => route.fulfill({ json: { ...json, account_ids: [first, first] } }));
    await page.reload();
    await expect(page.getByRole("alert")).toContainText("응답");
    await expect(page.getByRole("table")).toHaveCount(0);
  });
});

test("배너 거래 삭제 후 선택 조건을 유지하고 마감을 다시 계산한다", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("banner.db"), "empty", async api => {
    const { tag } = await sample(request, api);
    await page.goto("/accounts");
    const badge = page.locator(".banner.info .badge").filter({ hasText: `2026-02-03 ${tag}` });
    await expect(badge).toBeVisible();
    await page.getByRole("button", { name: "시나리오", exact: true }).click();
    await page.getByRole("row").filter({ hasText: tag }).getByRole("link", { name: "열기" }).click();
    await page.getByRole("link", { name: "월간 현금표" }).click();
    await page.getByLabel("조회 월").fill("2026-02");
    await page.getByLabel("마감 기준일").fill("2026-02-03");
    await page.getByRole("button", { name: tag + "은행" }).click();
    const close = page.locator("tbody tr").nth(2).locator("td").last();
    await expect(close).toHaveText("−₩9");
    await touch(page);
    await badge.getByRole("button", { name: "삭제" }).click();
    await expect(close).toHaveText("−₩1");
    await expect(page.getByLabel("조회 월")).toHaveValue("2026-02");
    await expect(page.getByLabel("마감 기준일")).toHaveValue("2026-02-03");
    await expect(page.getByRole("button", { name: tag + "은행" })).toHaveAttribute("aria-pressed", "true");
  });
});

test("당일 미결제·경고·중복 회차·큰 금액과 응답 복구", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("schedules.db"), "empty", async api => {
    const { path, bank, savings, income, expense, tag, post, transaction } = await sample(request, api);
    await transaction("2026-02-03", income, bank, 4, true);
    const card = (await post("/accounts", { type: "liability", name: tag + "카드" })).id;
    const revision = (await (await request.get(api + "/installments")).json()).revision;
    await post("/installments", { request_id: randomUUID(), expected_revision: revision, description: tag,
      date: "2026-02-01", debit_account_id: expense, card_account_id: card, cash_account_id: bank,
      principal: 60, months: 2, first_due_date: "2026-02-08" });
    const bill = await post("/rules", { description: tag, amount: 30, schedule: "monthly:8", start_date: "2026-02-08",
      end_date: "2026-02-08", from_account_id: bank, to_account_id: card });
    const { candidates } = await (await request.get(api + "/commitments?month=2026-02")).json();
    const key = `recurring_rule/${bill.id}/2026-02-08`;
    const group = candidates.find((item: { options: { key: string }[] }) => item.options.some(option => option.key === key));
    expect(group.options).toHaveLength(2);
    const receipt = await post("/commitments", { version: 0, request_id: randomUUID(), month: "2026-02", source_key: key, token: group.token });
    const schedule = (title: string, amount: string, settlement_date: string | null, edit = {}) =>
      post("/commitments", { version: 0, request_id: randomUUID(), account_id: bank, due_date: "2026-02-08", title, amount, settlement_date, ...edit });
    await schedule("확정 청구", "30", "2026-02-09", receipt);
    await schedule("당일", "1", "2026-02-02");
    await schedule("지난 건", "4", "2026-02-01");
    await schedule("미정 건", "5", null);
    await schedule("큰 금액", "9223372036854775807", "2026-02-10");
    const url = `${path}/cash-month?month=2026-02&as_of_date=2026-02-02&account_ids=${bank}&account_ids=${savings}`;
    await page.goto(url);
    const rows = page.locator("tbody tr");
    await expect(rows.nth(1).locator("td").nth(1)).toHaveText("₩6");
    await expect(rows.nth(1).locator("td").nth(2)).toHaveText("−₩1");
    await expect(rows.nth(7).locator("td").last()).toHaveText("₩6");
    await expect(rows.nth(8).locator("td").last()).toHaveText("−₩24");
    await expect(rows.last().locator("td").last()).toHaveText("−₩9,223,372,036,854,775,831");
    await expect(page.getByRole("button", { name: "기준안 첫 부족일 2026-02-03" })).toBeVisible();
    await expect(page.getByRole("button", { name: "비교안 첫 부족일 2026-02-09" })).toBeVisible();
    await expect(page.getByText(/지난 건/)).toBeVisible();
    await expect(page.getByText(/미정 건/)).toBeVisible();
    await touch(page);
    const corrupt = "**/api/scenarios/*/cash-month?*";
    await page.route(corrupt, route => route.fulfill({ json: { accounts: [null], days: [{}] } }));
    await page.reload();
    await expect(page.getByRole("alert")).toContainText("응답");
    await expect(page.getByRole("link", { name: "시나리오 개요" })).toBeVisible();
    await touch(page);
    await page.unroute(corrupt);
    await page.getByRole("button", { name: "다시 조회" }).click();
    await expect(rows).toHaveCount(28);
  });
});

test("첫 부족일의 남은 일정에서 결제일이 같은 여러 마감월을 확인한다", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("due.db"), "empty", async api => {
    const { path, bank, savings, post, snapshot } = await sample(request, api);
    const due = async (title: string, due_date: string, amount: string) =>
      post("/commitments", { title, version: 0, request_id: randomUUID(), account_id: bank,
        due_date, amount, settlement_date: "2026-02-28" });
    const january = await due("전월마감확정", "2026-01-31", "8");
    const state = () => Promise.all([snapshot(), ...["01", "02"].map(async month =>
      (await request.get(`${api}/commitments?month=2026-${month}`)).json())]);
    const writes: string[] = [];
    page.on("request", request => {
      if (["POST", "DELETE", "PUT", "PATCH"].includes(request.method())) writes.push(request.url());
    });
    for (const multiple of [false, true]) {
      const february = multiple ? await due("당월마감확정", "2026-02-21", "3") : null;
      const before = await state();
      await page.goto(`${path}/cash-month?month=2026-02&as_of_date=2026-02-28&account_ids=${bank}&account_ids=${savings}`);
      const last = page.locator("tbody tr").last();
      for (const again of [false, true]) {
        if (again) await page.reload();
        await page.getByRole("button", { name: "기준안 첫 부족일 2026-02-28" }).click();
        await expect(last.locator("td").nth(1)).toHaveText("₩6");
        await expect(last.locator("td").nth(2)).toHaveText(multiple ? "−₩11" : "−₩8");
        await expect(last.locator("td").last()).toHaveText(multiple ? "−₩5" : "−₩2");
        await last.getByLabel("2026-02-28 남은 일정").click();
        await expect(last.getByRole("link", { name: /전월마감확정.*₩8/ })).toBeVisible();
        if (multiple) await expect(last.getByRole("link", { name: /당월마감확정.*₩3/ })).toBeVisible();
        await touch(page);
      }
      await last.getByRole("link", { name: multiple ? /당월마감확정/ : /전월마감확정/ }).click();
      await expect(page.getByLabel("조회 월")).toHaveValue(multiple ? "2026-02" : "2026-01");
      await expect(page.locator(`[data-commitment="${(february ?? january).id}"]`)).toContainText(multiple ? "당월마감확정" : "전월마감확정");
      expect(writes).toEqual([]);
      expect(await state()).toEqual(before);
    }
  });
});

test("월초부터 월말까지 실제·예상 마감과 첫 부족일 이동", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("cash.db"), "empty", async api => {
    const { path, tag, snapshot } = await sample(request, api);
    const before = await snapshot();
    const writes: string[] = [];
    page.on("request", request => {
      if (["POST", "DELETE", "PUT", "PATCH"].includes(request.method())) writes.push(request.url());
    });
    await page.goto(path);
    await expect(page.getByText("월별 수입·지출")).toBeVisible();
    expect(writes).toEqual([]);
    await touch(page);
    await page.getByRole("link", { name: "월간 현금표" }).click();
    await expect(page.getByText("현금 계정을 선택하세요.")).toBeVisible();
    await expect(page.getByRole("table")).toHaveCount(0);
    await page.getByLabel("조회 월").fill("2026-02");
    await page.getByLabel("마감 기준일").fill("2026-02-02");
    await page.getByRole("button", { name: tag + "저축" }).click();
    await expect(page.getByText("첫 부족일 없음")).toHaveCount(2);
    await page.getByRole("button", { name: tag + "은행" }).click();
    const rows = page.getByRole("table").locator("tbody tr");
    await expect(rows).toHaveCount(28);
    for (const [index, amount] of [[0, "₩10"], [1, "₩6"], [2, "−₩2"], [3, "₩3"], [4, "₩3"], [27, "₩3"]] as const) {
      await expect(rows.nth(index).locator("td").last()).toHaveText(amount);
    }
    await touch(page);
    await page.reload();
    await expect(rows.nth(2).locator("td").last()).toHaveText("−₩2");
    await page.getByRole("button", { name: "비교안 첫 부족일 2026-02-03" }).click();
    const detail = page.getByRole("link", { name: "2026-02-03 실제 거래" });
    await expect(detail).toBeFocused();
    await detail.click();
    await expect(page.locator("#history-start")).toHaveValue("2026-02-03");
    await expect(page.locator("#history-end")).toHaveValue("2026-02-03");
    await page.goBack();
    await page.getByRole("link", { name: "2026-02-03 남은 일정" }).click();
    await expect(page.getByLabel("조회 월")).toHaveValue("2026-02");
    expect(writes).toEqual([]);
    expect(await snapshot()).toEqual(before);
  });
});
