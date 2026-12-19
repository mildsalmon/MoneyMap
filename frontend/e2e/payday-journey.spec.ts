import { emptyLedgerTest as test } from "./withLedger";
import { blockExternalStyles, expect } from "./test";

test("납부한 카드 고정비는 소비에 한 번, 아직 안 나간 금액만 통장 전망에 남는다", async ({ page, ledgerApi, request }) => {
  const failures: string[] = [];
  page.on("pageerror", e => failures.push(e.message));
  const ids: Record<string, number> = {};
  for (const [type, name] of [["asset", "생활비 통장"], ["liability", "생활 카드"], ["expense", "통신비"]]) {
    const account = await request.post(ledgerApi + "/accounts", { data: { name, type } });
    expect(account.ok()).toBeTruthy();
    ids[type] = (await account.json()).id;
  }
  for (const [date, description, from, to, amount] of [
    ["2025-03-09", "카드 승인", ids.liability, ids.expense, 30000],
    ["2025-03-20", "카드 대금", ids.asset, ids.liability, 20000],
  ] as const) {
    const charge = await request.post(ledgerApi + "/transactions", { data: {
      date, description, postings: [{ account_id: from, amount: -amount }, { account_id: to, amount }],
    }});
    expect(charge.ok()).toBeTruthy();
  }
  const button = (name: string) => page.getByRole("button", { name, exact: true });
  const link = (name: string) => page.getByRole("link", { name, exact: true });
  const combo = (name: string) => page.getByRole("combobox", { name, exact: true });
  const label = (name: string) => page.getByLabel(name, { exact: true });
  await page.goto("/");
  await button("할부 관리").click();
  await link("월별 납부 일정").click();
  await expect(label("조회 월")).toBeVisible();
  await button("반복 규칙").click();
  await link("월별 납부 일정").click();
  await label("조회 월").fill("2025-03");
  await label("제목").fill("휴대폰 요금");
  await label("예정 금액").fill("30000");
  await label("마감일").fill("2025-03-10");
  await label("결제일 (선택)").fill("2025-03-20");
  const funding = combo("출금 계정 (선택)");
  await funding.selectOption({ label: "자산 > 생활비 통장" });
  await button("일정 저장").click();
  const bill = page.getByRole("article").filter({ has: button("휴대폰 요금") });
  await expect(bill).toContainText("미결제 ₩30,000");
  await page.reload();
  await expect(label("조회 월")).toHaveValue("2025-03");
  await button("휴대폰 요금").click();
  await label("연체 기준일").fill("2025-03-11");
  await expect(bill).toContainText("연체");
  await expect(funding).toHaveValue(String(ids.asset));
  const selectPosting = async (date: string, description: string) => {
    await label("거래일").fill(date);
    const picker = combo("출금 분개");
    const item = picker.locator("option").filter({ hasText: description });
    await picker.selectOption({ label: await item.innerText() });
  };
  await selectPosting("2025-03-09", "카드 승인");
  await label("배분 금액").fill("30001");
  await button("거래 연결").click();
  await expect(page.getByRole("status")).toContainText("초과");
  await expect(bill).toContainText("미납 ₩30,000");
  await label("배분 금액").fill("30000");
  await button("거래 연결").click();
  await expect(bill).toContainText("미납 ₩0");
  await expect(bill).toContainText("미결제 ₩30,000");
  await combo("단계").selectOption("settlement");
  await selectPosting("2025-03-20", "카드 대금");
  await label("배분 금액").fill("20000");
  await button("거래 연결").click();
  await expect(bill).toContainText("미결제 ₩10,000");
  await page.screenshot({ path: test.info().outputPath("39-schedule.png"), fullPage: true });
  await page.reload();
  await expect(bill).toContainText("미결제 ₩10,000");

  await button("통계").click();
  await link("월 배분표").click();
  await label("배분 월").fill("2025-03");
  const spend = page.locator('[data-purpose="spending"]');
  await expect(spend).toContainText("실제 ₩30,000");
  for (const amount of ["50000", "60000"]) {
    await spend.getByRole("button", { name: "목표 설정" }).click();
    await spend.getByLabel("목표 금액").fill(amount);
    await button("저장").click();
    await expect(page.getByText("목표를 저장했습니다.")).toBeVisible();
    await expect(spend).toContainText(Number(amount).toLocaleString("ko-KR"));
  }
  await page.reload();
  await expect(spend).toContainText("₩60,000");
  await expect(spend).toContainText("예정 ₩0");
  await expect(page.getByText("미배분액").locator("..")).toContainText("−₩30,000");
  await page.screenshot({ path: test.info().outputPath("40-goals.png"), fullPage: true });
  await spend.getByRole("link", { name: "예정 ₩0" }).click();
  await expect(bill).toContainText("미납 ₩0");

  await button("시나리오").click();
  await label("이름").fill("통신비 검산");
  await label("시작 기준일").fill("2025-02-28");
  await button("+ 새 시나리오").click();
  await link("월간 현금표").click();
  await label("조회 월").fill("2025-03");
  await label("마감 기준일").fill("2025-03-11");
  await button("생활비 통장").click();
  const cash = page.getByRole("row", {name: /2025-03-20/});
  await expect(cash).toBeVisible();
  await expect(cash.getByRole("cell").nth(3)).toHaveText("−₩30,000");
  await label("마감 기준일").fill("2025-03-20");
  await expect(cash.getByRole("cell").nth(3)).toHaveText("−₩10,000");
  await expect(cash.getByRole("cell").first()).toHaveText("−₩20,000");
  await cash.scrollIntoViewIfNeeded();
  await page.screenshot({ path: test.info().outputPath("39-cash.png") });
  expect(failures).toEqual([]);
});

test("두 탭에서 납부 통장을 바꿔도 최신 통장과 내 초안을 구별할 수 있다", async ({ page, ledgerApi, request }) => {
  for (const name of ["생활비", "공과금"]) {
    const account = await request.post(ledgerApi + "/accounts", { data: { type: "asset", name } });
    expect(account.ok()).toBeTruthy();
  }
  await page.goto("/rules/commitments?month=2025-03");
  await page.getByLabel("제목").fill("전기료");
  await page.getByLabel("예정 금액").fill("15000");
  await page.getByRole("button", { name: "일정 저장" }).click();
  const bill = page.getByRole("button", { name: "전기료" });
  await expect(bill).toHaveAttribute("aria-pressed", "true");
  const mine = page.getByRole("combobox", { name: "출금 계정" });
  await mine.selectOption({ label: "자산 > 생활비" });

  const other = await page.context().newPage();
  await blockExternalStyles(other);
  await other.goto(page.url());
  await other.getByRole("button", { name: "전기료" }).click();
  await other.getByRole("combobox", { name: "출금 계정" }).selectOption({ label: "자산 > 공과금" });
  await other.getByRole("button", { name: "일정 저장" }).click();
  await expect(other.getByText("저장했습니다.", { exact: true })).toBeVisible();
  await other.close();

  await page.getByRole("button", { name: "일정 저장" }).click();
  await expect(page.getByRole("alert")).toContainText("출금 계정 자산 > 공과금");
  await expect(mine.locator("option:checked")).toHaveText("자산 > 생활비");
  await page.getByRole("button", { name: "최신 버전에 초안 저장" }).click();
  await expect(page.getByText("저장했습니다.", { exact: true })).toBeVisible();
  await page.reload();
  await bill.click();
  await expect(mine.locator("option:checked")).toHaveText("자산 > 생활비");
});
