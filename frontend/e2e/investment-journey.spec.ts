import { emptyLedgerTest as test } from "./withLedger";
import { expect, type APIRequestContext, type Page } from "./test";

async function portfolio(request: APIRequestContext, base: string) {
  const create = async (path: string, data: object) => {
    const response = await request.post(base + path, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return (await response.json()).id;
  };
  const fund = await create("/accounts", { name: "연금 투자", type: "asset" });
  const income = await create("/accounts", { name: "투자 수입", type: "income" });
  let saleId = 0;
  for (const [date, description, amount] of [
    ["2026-02-04", "매도 대금 정산", 1500],
    ["2026-02-10", "펀드 배당 입금", 75],
  ] as const) {
    const transactionId = await create("/transactions", {
      date, description,
      postings: [{ account_id: fund, amount }, { account_id: income, amount: -amount }],
    });
    if (description === "매도 대금 정산") saleId = transactionId;
  }
  const ledger = async () => (await request.get(base + "/transactions")).json();
  return { id: String(fund), saleId, ledger, before: await ledger() };
}

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });
const link = (page: Page, name: string) => page.getByRole("link", { name, exact: true });
const metric = (page: Page, label: string) => page.getByText(label, { exact: true }).locator("..").locator("dd");

async function trades(page: Page, id: string) {
  await button(page, "외화 원장").click();
  await link(page, "종목 체결").click();
  await expect(page.getByText("등록한 체결이 없습니다.")).toBeVisible();
  for (const sell of [false, true]) {
    await page.getByLabel("투자 계정").selectOption(id);
    await page.getByLabel("종목 코드").fill("ABC");
    await page.getByLabel("체결 시각").fill(sell ? "2026-02-02T11:30" : "2026-01-19T09:30");
    await page.getByLabel("수량").fill(sell ? "1" : "5");
    await page.getByLabel("단가").fill(sell ? "1600" : "1000");
    if (sell) {
      await page.getByLabel("구분").selectOption("sell");
      await page.getByLabel("수수료").fill("100");
      await page.getByLabel("현금 결제일").fill("2026-02-04");
      await expect(page.getByLabel("입금 분개")).toContainText("매도 대금 정산");
      await page.getByLabel("입금 분개").selectOption({ index: 1 });
    }
    await button(page, "체결 저장").click();
    await expect(page.getByRole("article")).toHaveCount(sell ? 2 : 1);
  }
  const sale = page.getByRole("article").filter({ hasText: "매도 1 × 1600" });
  await expect(sale).toContainText("실현손익 500");
  await expect(sale).toContainText("잔량 4 · 잔여 원가 4000");
  return sale;
}

