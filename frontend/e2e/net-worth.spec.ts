import { expect, test } from "./test";
import { withLedger } from "./withLedger";

test("월말 부분합과 평가 누락을 표시하고 정정한 평가의 증감 근거로 이동한다", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("worth.db"), "empty", async base => {
    const post = async (path: string, data: object) => {
      const r = await request.post(base + path, { data });
      expect(r.ok(), await r.text()).toBeTruthy();
      return r.json();
    };
    const account = async (name: string, type: string) => (await post("/accounts", { name, type })).id;
    const fund = await account("증권", "asset"), bank = await account("통장", "asset");
    const loan = await account("대출", "liability"), income = await account("급여", "income");
    const transfer = (date: string, debit: number, credit: number, n: number) => post("/transactions", {
      date, description: "월말 검산 " + n, postings: [{ account_id: debit, amount: n }, { account_id: credit, amount: -n }],
    });
    await transfer("2025-12-01", bank, loan, 50);
    await transfer("2025-12-02", bank, income, 100);
    await transfer("2025-12-03", fund, bank, 40);
    await transfer("2026-01-03", bank, income, 10);
    await transfer("2026-01-04", loan, bank, 20);
    await post("/valuations", { account_id: fund, month: "2025-12", version: 0, amount: "40" });
    const writes: string[] = [];
    page.on("request", r => { if (r.url().endsWith("/materialize")) writes.push(r.url()); });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.getByRole("link", { name: "월말 순자산 비교" }).click({ timeout: 10000 });
    await page.getByLabel("기준월").fill("2025-12");
    await page.getByLabel("비교월").fill("2026-01");
    await page.getByRole("button", { name: "두 달 비교" }).click();
    const closing = page.locator("section").filter({ has: page.getByRole("heading", { name: "2026-01-31 마감" }) });
    await expect(closing.getByText("순자산 부분합", { exact: true }).locator("..")).toContainText("₩70");
    await page.getByRole("link", { name: "평가 입력" }).click();
    await page.getByLabel("월말 평가액 (원)").fill("45");
    await page.getByRole("button", { name: "평가액 저장" }).click();
    await expect(page.getByText("총성과", { exact: true }).locator("..")).toContainText("₩5");
    await page.goBack();
    await page.reload();
    const metric = (label: string) => page.getByText(label, { exact: true }).locator("..");
    await expect(metric("순자산 증감")).toContainText("+₩15");
    await expect(metric("평가 변동")).toContainText("+₩5");
    await expect(metric("기타 차이")).toContainText("₩0");
    await expect(page.getByText("₩115", { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.getByRole("link", { name: /^급여/ }).click();
    await expect(page.getByRole("row").filter({ hasText: "월말 검산 10" })).toBeVisible();
    await expect(page.getByRole("row").filter({ hasText: "월말 검산 100" })).toHaveCount(0);
    await post("/valuations", { account_id: fund, month: "2026-01", version: 1, amount: "45", income_confirmed: false });
    await page.goto("/net-worth?start=2025-12&end=2026-01");
    await expect(page.getByText(/수익과 비용을 구분 중인 달/)).toBeVisible();
    await expect(metric("순자산 증감")).toContainText("+₩15");
    await expect(metric("순수입")).toContainText("계산 보류");
    await expect(metric("평가 변동")).toContainText("계산 보류");
    expect(writes).toEqual([]);
  });
});
