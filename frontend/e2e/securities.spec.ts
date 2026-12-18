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