test.describe("투자 명세 대조", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });
  test("배당 비용을 정정하고 월말 휴장일 직전 종가로 잔여 보유액을 대조한다", async ({ page, request, ledgerApi }, info) => {
    const { id, ledger, before } = await portfolio(request, ledgerApi);
    await page.goto("/");
    await button(page, "외화 원장").click();
    await link(page, "배당 대조").click();
    await expect(page.getByText("등록한 배당이 없습니다.")).toBeVisible();
    await page.getByLabel("투자 계정").selectOption(id);
    await page.getByLabel("종목 코드").fill("ABC");
    await page.getByLabel("입금일").fill("2026-02-10");
    await page.getByLabel("세전액").fill("100");
    await page.getByLabel("세금").fill("20");
    await page.getByLabel("비용").fill("90");
    await expect(page.getByLabel("입금 분개")).toContainText("펀드 배당 입금");
    await page.getByLabel("입금 분개").selectOption({ index: 1 });
    await button(page, "배당 저장").click();
    await expect(page.getByRole("alert")).toBeVisible();
    await expect(page.getByRole("article")).toHaveCount(0);
    await page.getByLabel("비용").fill("4");
    await button(page, "배당 저장").click();
    await expect(page.getByRole("article")).toContainText("차이 −₩1");
    await button(page, "배당 수정").click();
    await page.getByLabel("비용").fill("5");
    await button(page, "배당 저장").click();
    await expect(page.getByRole("article")).toContainText("차이 ₩0");
    await page.reload();
    await expect(page.getByRole("article")).toContainText("실수령 ₩75");
    await page.getByRole("article").scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath("50-dividend.png") });
    await button(page, "배당 수정").click();
    await page.getByLabel("입금일").fill("2026-02-11");
    await expect(page.getByLabel("기존 분개 연결 해제")).not.toBeChecked();
    await button(page, "취소").click();
    await page.getByRole("link", { name: /펀드 배당 입금/ }).click();
    await expect(page.getByRole("row").filter({ hasText: "펀드 배당 입금" })).toBeVisible();
    await expect(page.getByRole("row").filter({ hasText: "매도 대금 정산" })).toHaveCount(0);

    await button(page, "대시보드").click();
    await link(page, "투자 계정 평가").click();
    await page.getByLabel("평가월").fill("2026-02");
    await page.getByRole("combobox", { name: "투자 계정", exact: true }).selectOption(id);
    await page.getByLabel("월말 평가액 (원)").fill("6375");
    await button(page, "평가액 저장").click();
    await expect(metric(page, "기말 (현금 포함)")).toHaveText("₩6,375");

    await trades(page, id);
    await link(page, "월말 종목 평가").click();
    await page.getByLabel("평가 월").fill("2025-12");
    await page.getByLabel("투자 계정").selectOption(id);
    await expect(page.getByText("월말에 보유한 종목이 없습니다.")).toBeVisible();
    await page.getByLabel("평가 월").fill("2026-02");
    const position = page.getByRole("article");
    await expect(position).toContainText("수량 4 · 잔여 원가 4000 KRW");
    await expect(position).toContainText("평가액 미평가 · 비중 보류");
    await page.getByLabel("종가", { exact: true }).fill("1200");
    await page.getByLabel("휴장일 직전 종가").check();
    await page.getByLabel("시세 기준일").fill("2026-02-27");
    await button(page, "평가액 비교").click();
    await expect(position).toContainText("평가액 ₩4,800 · 비중 100%");
    await expect(position).toContainText("미실현손익 ₩800");
    await expect(page.getByText("종목 합계 ₩4,800")).toBeVisible();
    await expect(page.getByText(/예수금을 입력하세요/)).toBeVisible();
    await page.getByLabel("월말 예수금").fill("1575");
    await button(page, "평가액 비교").click();
    const difference = page.getByText("차이 (종목 + 예수금 − 수동 평가액) ₩0");
    await expect(difference).toBeVisible();
    await page.setViewportSize({ width: 390, height: 960 });
    await difference.scrollIntoViewIfNeeded();
    await page.screenshot({ path: info.outputPath("52-positions.png") });
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.reload();
    await expect(page.getByLabel("투자 계정")).toHaveValue("");
    expect(await ledger()).toEqual(before);
  });
});

test.use({ locale: "en-US" });

