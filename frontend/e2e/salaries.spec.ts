import { emptyLedgerTest } from "./withLedger";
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
    let firstId = 0;
    const firstRow = () => page.locator(`[data-salary-id="${firstId}"]`);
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
      const receipt = page.waitForResponse(r => r.url().endsWith("/api/salaries") && r.request().method() === "POST");
      await save.click();
      const { id } = await (await receipt).json();
      if (value === 100) firstId = id;
      await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
      if (value === 100) await expect(firstRow().getByText("구성 순액 ₩100 · 구성 차이 ₩0")).toBeVisible();
      await back.click();
    }
    await validate({}, 409);
    await open(100);
    // A second client edits the same statement after the form has opened.
    const competing = await request.post(base + "/salaries", { data: {
      id: firstId, version: 1, request_id: crypto.randomUUID(), currency: "KRW", pay_month: "2004-02",
      transaction_id: first.id, transaction_version: first.version, posting_id: first.postings[0].posting_id,
      items: [{ kind: "earning", name: "다른 탭 수당", amount: "110" }],
    } });
    expect(competing.status()).toBe(200);
    await save.click();
    await expect(page.getByRole("alert")).toContainText("다른 탭 수당 ₩110");
    await expect(page.getByLabel("금액 1")).toHaveValue("120");
    await expect(page.getByLabel("금액 2")).toHaveValue("20");
    await page.getByRole("button", { name: "최신본에 내 초안 저장" }).click();
    await expect(firstRow()).toContainText("구성 순액 ₩100 · 구성 차이 ₩0");
    await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
    await back.click();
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
    await expect(firstRow().getByText("입금월과 귀속월이 다릅니다")).toBeVisible();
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
    await expect(firstRow().getByText("구성 순액 ₩100 · 구성 차이 ₩5 부족")).toBeVisible();
    expect((await request.delete(base + "/transactions/" + first.id)).ok()).toBeTruthy();
    ids.delete(first.id);
    await page.reload();
    await expect(firstRow().getByText("재연결 필요", { exact: true })).toBeVisible();
    await create("2004-03-02", 101);
    await back.click();
    await open(101);
    await page.getByLabel("연결할 명세").selectOption(String(firstId));
    await expect(page.getByLabel("금액 2")).toHaveValue("20");
    await save.click();
    await expect(month("2004-02")).toContainText("₩111+₩21");
    await expect(firstRow().getByText("재연결 필요", { exact: true })).toHaveCount(0);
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
  const other = { ...deposit, posting_id: 10 };
  let version = 1;
  const pending = { id: 22, version: 1, pay_month: "2004-02", needs_relink: true,
    net: "10", difference: null, transaction_id: 1, posting_id: 2 };
  await page.route("**/api/salaries?*", route => route.fulfill({ json: {
    months: [], deposits: [{ ...deposit, transaction_version: (version === 1 ? "a" : "b").repeat(32) }, other],
    rows: [{ ...pending, version, items: [{ name: "최신 수당", kind: "earning", amount: version === 1 ? "10" : "15" }] }],
  } }));
  await page.goto("/transactions/salaries?transaction_id=7");
  const posting = page.getByRole("combobox", { name: "입금 분개" });
  const relink = page.getByLabel("연결할 명세");
  await relink.selectOption("22");
  const close = page.getByRole("link", { name: "편집을 닫고 집계 기준 변경" });
  const height = (await close.boundingBox())!.height;
  console.log("390px 편집 종료 링크 높이", height);
  expect(height).toBeGreaterThanOrEqual(44);
  await page.getByLabel("항목명 1").fill("기본급");
  await page.getByLabel("금액 1").fill("100");
  await relink.selectOption("");
  await page.getByLabel("항목명 1").fill("다른 초안");
  await posting.selectOption("10");
  await posting.selectOption("9");
  await expect(page.getByLabel("항목명 1")).toHaveValue("다른 초안");
  await relink.selectOption("22");
  await expect(page.getByLabel("항목명 1")).toHaveValue("기본급");
  version = 2;
  const save = page.getByRole("button", { name: "명세 저장" });
  await page.route("**/api/salaries", route => route.fulfill({ status: 409,
    json: { detail: { message: "거래가 변경되었습니다" } } }), { times: 1 });
  await save.click();
  await expect(page.getByRole("alert")).toContainText("거래가 변경되었습니다");
  await expect(page.getByRole("alert")).toContainText("최신 수당 ₩15");
  await expect(page.getByLabel("금액 1")).toHaveValue("100");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
  let release!: () => void;
  const gate = new Promise<void>(resolve => { release = resolve; });
  await page.route("**/api/salaries", async route => {
    await gate;
    await route.fulfill({ json: { id: 22, version: 3 } });
  });
  await page.route("**/api/salaries", route => route.fulfill({ json: {} }), { times: 1 });
  const retry = page.getByRole("button", { name: "최신본에 내 초안 저장" });
  const next = page.waitForRequest(r => r.url().endsWith("/api/salaries"));
  await retry.click();
  expect((await next).postDataJSON()).toMatchObject({ id: 22, version: 2, transaction_version: "b".repeat(32),
    items: [{ name: "기본급", amount: "100", kind: "earning" }] });
  await expect(page.getByRole("alert")).toContainText("저장 결과를 확인하지 못했습니다");
  await retry.click();
  await expect(retry).toBeDisabled();
  await expect(posting).toBeDisabled();
  await expect(relink).toBeDisabled();
  await page.getByRole("link", { name: "거래 내역으로" }).click();
  await expect(page.getByRole("heading", { name: "거래 내역", exact: true })).toBeVisible();
  const response = page.waitForResponse(r => r.url().endsWith("/api/salaries"));
  release();
  await (await response).finished();
  await page.evaluate(() => new Promise<void>(resolve => requestAnimationFrame(() => requestAnimationFrame(() => resolve()))));
  await expect(page).toHaveURL(url => url.pathname === "/transactions", { timeout: 1000 });
});

