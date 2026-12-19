import { expect, test, type Page } from "./test";
import { withLedger } from "./withLedger";

const field = (page: Page, name: string) => page.getByLabel(name, { exact: true });
const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const link = (page: Page, name: string) => page.getByRole("link", { name, exact: true });

async function capture(page: Page, feature: string) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth - innerWidth)).toBe(0);
  const result = page.locator(".cash-totals");
  if (await result.count()) await result.evaluate((node) => node.scrollIntoView({ block: "center" }));
  expect(await page.getByRole("main").evaluate((node) => node.scrollWidth - node.clientWidth)).toBe(0);
  await page.screenshot({ path: test.info().outputPath(feature + ".png") });
}

test("대출 계약을 대사하고 시나리오의 현금 부족과 추가 상환 비용을 비교한다", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("journey.db"), "empty", async (api) => {
    await page.setViewportSize({ width: 1440, height: 1000 });
    async function seed(path: string, data: object) {
      const res = await request.post(api + path, { data });
      expect(res.ok(), await res.text()).toBeTruthy();
      return (await res.json()).id;
    }
    const debt = await seed("/accounts", { type: "liability", name: "신용대출" });
    const bank = await seed("/accounts", { type: "asset", name: "생활비 통장" });
    const fee = await seed("/accounts", { type: "expense", name: "은행 이자" });
    const cost = await seed("/accounts", { type: "expense", name: "이사비" });
    await seed("/transactions", {
      date: "2026-01-31",
      description: "대출 실행",
      postings: [
        { account_id: debt, amount: -1200000 },
        { account_id: bank, amount: 1200000 },
      ],
    });
    await seed("/transactions", {
      date: "2026-02-01",
      description: "원리금 납입 · 내 집 마련 대출 1차 상환 자동이체",
      postings: [
        { account_id: bank, amount: -210000 },
        { account_id: debt, amount: 200000 },
        { account_id: fee, amount: 10000 },
      ],
    });
    const ledger = async () => (await request.get(api + "/transactions")).json();
    const before = await ledger();
    await page.goto("/");
    await button(page, "계정·개시잔액").click();
    await link(page, "잔액 대사").click();
    await link(page, "대출 계약").click();
    const save = async () => {
      await button(page, "저장").click();
      await expect(button(page, "저장")).toHaveCount(0);
      await expect(page.getByRole("heading", { name: "주거자금" })).toBeVisible();
    };
    await field(page, "기준일").fill("2026-02-01");
    await button(page, "새 계약").click();
    await field(page, "계약명").fill("주거자금");
    await page.getByRole("combobox", { name: "부채 계정" }).selectOption(String(debt));
    await field(page, "기초 원금").fill("0");
    await field(page, "한도").fill("1500000");
    await save();
    await button(page, "금리 추가").click();
    await field(page, "연이율 (%)").fill("35");
    await save();
    await button(page, "금리 수정").click();
    await field(page, "연이율 (%)").fill("36.5");
    await save();
    await button(page, "명세 추가").click();
    await field(page, "명세 잔액").fill("1000000");
    await save();
    for (const [kind, amount] of [
      ["인출", "1200000"],
      ["정기 원금", "200000"],
      ["이자", "10000"],
    ]) {
      await button(page, "분개 연결").click();
      await page.getByRole("combobox", { name: "구분" }).selectOption({ label: kind });
      await page.getByRole("combobox", { name: "실제 분개" }).selectOption({ index: 1 });
      if (kind !== "인출") await page.getByRole("combobox", { name: "연결 명세" }).selectOption("2026-02-01");
      if (kind === "정기 원금") {
        await field(page, "배분 금액").fill("200001");
        await button(page, "저장").click();
        await expect(page.getByRole("alert")).toContainText("분개 금액");
      }
      const value = field(page, "배분 금액");
      await value.selectText();
      await value.pressSequentially(amount);
      await expect(value).toHaveValue(amount);
      await save();
    }
    await page.reload();
    const main = page.getByRole("main");
    for (const text of [
      "적용 연이율 36.5%",
      "기말 원금 ₩1,000,000",
      "한도 잔여 ₩500,000",
      "이자 비용 ₩10,000",
      "미배분 잔액 ₩0",
      "차이 ₩0",
    ])
      await expect(main).toContainText(text);
    await page.getByText(/명세 ₩1,000,000/).click();
    await capture(page, "41-loan");
    await page.setViewportSize({ width: 390, height: 844 });
    await button(page, "분개 연결").click();
    const posting = page.getByRole("combobox", { name: "실제 분개" });
    await expect(posting).toBeInViewport();
    await posting.selectOption({ index: 1 });
    await capture(page, "41-loan-edit-mobile");
    await button(page, "취소").click();
    await page
      .locator(".loan-metrics")
      .first()
      .evaluate((node) => node.scrollIntoView({ block: "center" }));
    await capture(page, "41-loan-mobile");
    await page.setViewportSize({ width: 1440, height: 1000 });
    await button(page, "시나리오").click();
    await field(page, "이름").fill("이사 계획");
    await field(page, "시작 기준일").fill("2026-01-31");
    await button(page, "+ 새 시나리오").click();
    await page.getByRole("tab", { name: "가정", exact: true }).click();
    await field(page, "예정 거래 내역").fill("이사 비용");
    await field(page, "예정 거래 날짜").fill("2026-02-13");
    await field(page, "분개 1 계정").selectOption(String(bank));
    await field(page, "분개 2 계정").selectOption(String(cost));
    await field(page, "분개 1 금액 (부호 포함)").fill("-1000000");
    await field(page, "분개 2 금액 (부호 포함)").fill("1000000");
    await button(page, "예정 거래 저장").click();
    await expect(page.getByRole("table", { name: "시나리오 예정 거래" })).toContainText("이사 비용");
    await page.getByRole("tab", { name: "개요", exact: true }).click();
    await link(page, "월간 현금표").click();
    await expect(main).toContainText("현금 계정을 선택하세요");
    await field(page, "조회 월").fill("2026-02");
    await field(page, "마감 기준일").fill("2026-02-01");
    await button(page, "생활비 통장").click();
    await page.reload();
    const totals = main.locator("article");
    await expect(totals.first()).toContainText("₩990,000");
    await expect(totals.last()).toContainText("−₩10,000");
    await button(page, "비교안 첫 부족일 2026-02-13").click();
    await expect(link(page, "2026-02-13 실제 거래")).toBeFocused();
    await capture(page, "42-cash");
    await link(page, "추가 상환 비교").click();
    const area = page.getByRole("region", { name: "추가 상환 비교" });
    await area.getByLabel("대출 계약").selectOption({ index: 1 });
    await area.getByLabel("정기 원금").fill("200000");
    await area.getByLabel("첫 납부일").fill("2026-02-11");
    await area.getByLabel("추가 상환일").fill("2026-02-01");
    await area.getByLabel("비교 종료일").fill("2026-02-13");
    await area.getByLabel("추가 원금").fill("1000001");
    await button(page, "비교하기").click();
    await expect(area.getByRole("alert")).toContainText("잔여 원금");
    await area.getByLabel("추가 원금").fill("300000");
    await button(page, "비교하기").click();
    await expect(area).toContainText("절약 이자 ₩3,000");
    await page.reload();
    await expect(area).toContainText("기준일 실제 마감 ₩990,000 · 계약 원금 ₩1,000,000");
    await expect(totals.first()).toContainText("−₩220,000");
    await expect(totals.last()).toContainText("−₩517,000");
    await expect(totals.last()).toContainText("₩500,000");
    await capture(page, "43-payoff");
    // The return month does not affect loan terms or saved comparison results.
    await field(page, "조회 월").fill("2026-03");
    await expect(area).toContainText("절약 이자 ₩3,000");
    await area.getByLabel("추가 원금").fill("150000");
    await field(page, "조회 월").fill("2026-04");
    await expect(area.getByLabel("추가 원금")).toHaveValue("150000");
    await expect(area.getByRole("table")).toHaveCount(0);
    await button(page, "비교하기").click();
    await expect(area).toContainText("절약 이자 ₩1,500");
    await page.setViewportSize({ width: 390, height: 844 });
    await area.getByLabel("추가 원금").fill("300000");
    await button(page, "비교하기").click();
    await expect(area).toContainText("절약 이자 ₩3,000");
    await capture(page, "43-payoff-mobile");
    await link(page, "월간 현금표로 돌아가기").click();
    await expect(totals.last()).toContainText("−₩10,000");
    await expect(field(page, "조회 월")).toHaveValue("2026-04");
    await field(page, "조회 월").fill("2026-02");
    await expect(totals.last()).toContainText("−₩10,000");
    await capture(page, "42-cash-mobile");
    expect(await ledger()).toEqual(before);
  });
});

