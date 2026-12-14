import { test, expect } from "./test";

const base = process.env.MONEYMAP_E2E_API_BASE ?? `http://127.0.0.1:${process.env.MONEYMAP_E2E_BACKEND_PORT ?? 8765}/api`;

test("급여 입금 선택, 명세 대조, 정정과 삭제 후 재조회는 자동 기장하지 않는다", async ({ page, request }) => {
  const tag = "급여" + Date.now();
  const account = async (type: string, suffix: string) => {
    const res = await request.post(base + "/accounts", { data: { type, name: tag + suffix } });
    expect(res.status()).toBe(201);
    return (await res.json()).id;
  };
  const bank = await account("asset", "조회통장"), income = await account("income", "수입");
  const ids = new Set<number>();
  const create = async (date: string, amount: number) => {
    const res = await request.post(base + "/transactions", { data: { date, description: tag + amount + "원", tags: [tag],
      postings: [{ account_id: bank, amount }, { account_id: income, amount: -amount }] } });
    expect(res.status()).toBe(201);
    const { id } = await res.json();
    ids.add(id);
    return (await request.get(base + "/transactions/" + id)).json();
  };
  const get = async (path: string) => {
    const res = await request.get(base + path);
    expect(res.ok()).toBeTruthy();
    return res.json();
  };
  const snapshot = async () => [await get("/transactions"), await get("/balances")];
  const rule = await request.post(base + "/rules", { data: { description: tag, from_account_id: income,
    to_account_id: bank, amount: 1, schedule: "monthly:15", start_date: "2004-01-15", end_date: "2004-01-15" } });
  expect(rule.status()).toBe(201);
  const ruleId = (await rule.json()).id;
  const writes: string[] = [];
  page.on("request", r => { if (r.method() === "POST" && r.url().endsWith("/materialize")) writes.push(r.url()); });
  const history = "/transactions?start=2004-01-01&end=2004-03-31&tag=" + encodeURIComponent(tag);
  const back = page.getByRole("link", { name: "거래 내역으로" });
  const open = async (amount: number) => {
    await page.getByRole("row").filter({ hasText: tag + amount + "원" }).getByRole("link", { name: "급여 연결" }).click();
    await expect(page.getByLabel("귀속월", { exact: true })).toBeVisible();
  };
  const save = page.getByRole("button", { name: "명세 저장" });
  const month = (value: string) => page.getByRole("table", { name: "월별 입금 실적" }).getByRole("row").filter({ hasText: value });
  try {
    await create("2004-01-20", 90);
    const first = await create("2004-03-01", 100);
    await create("2004-02-20", 10);
    const before = await snapshot();
    const validate = async (changes: object, status: number) => {
      const res = await request.post(base + "/salaries", { data: {
        request_id: crypto.randomUUID(), version: 0, currency: "KRW", transaction_id: first.id,
        transaction_version: first.version, posting_id: first.postings[0].posting_id, pay_month: "2004-02",
        items: [{ kind: "earning", name: "기본급", amount: "100" }], ...changes,
      } });
      expect(res.status()).toBe(status);
    };
    await validate({ currency: "USD" }, 422);
    for (const amount of [0, -1]) await validate({ items: [{ kind: "earning", name: "기본급", amount }] }, 422);
    await validate({ posting_id: first.postings[1].posting_id }, 400);
    await page.goto(history);
    await expect(page.locator(".side .health")).toContainText("검산 정상");
    expect(writes).toEqual([]);
    for (const value of [90, 100, 10]) {
      await open(value);
      await page.getByLabel("항목명 1").fill("기본급");
      await page.getByLabel("금액 1").fill(value === 100 ? "120" : String(value));
      if (value === 100) {
        await page.getByLabel("귀속월", { exact: true }).fill("2004-02");
        await page.getByRole("button", { name: "공제 추가" }).click();
        await page.getByLabel("항목명 2").fill("세금");
        await page.getByLabel("금액 2").fill("20");
      }
      await save.click();
      await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
      if (value === 100) await expect(page.getByText("구성 순액 ₩100 · 구성 차이 ₩0")).toBeVisible();
      await back.click();
    }
    await validate({}, 409);
    await open(100);
    const attempts: string[] = [];
    await page.route("**/api/salaries", async route => {
      attempts.push(route.request().postDataJSON().request_id);
      if (attempts.length === 1) {
        expect((await route.fetch()).ok()).toBeTruthy();
        return route.abort();
      }
      return route.continue();
    }, { times: 2 });
    await save.click();
    await expect(page.getByRole("alert")).toContainText("저장 결과를 확인하지 못했습니다");
    await save.click();
    await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
    expect(attempts).toEqual([attempts[0], attempts[0]]);
    await expect(month("2004-02")).toContainText("₩110+₩20");
    await expect(page.getByText("입금월과 귀속월이 다릅니다")).toBeVisible();
    await page.getByLabel("집계 기준").selectOption("deposit_month");
    await expect(month("2004-03")).toContainText("₩100+₩90");
    await page.reload();
    await expect(month("2004-02")).toContainText("₩110+₩20");
    expect(await snapshot()).toEqual(before);
    expect(writes).toEqual([]);
    const edit = await request.put(base + "/transactions/" + first.id, { data: {
      expected_version: first.version, request_id: crypto.randomUUID(), date: first.date, description: first.description,
      tags: [tag], memo: "", postings: first.postings.map((p: {posting_id: number; account_id: number; amount: number}) =>
        ({ posting_id: p.posting_id, account_id: p.account_id, amount: p.amount > 0 ? 95 : -95 })) } });
    expect(edit.ok()).toBeTruthy();
    await page.reload();
    await expect(page.getByText("구성 순액 ₩100 · 구성 차이 ₩5 부족")).toBeVisible();
    expect((await request.delete(base + "/transactions/" + first.id)).ok()).toBeTruthy();
    ids.delete(first.id);
    await page.reload();
    await expect(page.getByText("재연결 필요", { exact: true })).toBeVisible();
    await create("2004-03-02", 101);
    await back.click();
    await open(101);
    await page.getByLabel("연결할 명세").selectOption({ index: 1 });
    await expect(page.getByLabel("금액 2")).toHaveValue("20");
    await save.click();
    await expect(month("2004-02")).toContainText("₩111+₩21");
    await expect(page.getByText("재연결 필요", { exact: true })).toHaveCount(0);
    await back.click();
    await page.route("**/api/salaries?*", route => route.fulfill({ status: 503 }));
    await page.getByRole("link", { name: "월별 급여표" }).click();
    await expect(page.getByRole("alert")).toContainText("급여표를 불러오지 못했습니다");
    await back.click();
    await expect(page.getByRole("row").filter({ hasText: tag + "90" })).toBeVisible();
    expect(writes).toEqual([]);
  } finally {
    for (const tx of await get("/transactions")) {
      if (tx.source_rule_id === ruleId) ids.add(tx.id);
    }
    expect((await request.delete(base + "/rules/" + ruleId)).ok()).toBeTruthy();
    for (const id of ids) expect((await request.delete(base + "/transactions/" + id)).ok()).toBeTruthy();
  }
});