test("390px 급여표 진입·복귀와 집계 기준은 터치 높이가 44px 이상이다", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/transactions");
  const entry = page.getByRole("link", { name: "월별 급여표", exact: true });
  await expect(entry).toBeVisible();
  const height = (await entry.boundingBox())!.height;
  console.log("390px 월별 급여표 진입 링크 높이", height);
  expect(height).toBeGreaterThanOrEqual(44);
  await entry.click();
  for (const link of [page.getByRole("link", { name: "거래 내역으로" }), page.getByLabel("집계 기준")]) {
    await expect(link).toBeVisible();
    const height = (await link.boundingBox())!.height;
    console.log("390px 이동 링크 또는 집계 기준 높이", height);
    expect(height).toBeGreaterThanOrEqual(44);
  }
});

emptyLedgerTest("자동 기장 배너에서 연결 입금을 삭제하면 실적에서 제외하고 편집 초안을 유지한다", async ({ page, request, ledgerApi: base }) => {
  const description = "배너급여" + Date.now();
  async function account(type: string, suffix: string) {
    const response = await request.post(base + "/accounts", { data: { type, name: description + suffix } });
    expect(response.status()).toBe(201);
    return (await response.json()).id;
  }
  const date = "2005-03-15";
  const rule = await request.post(base + "/rules", { data: {
    description, from_account_id: await account("income", "수입"), to_account_id: await account("asset", "조회통장"),
    amount: 100, schedule: "monthly:15", start_date: date, end_date: date,
  } });
  expect(rule.status()).toBe(201);
  const ruleId = (await rule.json()).id;
  const generated = async () => (await (await request.get(base + "/transactions")).json() as {id:number; source_rule_id:number}[])
    .filter(t => t.source_rule_id === ruleId);
  try {
    await page.goto("/accounts");
    const banner = page.locator(".banner.info .badge").filter({ hasText: description });
    await expect(banner).toBeVisible();
    await page.getByRole("button", { name: "거래 내역", exact: true }).click();
    await page.getByLabel("시작일", { exact: true }).fill(date);
    await page.getByLabel("종료일", { exact: true }).fill(date);
    await page.getByRole("button", { name: "조회", exact: true }).click();
    const link = page.getByRole("row").filter({ hasText: description }).getByRole("link", { name: "급여 연결" });
    await link.click();
    await page.getByLabel("항목명 1").fill("정기급여");
    await page.getByLabel("금액 1").fill("100");
    const receipt = page.waitForResponse(r => r.url().endsWith("/api/salaries"));
    await page.getByRole("button", { name: "명세 저장" }).click();
    const { id } = await (await receipt).json();
    await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
    await page.getByRole("link", { name: "거래 내역으로" }).click();
    await link.click();
    const month = page.getByRole("table", { name: "월별 입금 실적" }).getByRole("row").filter({ hasText: "2005-03" });
    await expect(month).toContainText("₩100");
    await page.getByLabel("금액 1").fill("137");
    await banner.getByRole("button", { name: "삭제" }).click();
    await expect(page.locator(`[data-salary-id="${id}"]`)).toContainText("재연결 필요");
    await expect(month).toHaveCount(0);
    await expect(page.getByLabel("금액 1")).toHaveValue("137");
    await expect(page.getByRole("button", { name: "명세 저장" })).toBeDisabled();
    expect(await generated()).toHaveLength(0);
  } finally {
    for (const t of await generated()) expect((await request.delete(base + "/transactions/" + t.id)).ok()).toBeTruthy();
    expect((await request.delete(base + "/rules/" + ruleId)).ok()).toBeTruthy();
  }
});
