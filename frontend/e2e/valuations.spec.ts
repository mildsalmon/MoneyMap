import { expect, test } from "./test";
import { withLedger } from "./withLedger";

test("월말 평가를 정정하고 배당과 순납입 근거를 확인해도 원장에는 쓰지 않는다", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("marks.db"), "empty", async base => {
    const post = async (path: string, data: object) => {
      const r = await request.post(base + path, { data });
      expect(r.ok(), await r.text()).toBeTruthy();
      return r.json();
    };
    const account = async (name: string, type: string) => (await post("/accounts", { name, type })).id;
    const fund = await account("펀드", "asset"), cash = await account("통장", "asset"), dividend = await account("배당", "income");
    const transfer = (description: string, debit: number, credit: number, n: number) => post("/transactions", {
      date: "2026-01-05", description, postings: [{ account_id: debit, amount: n }, { account_id: credit, amount: -n }],
    });
    await transfer("외부 납입", fund, cash, 25);
    await transfer("배당 입금", fund, dividend, 3);
    await transfer("일부 인출", cash, fund, 5);
    await post("/valuations", { account_id: fund, month: "2025-12", version: 0, amount: "100" });
    const ledger = async () => (await request.get(base + "/transactions")).json();
    const before = await ledger();
    const writes: string[] = [];
    page.on("request", r => { if (r.url().endsWith("/materialize")) writes.push(r.url()); });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto("/");
    await page.getByRole("link", { name: "투자 계정 평가" }).click();
    await page.getByLabel("평가월").fill("2026-01");
    await page.getByRole("combobox", { name: "투자 계정", exact: true }).selectOption(String(fund));
    const amount = page.getByLabel("월말 평가액 (원)");
    await amount.fill("130");
    await page.getByRole("button", { name: "평가액 저장" }).click();
    await expect(page.getByText("평가손익", { exact: true }).locator("..")).toContainText("₩7");
    await expect(page.getByText("순납입", { exact: true }).locator("..")).toContainText("₩20");
    await amount.fill("128");
    await page.getByRole("button", { name: "평가액 저장" }).click();
    await expect(page.getByText("총성과", { exact: true }).locator("..")).toContainText("₩8");
    await page.reload();
    await expect(amount).toHaveValue("128");
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    await page.getByRole("link", { name: /배당 입금/ }).click();
    await expect(page.getByRole("row").filter({ hasText: "배당 입금" })).toBeVisible();
    expect(await ledger()).toEqual(before);
    expect(writes).toEqual([]);
  });
});

test("연결한 매도 입금에서 원가를 빼고 불일치하는 체결은 보류한다", async ({ page, request }, info) => {
  await withLedger(page, info.outputPath("sold.db"), "empty", async base => {
    const post = async (path: string, data: object) => {
      const r = await request.post(base + path, { data });
      expect(r.ok(), await r.text()).toBeTruthy();
      return r.json();
    };
    const fund = (await post("/accounts", { name: "주식", type: "asset" })).id;
    const income = (await post("/accounts", { name: "수입", type: "income" })).id;
    const tx = await post("/transactions", { date: "2026-02-02", description: "매도",
      postings: [{ account_id: fund, amount: 15 }, { account_id: income, amount: -15 }] });
    const detail = await (await request.get(base + "/transactions/" + tx.id)).json();
    const fill = { account_id: fund, symbol: "ABC", currency: "KRW", fee: "0", sequence: 1, version: 0 };
    await post("/fx/fills", { ...fill, side: "buy", executed_at: "2026-01-02T10:00", quantity: "5", price: "2", request_id: crypto.randomUUID() });
    const sale = { ...fill, side: "sell", executed_at: "2026-02-02T10:00", quantity: "1", price: "15",
      link: { transaction_id: tx.id, transaction_version: detail.version, posting_id: detail.postings[0].posting_id } };
    const saved = await post("/fx/fills", { ...sale, request_id: crypto.randomUUID() });
    await post("/valuations", { account_id: fund, month: "2026-01", version: 0, amount: "10" });
    await post("/valuations", { account_id: fund, month: "2026-02", version: 0, amount: "23" });
    await page.goto("/valuations?month=2026-02&account_id=" + fund);
    await expect(page.getByText("확정 순수익", { exact: true }).locator("..")).toContainText("₩13");
    await expect(page.getByText("평가손익", { exact: true }).locator("..")).toContainText("₩0");
    await post("/fx/fills", { ...sale, ...saved, price: "14", request_id: crypto.randomUUID() });
    await page.reload();
    await expect(page.getByRole("alert")).toContainText("체결");
    await expect(page.getByText("평가손익", { exact: true }).locator("..")).toContainText("계산 보류");
    await page.goto("/net-worth?start=2026-01&end=2026-02");
    await expect(page.getByRole("alert")).toContainText("체결");
  });
});
