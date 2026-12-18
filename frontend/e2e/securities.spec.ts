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