test("체결 시각만 정정해도 결제일과 분개가 유지되고 평가·순자산에 매도 원금이 섞이지 않는다", async ({ page, request, ledgerApi }, info) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const { id, ledger, before } = await portfolio(request, ledgerApi);
  await page.goto("/");
  const sale = await trades(page, id);
  await sale.getByRole("button", { name: "체결 수정" }).click();
  // The native month/day/year/hour/minute control emits "" while the minute is blank.
  const time = page.getByLabel("체결 시각");
  await time.focus();
  for (let i = 0; i < 4; i++) await page.keyboard.press("ArrowRight");
  await page.keyboard.press("Backspace");
  await expect(time).toHaveValue("");
  await page.keyboard.press("3");
  await page.keyboard.press("1");
  await expect(time).toHaveValue("2026-02-02T11:31");
  await expect(page.getByLabel("현금 결제일")).toHaveValue("2026-02-04");
  await expect(page.getByLabel("기존 분개 연결 해제")).toHaveCount(0);
  await button(page, "체결 저장").click();
  await expect(sale).toContainText("11:31");
  await page.reload();
  await expect(sale).toContainText("2026-02-04 매도 대금 정산 ₩1,500");
  await page.screenshot({ path: info.outputPath("51-fills.png") });
  await sale.getByRole("button", { name: "체결 수정" }).click();
  await page.getByLabel("체결 시각").fill("2026-02-03T11:31");
  await expect(page.getByLabel("현금 결제일")).toHaveValue("2026-02-03");
  await expect(page.getByLabel("입금 분개")).toHaveValue("");
  const disconnect = page.getByLabel("기존 분개 연결 해제");
  await expect(disconnect).toBeVisible();
  await page.screenshot({ path: info.outputPath("51-unlink.png") });
  await button(page, "체결 저장").click();
  await expect(disconnect).toBeFocused();
  await button(page, "취소").click();

  await button(page, "대시보드").click();
  await link(page, "투자 계정 평가").click();
  await page.getByLabel("평가월").fill("2026-01");
  await page.getByRole("combobox", { name: "투자 계정", exact: true }).selectOption(id);
  const mark = page.getByLabel("월말 평가액 (원)");
  await mark.fill("5000");
  await button(page, "평가액 저장").click();
  await expect(metric(page, "기말 (현금 포함)")).toHaveText("₩5,000");
  await page.getByLabel("평가월").fill("2026-02");
  await expect(metric(page, "기초 (전월 말)")).toHaveText("₩5,000");
  await page.getByLabel("평가 범위").selectOption("invested");
  await mark.fill("4800");
  await page.getByLabel("별도 예수금").fill("1575");
  await page.getByLabel("수익 구분").selectOption("no");
  await button(page, "평가액 저장").click();
  await expect(metric(page, "총성과")).toHaveText("₩1,375");
  await expect(metric(page, "확정 순수익")).toHaveText("계산 보류");
  await link(page, "대시보드로 돌아가기").click();
  await link(page, "월말 순자산 비교").click();
  await page.getByLabel("기준월").fill("2026-02");
  await page.getByLabel("비교월").fill("2026-02");
  await button(page, "두 달 비교").click();
  await expect(page.getByRole("alert")).toContainText("기준월보다 뒤");
  await page.getByLabel("기준월").fill("2026-01");
  await button(page, "두 달 비교").click();
  await expect(page.getByText(/수익과 비용을 구분 중인 달/)).toBeVisible();
  await expect(metric(page, "순자산 증감")).toHaveText("+₩1,375");
  await expect(metric(page, "순수입")).toHaveText("계산 보류");
  await link(page, "투자자산과 별도 예수금").click();
  await page.getByLabel("수익 구분").selectOption("yes");
  await button(page, "평가액 저장").click();
  await expect(metric(page, "확정 순수익")).toHaveText("₩575");
  await expect(metric(page, "평가손익")).toHaveText("₩800");
  await page.screenshot({ path: info.outputPath("44-valuation.png"), fullPage: true });
  await page.goBack();
  await page.reload();
  await expect(metric(page, "순수입")).toHaveText("+₩575");
  await expect(metric(page, "평가 변동")).toHaveText("+₩800");
  await expect(metric(page, "기타 차이")).toHaveText("₩0");
  await page.screenshot({ path: info.outputPath("45-net-worth.png"), fullPage: true });

  await button(page, "외화 원장").click();
  await link(page, "종목 체결").click();
  await sale.getByRole("button", { name: "체결 수정" }).click();
  await expect(page.getByLabel("입금 분개")).toContainText("매도 대금 정산");
  await page.getByLabel("입금 분개").selectOption("");
  await disconnect.check();
  await button(page, "체결 저장").click();
  await expect(sale).toContainText("미연결");
  await page.reload();
  await expect(sale).toContainText("미연결");
  expect(await ledger()).toEqual(before);
});

test("체결 수정 중 원거래가 바뀌면 최신 분개로 다시 연결해 저장한다", async ({ page, request, ledgerApi }) => {
  const { id, saleId } = await portfolio(request, ledgerApi);
  await page.goto("/");
  const sale = await trades(page, id);
  await sale.getByRole("button", { name: "체결 수정" }).click();
  const picker = page.getByLabel("입금 분개");
  await expect(picker).toContainText("매도 대금 정산");
  const posting = await picker.inputValue();
  const path = ledgerApi + "/transactions/" + saleId;
  const tx = await (await request.get(path)).json();
  const corrected = await request.put(path, { data: {
    date: tx.date, memo: tx.memo, tags: tx.tags, description: "정정된 매도 정산",
    expected_version: tx.version, request_id: crypto.randomUUID(),
    postings: tx.postings.map(({ posting_id, account_id, amount }: Record<string, number>) =>
      ({ posting_id, account_id, amount })),
  }});
  expect(corrected.ok()).toBeTruthy();
  const conflict = page.waitForResponse(r => r.url().endsWith("/api/fx/fills") && r.request().method() === "POST");
  await button(page, "체결 저장").click();
  expect((await conflict).status()).toBe(409);
  await expect(picker).toContainText("정정된 매도 정산");
  await expect(picker).toHaveValue("");
  await picker.selectOption(posting);
  await button(page, "체결 저장").click();
  await expect(sale).toContainText("정정된 매도 정산 ₩1,500");
  await page.reload();
  await expect(sale).toContainText("정정된 매도 정산 ₩1,500");
});
