import { expect, test } from "./test";
import { withLedger } from "./withLedger";

test("연초·연말 납입과 월납입을 비교해도 실제 거래와 시나리오는 그대로다", async ({ page }, info) => {
  await withLedger(page, info.outputPath("compound.db"), "empty", async () => {
    await page.setViewportSize({ width: 390, height: 844 });
    const writes: string[] = [];
    page.on("request", req => {
      if (req.method() === "POST" && !req.url().endsWith("/api/compound-preview")) writes.push(req.url());
    });
    await page.goto("/scenarios");
    await expect(page.getByRole("link", { name: "장기 복리 비교" })).toBeVisible();
    await page.getByRole("link", { name: "장기 복리 비교" }).click();
    const compare = page.getByRole("button", { name: "비교하기" });
    await compare.click();
    const result = page.getByRole("table", { name: "연도별 비교" });
    await expect(result.getByRole("row").last()).toHaveText("2년₩200₩231+₩31₩200₩210+₩10");
    const plan = page.getByRole("group", { name: "가정 A" });
    await plan.getByLabel("자산 1 비중").fill("49");
    await expect(result).toBeHidden();
    await compare.click();
    await expect(page.getByRole("alert")).toContainText("100%");
    await plan.getByLabel("자산 1 비중").fill("50");
    await plan.getByLabel("매년 초 재조정").uncheck();
    await compare.click();
    await expect(result).toContainText("₩232");
    await plan.getByLabel("납입 주기").selectOption("month");
    await compare.click();
    await expect(result).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.reload();
    await compare.click();
    await expect(result).toContainText("₩231");
    expect(writes).toEqual([]);
  });
});
