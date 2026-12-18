import { expect, test as sharedTest } from "./test";
import { withLedger } from "./withLedger";

const test = sharedTest.extend<{ base: string }>({
  base: async ({ page }, use, info) => withLedger(page, info.outputPath("broker.db"), "empty", use),
});
test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

test("배당을 입금에 연결하고 명세만 정정한다", async ({ page, request, base }) => {
  const account = async (name: string, type: string) =>
    (await (await request.post(base + "/accounts", { data: { name, type } })).json()).id;
  const bank = await account("투자지갑", "asset"),
    income = await account("배당수익", "income");
  await request.post(base + "/transactions", {
    data: {
      date: "2026-02-02",
      description: "분배금",
      postings: [
        { account_id: bank, amount: 15 },
        { account_id: income, amount: -15 },
      ],
    },
  });
  const posts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") posts.push(new URL(r.url()).pathname);
  });
  await page.goto("/fx");
  await page.getByRole("link", { name: "배당 대조" }).click({ timeout: 4000 });
  await page.getByLabel("투자 계정").selectOption(String(bank));
  await page.getByLabel("종목 코드").fill("ABC");
  await page.getByLabel("입금일").fill("2026-02-02");
  await page.getByLabel("세전액").fill("20");
  await page.getByLabel("세금").fill("3");
  await page.getByLabel("비용").fill("1");
  await expect(page.getByLabel("입금 분개")).toContainText("분배금");
  await page.getByLabel("입금 분개").selectOption({ index: 1 });
  await page.getByRole("button", { name: "배당 저장" }).click();
  await expect(page.getByRole("article")).toContainText("차이 −₩1");
  await expect(page.getByText("2026-02 · KRW · 세전 ₩20 · 세금 ₩3 · 비용 ₩1 · 실수령 ₩16")).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "배당 수정" }).click();
  await page.getByLabel("세전액").fill("19");
  await page.getByRole("button", { name: "배당 저장" }).click();
  await expect(page.getByRole("article")).toContainText("차이 ₩0");
  expect(posts).toEqual(["/api/fx/dividends", "/api/fx/dividends"]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("체결 순번대로 원가를 배분하고 초과 매도의 수정을 거절한다", async ({ page, request, base }) => {
  const bank = (
    await (await request.post(base + "/accounts", { data: { name: "개인투자", type: "asset" } })).json()
  ).id;
  await page.goto("/fx");
  await page.getByRole("link", { name: "종목 체결" }).click({ timeout: 5000 });
  async function enter(seq: number, quantity: string, price: string, fee: string, side: string) {
    await page.getByLabel("투자 계정").selectOption(String(bank));
    await page.getByLabel("종목 코드").fill("ETF");
    await page.getByLabel("체결 시각").fill("2026-03-01T09:01");
    await page.getByLabel("순번").fill(String(seq));
    if (seq === 1) await page.getByLabel("현금 결제일").fill("2026-03-05");
    await page.getByLabel("구분").selectOption(side);
    await page.getByLabel("수량").fill(quantity);
    await page.getByLabel("단가").fill(price);
    await page.getByLabel("수수료").fill(fee);
    await page.getByRole("button", { name: "체결 저장" }).click();
    await expect(page.getByRole("article")).toHaveCount(seq);
  }
  await enter(1, "2", "9", "2", "buy");
  await expect(page.getByLabel("현금 결제일")).toHaveValue(
    (await page.getByLabel("체결 시각").inputValue()).slice(0, 10),
  );
  await enter(2, "1", "10", "0", "buy");
  await enter(3, "1", "14", "1", "sell");
  await page.reload();
  const latest = page.getByRole("article").first();
  await expect(latest).toContainText("잔량 2 · 잔여 원가 20 · 평단 10");
  await expect(latest).toContainText("실현손익 3");
  await latest.getByRole("button").click();
  await page.getByLabel("수량").fill("4");
  await page.getByRole("button", { name: "체결 저장" }).click();
  await expect(page.getByRole("alert")).toContainText("보유 수량");
  await expect(latest).toContainText("잔량 2");
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("휴장일에만 직전 종가를 적용하고 월말 환율이 없으면 비중을 보류한다", async ({ page, request, base }) => {
  const bank = (
    await (await request.post(base + "/accounts", { data: { name: "주식계정", type: "asset" } })).json()
  ).id;
  const data = {
    account_id: bank,
    symbol: "ABC",
    executed_at: "2026-02-10T09:00",
    sequence: 1,
    currency: "JPY",
    version: 0,
    request_id: crypto.randomUUID(),
    side: "buy",
    quantity: "2",
    price: "5",
    fee: "0",
  };
  expect((await request.post(base + "/fx/fills", { data })).ok()).toBeTruthy();
  expect(
    (
      await request.post(base + "/fx/fills", {
        data: {
          ...data,
          symbol: "B",
          quantity: "1",
          price: "14",
          currency: "KRW",
          request_id: crypto.randomUUID(),
        },
      })
    ).ok(),
  ).toBeTruthy();
  const posts: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") posts.push(new URL(r.url()).pathname);
  });
  await page.goto("/fx");
  await page.getByRole("link", { name: "월말 종목 평가" }).click({ timeout: 5000 });
  await page.getByLabel("평가 월").fill("2026-02");
  await page.getByLabel("투자 계정").selectOption(String(bank));
  const abc = page.getByRole("article").filter({ hasText: "ABC" });
  const second = page.getByRole("article").filter({ hasText: "B · KRW" });
  await abc.getByLabel("종가", { exact: true }).fill("6");
  await abc.getByLabel("휴장일 직전 종가").check();
  await abc.getByLabel("시세 기준일").fill("2026-02-27");
  await second.getByLabel("종가", { exact: true }).fill("16");
  await page.getByRole("button", { name: "평가액 비교" }).click();
  await expect(abc).toContainText("환율 미입력");
  await expect(second).toContainText("비중 보류");
  expect(
    (
      await request.put(base + "/fx/quotes", {
        data: { currency: "JPY", rate: "2", rate_date: "2026-02-28", source: "검산" },
      })
    ).ok(),
  ).toBeTruthy();
  await page.getByRole("button", { name: "평가액 비교" }).click();
  await expect(abc).toContainText("비중 60%");
  await expect(abc).toContainText("미실현손익 ₩4");
  await expect(page.getByText("종목 합계 ₩40")).toBeVisible();
  expect(posts.every((p) => p === "/api/fx/positions-month")).toBe(true);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

test("외화 명세를 원화로 결제하면 환산 근거가 있을 때만 입금과 대조한다", async ({ page, request, base }) => {
  const account = async (name: string, type: string) =>
    (await (await request.post(base + "/accounts", { data: { name, type } })).json()).id;
  const bank = await account("투자계좌", "asset"),
    income = await account("배당수익", "income"),
    other = await account("증권거래", "asset");
  const day = "2026-02-02";
  for (const [amount, offset, description] of [
    [30, income, "배당정산"],
    [-27000, other, "달러매수정산"],
  ] as const) {
    const res = await request.post(base + "/transactions", {
      data: {
        date: day,
        description,
        postings: [
          { account_id: bank, amount },
          { account_id: offset, amount: -amount },
        ],
      },
    });
    expect(res.ok()).toBeTruthy();
  }
  const before = await (await request.get(base + "/transactions")).json();
  await page.goto("/fx/dividends");
  await page.getByLabel("투자 계정").selectOption(String(bank));
  await page.getByLabel("종목 코드").fill("JP");
  await page.getByLabel("명세 통화").selectOption("JPY");
  await page.getByLabel("입금일").fill(day);
  await page.getByLabel("세전액").fill("20");
  await page.getByLabel("세금").fill("3");
  await page.getByLabel("비용").fill("1");
  await expect(page.getByLabel("입금 분개")).toContainText("배당정산");
  await page.getByLabel("입금 분개").selectOption({ index: 1 });
  await page.getByRole("button", { name: "배당 저장" }).click();
  const article = page.getByRole("article");
  await expect(article).toContainText("배당정산 ₩30");
  await expect(article).toContainText("차이 계산 보류");
  await page.getByRole("link", { name: /입금일 환율 입력/ }).click();
  await page.getByText("수동 평가환율 입력").click();
  await page.getByLabel("평가 통화").selectOption("JPY");
  await page.getByLabel("평가환율 (원/1단위)").fill("2");
  await page.getByLabel("평가환율 출처").fill("합성");
  await page.getByRole("button", { name: "평가환율 확정" }).click();
  await expect(page.getByRole("status").filter({ hasText: "평가환율 저장 완료" })).toBeVisible();
  await page.getByRole("link", { name: "배당 대조" }).click();
  await expect(article).toContainText("원화 차이 −₩2");
  await page.getByRole("link", { name: "외화 원장으로" }).click();
  await page.getByRole("link", { name: "종목 체결" }).click();
  await page.getByLabel("투자 계정").selectOption(String(bank));
  await page.getByLabel("종목 코드").fill("US");
  await page.getByLabel("명세 통화").selectOption("USD");
  await page.getByLabel("체결 시각").fill("2026-02-01T09:00");
  await page.getByLabel("현금 결제일").fill(day);
  await page.getByLabel("수량").fill("2");
  await page.getByLabel("단가").fill("9");
  await page.getByLabel("수수료").fill("200");
  await expect(page.getByLabel("출금 분개")).toContainText("달러매수정산");
  await page.getByLabel("출금 분개").selectOption({ index: 1 });
  await page.getByRole("button", { name: "체결 저장" }).click();
  await expect(article).toContainText("달러매수정산 −₩27,000");
  await expect(article).toContainText("잔여 원가 20 · 평단 10");
  expect(await (await request.get(base + "/transactions")).json()).toEqual(before);
});
