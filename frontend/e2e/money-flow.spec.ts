import { expect, test } from "./test";

test("자금 흐름은 실제 원화 거래를 읽고 기간과 계정 필터로 양쪽을 맞춘다", async ({ page }) => {
  await page.clock.setFixedTime(new Date("2026-06-20T12:00:00+09:00"));
  const writes: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST") writes.push(request.url());
  });
  const accounts = ["현금", "급여", "세금", "식비", "외식", "기타수익", "외화"].map((name, id) => ({
    name, id: id + 1, type: [0, 6].includes(id) ? "asset" : [1, 5].includes(id) ? "income" : "expense",
    currency: id === 6 ? "USD" : "KRW", parent_id: id === 4 ? 4 : null, archived: id === 4,
  }));
  const txn = (date: string, id: number, amount: number, offset = 1) => ({
    date, scenario_id: 1, postings: [
      { account_id: id, amount: { amount, currency: "KRW" } },
      { account_id: offset, amount: { amount: -amount, currency: "KRW" } },
    ],
  });
  await page.route("**/api/accounts", r => r.fulfill({ json: accounts }));
  await page.route("**/api/transactions?*", r => r.fulfill({ json: [
    txn("2026-05-01", 2, -100000), txn("2026-05-02", 3, 95000), txn("2026-05-03", 5, 25000),
    txn("2026-06-01", 6, -40000), txn("2026-06-02", 3, -5000),
    txn("2026-06-21", 5, 88888), txn("2026-05-04", 5, 99999, 7),
  ] }));
  await page.goto("/money-flow");
  await expect(page.getByRole("heading", { name: "자금 흐름", exact: true })).toBeVisible();
  await expect(page.getByRole("img", { name: /산키/ })).toBeVisible();
  const totals = page.getByRole("region", { name: "기간 합계" });
  await expect(totals).toContainText("₩25,000");
  await expect(page.getByText("원화로 확인할 수 없는 거래 1건 제외")).toBeVisible();
  await page.getByRole("button", { name: /^5월 수입/ }).click();
  await expect(totals).toContainText("부족액₩20,000");
  await expect(page.getByText("120%", {exact: true})).toBeVisible();
  await page.getByText("세금 제외", {exact:true}).click();
  await expect(totals).toContainText("남은 금액₩75,000");
  await page.locator("summary").filter({hasText:"식비"}).click();
  await expect(page.getByText("외식", {exact:true})).toBeVisible();
  await page.getByRole("button", {name:"수입", exact:true}).click();
  await expect(page.locator(".mf-list")).toContainText("급여");
  await page.getByRole("button", {name:"초기화"}).click();
  await page.getByLabel("조회 월").selectOption("06");
  await expect(page.getByText("세금 차감", {exact:true})).toBeVisible();
  await page.getByLabel("급여만 보기").check();
  await expect(totals).toContainText("남은 금액₩5,000");
  await page.setViewportSize({width:390, height:844});
  expect(await page.locator(".main").evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  await page.getByLabel("조회 월").selectOption("01");
  await expect(page.getByText("해당 기간에 거래 기록이 없습니다.")).toBeVisible();
  expect(writes).toEqual([]);
});

test("새로고침 후에도 선택 기간과 분할 거래의 원 단위 합계가 일치한다", async ({ page }) => {
  let cleared = false;
  let url = "";
  await page.route("**/api/accounts", r => r.fulfill({ json: ["급여", "세금", "식비"].map((name, i) => ({
    id: i + 1, name, currency: "KRW", parent_id: null, type: i ? "expense" : "income",
  })) }));
  await page.route("**/api/transactions?*", r => {
    url = r.request().url();
    return r.fulfill({ json: cleared ? [] : [{
      scenario_id: 1, date: "2021-03-01",
      postings: ["-9007199254740993", "9007199254740991", "2"].map((exact_minor, i) => ({
        account_id: i + 1, exact_minor, amount: { currency: "KRW", amount: Number(exact_minor) },
      })),
    }] });
  });
  await page.goto("/money-flow");
  const year = page.getByLabel("조회 연도");
  await year.selectOption("2021");
  expect(new URL(url).searchParams.get("exact_minor")).toBe("true");
  expect(new URL(url).searchParams.get("scenario_id")).toBe("1");
  await expect(page.getByRole("img", { name: /산키/ })).toHaveAccessibleName(
    /급여 ₩9,007,199,254,740,993.*세금 ₩9,007,199,254,740,991.*식비 ₩2/);
  await page.getByLabel("조회 월").selectOption("03");
  cleared = true;
  await page.getByRole("button", {name:"새로고침"}).click();
  await expect(page.getByText("해당 기간에 거래 기록이 없습니다.")).toBeVisible();
  await expect(year).toHaveValue("2021");
  await expect(page.getByLabel("조회 월")).toHaveValue("03");
});

test("조회 실패 후 재시도하고 전체 기간에서 연도별로 이동한다", async ({page}) => {
  let failed = true;
  await page.route("**/api/accounts", route => route.fulfill({json: []}));
  await page.route("**/api/transactions?*", route => failed
    ? route.fulfill({status: 503})
    : route.fulfill({json: [{ scenario_id: 1, date: "2020-01-12", postings: [] }]}));
  await page.goto("/money-flow");
  await expect(page.getByRole("alert")).toBeVisible();
  failed = false;
  await page.getByRole("button", {name:"다시 시도"}).click();
  await page.getByLabel("조회 연도").selectOption("");
  await expect(page.getByLabel("조회 월")).toBeDisabled();
  await page.getByRole("button", {name:/^2020년 수입/}).click();
  await expect(page.getByLabel("조회 연도")).toHaveValue("2020");
  await expect(page.getByText("선택한 조건에 표시할 수입과 지출이 없습니다.")).toBeVisible();
});
