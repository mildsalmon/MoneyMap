import { expect, test, type Page } from "./test";
import { trendMonths, trendPoint, monthEnd } from "../src/views/categoryTrends";
import { ledger } from "../src/views/moneyFlowModel";
import type { Account, Txn } from "../src/api/types";

const accounts = ["현금", "식비", "외식", "식료품", "세금", "급여", "교통", "도서"].map((name, i) => ({
  id: i + 1, name, type: i === 0 ? "asset" : i === 5 ? "income" : "expense", currency: "KRW",
  archived: i === 2, parent_id: i === 2 || i === 3 ? 2 : null,
})) as Account[];

function transaction(date: string, ...entries: [number, number][]): Txn {
  const offset = -entries.reduce((s, [, amount]) => s + amount, 0);
  return { date, scenario_id: 1, postings: [...entries, [1, offset]].map(([account_id, amount]) =>
    ({ account_id, amount: { amount, currency: "KRW" } })) } as Txn;
}

const txns = [
  transaction("2025-02-01", [3, 300]),
  transaction("2025-12-10", [3, 90]),
  transaction("2026-01-01", [3, 100], [4, 100], [3, 40]),
  transaction("2026-01-02", [3, -30]),
  transaction("2026-02-10", [5, 800], [7, 50], [8, 20]),
  transaction("2026-02-12", [6, -4000]),
  transaction("2026-02-14", [4, 300]),
  transaction("2026-02-28", [3, 8000]),
];
const today = "2026-02-15";

async function openTrends(page: Page, entries = txns) {
  await page.clock.setFixedTime(new Date(today + "T12:00:00+09:00"));
  await page.route("**/api/accounts", r => r.fulfill({ json: accounts }));
  await page.route("**/api/transactions?*", r => r.fulfill({ json: entries }));
  await page.goto("/money-flow");
  await page.getByRole("button", { name: "분류별 추이" }).click();
  return page.getByRole("region", { name: "분류별 그래프" });
}

test("분할 거래는 대분류와 각 세부 계정에서 한 번씩 집계한다", () => {
  const { statistics } = ledger(accounts, txns, today);
  expect(statistics("2026-01", 2, true)).toEqual({ amount: 210n, count: 2n });
  expect(statistics("2026-01", 3, false)).toEqual({ amount: 110n, count: 2n });
  expect(statistics("2026-01", 4, false)).toEqual({ amount: 100n, count: 1n });
  expect(statistics("2026-01", 7, true)).toEqual({ amount: 0n, count: 0n });
  expect(statistics("2025-11", 2, true)).toBeNull();
  expect(statistics("2026-02", 2, true)).toEqual({ amount: 300n, count: 1n });
});

test("연도 경계의 이동평균은 앞의 두 달까지 사용하고 누락 월은 건너뛰지 않는다", () => {
  const data = ledger(accounts, txns, today);
  expect(trendMonths(data.firstMonth, "2026-02", 6)).toEqual([
    "2025-09", "2025-10", "2025-11", "2025-12", "2026-01", "2026-02",
  ]);
  expect(trendMonths(data.firstMonth, "2026-02", 0)).toHaveLength(13);
  const point = (m: string) => trendPoint(data, { id: 2, subtree: true }, m, "amount");
  expect(point("2026-01").average).toBeNull();
  expect(point("2026-02")).toEqual({ value: 300n, average: 200n, previous: 300n });
  expect(point("2025-11").value).toBeNull();
  expect(monthEnd("2024-02", today)).toBe("2024-02-29");
  expect(monthEnd("2026-02", today)).toBe(today);
});

