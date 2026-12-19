import { emptyLedgerTest as test } from "./withLedger";
import { expect } from "./test";

test("지난 급여를 저장한 뒤 배분표를 열면 귀속월과 다른 실제 입금월이 보인다", async ({ page, request, ledgerApi }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const [type, name] of [["asset", "입금통장"], ["income", "근로소득"]]) {
    const res = await request.post(ledgerApi + "/accounts", { data: { type, name } });
    expect(res.status()).toBe(201);
  }
  await page.goto("/");
  await page.getByRole("button", { name: "거래 입력", exact: true }).click();
  await page.getByLabel("날짜", { exact: true }).fill("2024-03-04");
  await page.getByLabel("아이템 (선택)", { exact: true }).fill("2월 급여");
  await page.getByLabel("금액", { exact: true }).fill("3000000");
  for (const [side, name] of [["차변", "입금통장"], ["대변", "근로소득"]]) {
    const group = page.getByRole("group", { name: side + " 계정", exact: true });
    await group.getByLabel(side + " 계정 검색").fill(name);
    await group.getByRole("radio", { name: new RegExp(name + "$") }).check();
  }
  const saved = page.waitForResponse(r => r.url().endsWith("/api/transactions") && r.request().method() === "POST");
  await page.getByRole("button", { name: "저장 (Enter)", exact: true }).click();
  expect((await saved).ok()).toBeTruthy();
  await page.getByRole("button", { name: "거래 내역", exact: true }).click();
  await page.getByLabel("시작일", { exact: true }).fill("2024-03-01");
  await page.getByLabel("종료일", { exact: true }).fill("2024-03-31");
  await page.getByRole("button", { name: "조회", exact: true }).click();
  await page.getByRole("link", { name: "급여 연결" }).click();
  await page.getByLabel("귀속월", { exact: true }).fill("2024-02");
  await page.getByLabel("항목명 1").fill("기본급");
  await page.getByLabel("금액 1").fill("3200000");
  await page.getByRole("button", { name: "공제 추가" }).click();
  await page.getByLabel("항목명 2").fill("세금");
  const deduction = page.getByLabel("금액 2");
  await deduction.fill("0");
  await page.getByRole("button", { name: "명세 저장" }).click();
  await expect(deduction).toBeFocused();
  await deduction.fill("200000");
  await page.getByRole("button", { name: "명세 저장" }).click();
  await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
  const table = page.getByRole("table", { name: "월별 입금 실적" });
  await expect(table).toContainText("₩3,000,000");
  await expect(table.getByRole("cell", { name: "₩3,000,000" })).toBeInViewport({ ratio: 1 });
  await expect(table.getByRole("columnheader", { name: "전월 대비" })).toBeInViewport({ ratio: 1 });
  await expect(page.getByText(/구성 순액 ₩3,000,000 · 구성 차이 ₩0/)).toBeVisible();
  await page.screenshot({ path: test.info().outputPath("38-salary.png"), fullPage: true });
  await page.getByRole("link", { name: "월 배분표", exact: true }).click();
  await expect(page.getByRole("button", { name: "통계", exact: true })).toHaveAttribute("aria-current", "page");
  const actual = page.getByText("실수령 급여", { exact: true }).locator("..");
  await expect(page.getByLabel("배분 월")).toHaveValue("2024-03");
  await expect(actual).toContainText("₩3,000,000");

  await page.getByRole("button", { name: "거래 내역", exact: true }).click();
  await page.getByRole("link", { name: "월별 급여표" }).click();
  await page.reload();
  await expect(table).toContainText("2024-02");
  await page.getByRole("combobox", { name: "집계 기준" }).selectOption("deposit_month");
  await expect(table).toContainText("2024-03");
  await page.getByRole("link", { name: "2024-03 입금 배분 보기" }).click();
  await expect(page.getByLabel("배분 월")).toHaveValue("2024-03");
  await expect(actual).toContainText("₩3,000,000");
});