test("모바일에서 연초 일시납과 매월 말 분할 납입을 검산하고 잘못된 조건을 바로잡는다", async ({
  page,
  request,
}, info) => {
  await withLedger(page, info.outputPath("growth.db"), "empty", async (api) => {
    await page.setViewportSize({ width: 390, height: 844 });
    const scenarios = async () => (await request.get(api + "/scenarios")).json();
    const before = await scenarios();
    await page.goto("/");
    await button(page, "시나리오").click();
    await link(page, "장기 복리 비교").click();
    const compare = button(page, "비교하기");
    const years = field(page, "기간 (년)");
    await years.fill("0");
    await compare.click();
    await expect(page.getByRole("alert")).toContainText("1~100년");
    await years.fill("1");
    for (const name of ["가정 A", "가정 B"]) {
      const plan = page.getByRole("group", { name });
      await plan.getByLabel("시작액").fill("1000000");
      await plan.getByLabel("연간 납입액").fill("120000");
      await plan.getByRole("button", { name: "마지막 자산 삭제" }).click();
      await plan.getByLabel("자산 1 비중").fill("100");
      await plan.getByLabel("자산 1 연이율").fill("10");
      await plan.getByLabel("납입 주기").selectOption(name === "가정 A" ? "year" : "month");
      await plan.getByLabel("납입 시점").selectOption(name === "가정 A" ? "begin" : "end");
    }
    await compare.click();
    const result = page.getByRole("table", { name: "연도별 비교" });
    await expect(result.getByRole("row").last()).toHaveText(
      "1년₩1,120,000₩1,232,000+₩112,000₩1,120,000₩1,225,405+₩105,405",
    );
    await expect(page.getByRole("heading", { name: /잔액 차이/ })).toContainText("+₩6,595");
    await result.scrollIntoViewIfNeeded();
    await capture(page, "53-compound-mobile");
    await page.setViewportSize({ width: 1440, height: 1000 });
    await result.scrollIntoViewIfNeeded();
    await capture(page, "53-compound");
    const rate = page.getByRole("group", { name: "가정 B" }).getByLabel("자산 1 연이율");
    await rate.fill("-101");
    await expect(result).toBeHidden();
    await compare.click();
    await expect(page.getByRole("alert")).toContainText("가정 B");
    await rate.fill("-100");
    await compare.click();
    await expect(result.getByRole("row").last()).toContainText("₩10,000−₩1,110,000");
    await page.reload();
    await expect(years).toHaveValue("2");
    await expect(result).toBeHidden();
    expect(await scenarios()).toEqual(before);
  });
});