test("다른 탭의 변경을 덮어쓰지 않고 늦게 도착한 저장 응답은 거래 내역을 가리지 않는다", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const deposit = { transaction_id: 7, posting_id: 9, transaction_version: "a".repeat(32), date: "2004-02-01",
    account: "모바일조회통장", amount: "100", description: "기본급" };
  await page.route("**/api/salaries?*", route => route.fulfill({ json: { months: [], rows: [], deposits: [deposit] } }));
  await page.goto("/transactions/salaries?transaction_id=7");
  await page.getByLabel("항목명 1").fill("기본급");
  await page.getByLabel("금액 1").fill("100");
  const save = page.getByRole("button", { name: "명세 저장" });
  await page.route("**/api/salaries", route => route.fulfill({ status: 409,
    json: { detail: { message: "거래가 변경되었습니다" } } }), { times: 1 });
  await save.click();
  await expect(page.getByRole("alert")).toContainText("거래가 변경되었습니다");
  await expect(page.getByLabel("금액 1")).toHaveValue("100");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/salaries", async route => {
    await gate;
    await route.fulfill({ json: { id: 1, version: 1 } });
  });
  await page.route("**/api/salaries", route => route.fulfill({ json: {} }), { times: 1 });
  await save.click();
  await expect(page.getByRole("alert")).toContainText("저장 결과를 확인하지 못했습니다");
  await save.click();
  await expect(save).toBeDisabled();
  await page.getByRole("link", { name: "거래 내역으로" }).click();
  await expect(page.getByRole("heading", { name: "거래 내역", exact: true })).toBeVisible();
  const response = page.waitForResponse(r => r.url().endsWith("/api/salaries"));
  release();
  await (await response).finished();
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(page).toHaveURL(url => url.pathname === "/transactions", { timeout: 1000 });
});