test("상위 세 분류에서 세부 분류, 건수, 전년 동월, 실제 거래로 이동한다", async ({ page }) => {
  const chart = await openTrends(page);
  await expect(chart.getByRole("checkbox", {checked:true})).toHaveCount(3);
  await expect(chart.getByLabel("도서")).not.toBeChecked();
  await chart.getByLabel("도서").check();
  await chart.getByLabel("조회 기간").selectOption("6");
  await chart.getByLabel("3개월 이동평균").check();
  await expect(chart.getByText("평균 ₩200", {exact:true})).toBeVisible();
  await chart.getByLabel("표시 기준").selectOption("count");
  await expect(chart.getByRole("link", {name:"2026-01 식비 2건"}).first()).toBeVisible();
  await chart.getByLabel("세부 분류").selectOption("2");
  await expect(chart.getByRole("checkbox", {name: "외식", exact:true})).toBeChecked();
  await page.getByRole("button", {name:"전년 동월 비교"}).click();
  await expect(chart.getByRole("link", {name:"2025-02 외식 1건"}).first()).toBeVisible();
  await page.setViewportSize({width:390, height:844});
  expect(await page.locator(".main").evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
  const writes: string[] = [];
  page.on("request", r => { if (r.method() === "POST") writes.push(r.url()); });
  await chart.locator("svg").getByRole("link", {name:"2026-01 외식 2건"}).click();
  await expect(page).toHaveURL(/start=2026-01-01&end=2026-01-31&account_id=3&include_descendants=false/);
  await expect(page.getByText("일반 거래 내역에서 정정하기")).toBeVisible();
  expect(writes).toEqual([]);
});

test("기간 끝과 상위 분류가 공통 필터를 따르고 좁은 화면에서 최신 달을 보여 준다", async ({ page }) => {
  const chart = await openTrends(page);
  await chart.getByLabel("조회 기간").selectOption("0");
  await expect(chart.locator("tbody tr")).toHaveCount(13);
  for (const width of [700, 390]) {
    await page.setViewportSize({ width, height: 844 });
    await chart.locator("svg").scrollIntoViewIfNeeded();
    await expect(chart.locator("svg text").last()).toBeInViewport();
  }
  await chart.getByRole("checkbox", { name: "교통" }).uncheck();
  await chart.getByRole("checkbox", { name: "식비" }).uncheck();
  await page.getByLabel("세금 제외").check();
  await expect(chart.getByRole("checkbox", { name: "세금" })).toHaveCount(0);
  await expect(chart.getByRole("checkbox", { name: "식비" })).toBeChecked();
  await chart.getByLabel("수입 또는 지출").selectOption("income");
  await page.getByLabel("급여만 보기").check();
  await expect(chart.locator("tbody a").first()).toHaveAttribute("href", /start=2026-02-01&end=2026-02-15&account_id=6&include_descendants=true/);
  await expect(chart.locator("tbody a").first()).toHaveText("₩4,000");
  await chart.getByRole("checkbox", { name: "급여" }).uncheck();
  await expect(chart.getByText("비교할 분류를 선택하세요.")).toBeVisible();
  await chart.getByRole("button", { name: "상위 3개" }).click();
  await page.getByLabel("조회 월").selectOption("01");
  await expect(chart.locator("tbody tr").first().locator("th")).toHaveText("2026-01");
  await page.getByLabel("조회 연도").selectOption("2025");
  await page.getByLabel("조회 월").selectOption("01");
  await expect(chart.getByText("해당 기간에 거래 기록이 없습니다.")).toBeVisible();
  await page.getByRole("button", { name: "초기화" }).click();
  await expect(page.getByRole("button", { name: "기간별 수지" })).toHaveAttribute("aria-pressed", "true");
});

test("두 그래프에서 현재 보이는 분류만 모두 선택하거나 해제한다", async ({ page }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const chart = await openTrends(page);
  const all = chart.getByRole("button", { name: "모두 선택" });
  const clear = chart.getByRole("button", { name: "모두 해제" });
  const columns = chart.locator("thead th.num");
  await all.click();
  await expect(columns).toHaveCount(4);
  await expect(all).toBeDisabled();
  await chart.getByRole("checkbox", { name: "도서" }).uncheck();
  await expect(columns).toHaveCount(3);
  await page.getByRole("button", { name: "전년 동월 비교" }).click();
  await clear.click();
  await expect(chart.getByText("비교할 분류를 선택하세요.")).toBeVisible();
  await expect(clear).toBeDisabled();
  await page.getByLabel("세금 제외").check();
  await all.click();
  await expect(columns).toHaveCount(3);
  await expect(chart.getByRole("columnheader", { name: "세금" })).toHaveCount(0);
  await page.getByLabel("세금 제외").uncheck();
  await expect(chart.getByRole("checkbox", { name: "세금" })).not.toBeChecked();
  await all.click();
  await expect(columns).toHaveCount(4);
  await chart.getByRole("button", { name: "상위 3개" }).click();
  await expect(columns).toHaveCount(3);
  await chart.getByLabel("세부 분류").selectOption("2");
  await clear.click();
  await all.click();
  await expect(columns).toHaveText(["식료품", "외식"]);
  await chart.getByLabel("수입 또는 지출").selectOption("income");
  await clear.click();
  await all.click();
  await expect(columns).toHaveText(["급여"]);
  expect(await page.locator(".main").evaluate(el => el.scrollWidth <= el.clientWidth)).toBeTruthy();
});

test("큰 금액의 3개월 평균도 원 단위로 반올림한다", () => {
  for (const amount of [9007199254740993n, -9007199254740993n]) {
    const entries = ["2025-12", "2026-01", "2026-02"].map(m => {
      const txn = transaction(m + "-01", [3, Number(amount)]);
      txn.postings[0].exact_minor = String(amount);
      txn.postings[1].exact_minor = String(-amount);
      return txn;
    });
    const point = trendPoint(ledger(accounts, entries, today), { id: 2, subtree: true }, "2026-02", "amount");
    expect(point.average).toBe(amount);
  }
});

test("겹치는 점은 월별 거래 링크를 분류별로 선택할 수 있다", async ({ page }) => {
  await openTrends(page, [transaction("2026-02-01", [3, 20000], [5, 20000])]);
  const ticks = await page.locator(".ct-axis span").allTextContents();
  expect(new Set(ticks).size).toBe(ticks.length);
  await page.locator(".ct-scroll svg a").last().click();
  const choices = page.getByRole("group", { name: "겹친 점의 거래 내역" });
  await expect(choices.getByRole("link")).toHaveCount(2);
  await choices.getByRole("link", { name: /식비/ }).click();
  await expect(page).toHaveURL(/account_id=2&include_descendants=true/);
});
