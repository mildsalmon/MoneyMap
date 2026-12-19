import { emptyLedgerTest as test } from "./withLedger";
import { expect, type APIRequestContext } from "./test";

async function accounts(request: APIRequestContext, api: string, entries: string[][]) {
  const ids: number[] = [];
  for (const [type, name] of entries) {
    const response = await request.post(api + "/accounts", { data: { name, type } });
    expect(response.ok()).toBeTruthy();
    ids.push((await response.json()).id);
  }
  return ids;
}

test("빈 장부에서 월급을 검색하고 급여 안내를 연다", async ({ page, ledgerApi }) => {
  await page.goto("/");
  await page.getByRole("link", { name: "전체 기능", exact: true }).first().click();
  const search = page.getByRole("searchbox", { name: "기능 검색" });
  await expect(page.locator(".task-list article")).toHaveCount(28);
  await search.fill("월 급");
  await page.getByRole("link", { name: "월급이 들어왔어요" }).click();
  await expect(page).toHaveURL(/\/transactions\/salaries$/);
  await expect(page.getByRole("region", { name: "사용 방법" })).toContainText("실수령액");
  await page.goBack();
  await expect(search).toHaveValue("월 급");
});

test("즐겨찾기는 새로고침과 홈 이동 후에도 유지되고 해제할 수 있다", async ({ page, ledgerApi }) => {
  await page.addInitScript(() => {
    if (!localStorage.getItem("moneymap.favorites")) localStorage.setItem("moneymap.favorites", "{");
  });
  await page.goto("/tasks");
  await page.getByRole("button", { name: "복리 비교 즐겨찾기" }).click();
  await page.reload();
  await page.getByRole("button", { name: "즐겨찾기만 보기" }).click();
  await expect(page.locator(".task-list article")).toHaveCount(1);
  await page.getByRole("button", { name: "대시보드" }).click();
  await page.getByRole("link", { name: "복리 비교", exact: true }).click();
  await expect(page.getByRole("heading", { name: "장기 복리 비교" })).toBeVisible();
  await page.goto("/tasks");
  await page.getByRole("button", { name: "복리 비교 즐겨찾기" }).click();
  await expect(page.getByRole("button", { name: "복리 비교 즐겨찾기" })).toHaveAttribute("aria-pressed", "false");
});

test("휴대폰에서 16개 도구와 예시, 다음 행동을 찾아간다", async ({ page, ledgerApi }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  const failed: string[] = [];
  page.on("pageerror", error => failed.push(error.message));
  page.on("response", r => { if (r.status() >= 400 && r.url().includes("/api/")) failed.push(r.url()); });
  for (const [label, heading] of [
    ["지출 달력", "지출 달력"], ["월별 급여표", "월별 급여표"], ["월별 납부 일정", "월별 납부 일정"],
    ["월 배분표", "월 배분표"], ["대출 계약", "대출 계약"], ["월간 현금표", "월간 현금표"],
    ["추가 상환", "월간 현금표"], ["투자 계정 평가", "투자 계정 평가"], ["월말 순자산 비교", "월말 순자산 비교"],
    ["목돈 프로젝트", "목돈 프로젝트"], ["거래 입력", "거래 입력"], ["지출 검토", "지출 검토"],
    ["배당 대조", "배당 대조"], ["종목 체결", "종목 체결"], ["종목 평가", "월말 종목 평가"], ["복리 비교", "장기 복리 비교"],
  ]) {
    await test.step(label, async () => {
      await page.goto("/tasks");
      await page.locator(".task-list a").filter({ hasText: label }).click();
      await expect(page.getByRole("heading", { level: 1, name: heading, exact: true })).toBeVisible();
      const guide = page.getByRole("region", { name: "사용 방법" });
      await expect(guide).toContainText("예시");
      await expect(guide.getByRole("link")).toBeVisible();
      await expect(page.locator("main")).toBeVisible();
      expect(await page.locator("main").evaluate(el => el.scrollWidth <= el.clientWidth), label).toBe(true);
      expect(failed).toEqual([]);
    });
  }
});

test("홈에서 통신비를 예약하고 첫 기준 미달일과 월말 잔액을 검산한다", async ({ page, ledgerApi, request }, info) => {
  await page.clock.setFixedTime(new Date("2025-03-11T12:00:00+09:00"));
  const ids = await accounts(request, ledgerApi, [["asset", "생활비 통장"], ["income", "월급"], ["asset", "비상금"]]);
  const deposit = await request.post(ledgerApi + "/transactions", { data: {
    date: "2025-03-10", description: "월급 입금", postings: [{ account_id: ids[0], amount: 100000 }, { account_id: ids[1], amount: -100000 }],
  }});
  expect(deposit.ok()).toBeTruthy();
  await page.goto("/");
  await page.getByRole("link", { name: "카드 결제", exact: true }).click();
  await page.getByLabel("제목", { exact: true }).fill("휴대폰 요금");
  await page.getByLabel("예정 금액").fill("30000");
  await page.getByLabel("마감일", { exact: true }).fill("2025-03-20");
  await page.getByLabel("결제일 (선택)").fill("2025-03-20");
  await page.getByLabel("출금 계정 (선택)").selectOption({ label: "자산 > 생활비 통장" });
  await page.getByRole("button", { name: "일정 저장" }).click();
  await expect(page.getByRole("button", { name: "휴대폰 요금" })).toBeVisible();
  await page.getByRole("link", { name: "MoneyMap" }).click();
  const panel = page.getByRole("region", { name: "통장 잔액 전망" });
  await expect(panel).toBeVisible();
  await panel.getByLabel("전망 통장").selectOption({ label: "생활비 통장" });
  await expect(panel).toContainText("₩100,000");
  await expect(panel).toContainText("₩70,000");
  const threshold = panel.getByLabel("최소 잔액");
  await threshold.fill("-1");
  await expect(panel).toContainText("0 이상의 정수");
  await threshold.fill("70000");
  await expect(panel).toContainText("기준 미달 없음");
  await threshold.fill("80000");
  await expect(panel).toContainText("3월 20일");
  await expect(panel).toContainText("₩10,000 부족");
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 1000 });
    expect(await panel.evaluate(el => el.scrollWidth <= el.clientWidth)).toBe(true);
    await page.screenshot({ path: info.outputPath("forecast-" + width + ".png") });
  }
  await panel.getByText("추가 지출 미리 보기").click();
  await panel.getByLabel("지출 예정일").fill("2025-03-15");
  await panel.getByLabel("가정할 금액").fill("25000");
  const preview = panel.getByRole("status");
  await expect(preview).toContainText("3월 15일");
  await expect(preview).toContainText("₩45,000");
  await expect(preview).toContainText("₩35,000 부족");
  await panel.getByLabel("지출 예정일").fill("2025-03-01");
  await expect(preview).toContainText("오늘부터 월말");
  await panel.getByRole("button", { name: "가정 지우기" }).click();
  await expect(preview).not.toContainText("₩45,000");
  const picker = panel.getByLabel("전망 통장");
  await picker.focus();
  await picker.selectOption({ label: "비상금" });
  await expect(threshold).toHaveValue("0");
  await expect(picker).toBeFocused();
  await picker.selectOption({ label: "생활비 통장" });
  await expect(threshold).toHaveValue("80000");
  await panel.getByRole("link", { name: "일별 잔액 보기" }).click();
  await expect(page.locator(".cash-totals article")).toHaveCount(1);
  await expect(page.getByRole("row", { name: /2025-03-20/ })).toContainText("₩70,000");
});

test("지출 달력에서 결제일 검토로, 배분표에서 일정으로 넘어갈 때 선택한 달을 유지한다", async ({ page, ledgerApi, request }) => {
  const ids = await accounts(request, ledgerApi, [["asset", "월급 통장"], ["expense", "식비"], ["expense", "교통비"]]);
  for (const [i, amount] of [[1, 30000], [1, -10000], [2, 5000]]) {
    const result = await request.post(ledgerApi + "/transactions", { data: {
      date: amount < 0 ? "2024-02-29" : "2024-02-23", description: amount < 0 ? "환불" : "외출",
      postings: [{ account_id: ids[0], amount: -amount }, { account_id: ids[i], amount }],
    }});
    expect(result.ok()).toBeTruthy();
  }
  const months: (string | null)[] = [];
  page.on("request", req => {
    const url = new URL(req.url());
    if (url.pathname === "/api/transactions") months.push(url.searchParams.get("month"));
  });
  await page.goto("/money-flow/calendar");
  await page.getByLabel("조회 월").fill("2024-02");
  await expect(page.getByText("일별 합계 ₩25,000 · 월간 표 ₩25,000 · 일치")).toBeVisible();
  expect(months).toContain("2024-02");
  expect(months).not.toContain(null);
  await page.getByRole("combobox", { name: "지출 분류" }).selectOption({ label: "식비" });
  await expect(page.getByText("일별 합계 ₩20,000 · 월간 표 ₩20,000 · 일치")).toBeVisible();
  await page.reload();
  await expect(page.getByText("일별 합계 ₩20,000 · 월간 표 ₩20,000 · 일치")).toBeVisible();
  await page.getByRole("link", { name: "결제일로 비교" }).click();
  await expect(page.getByLabel("날짜 기준")).toHaveValue("settlement");
  await expect(page.locator('input[name="end"]')).toHaveValue("2024-02-29");
  await page.goto("/statistics/allocations?month=2024-02");
  await page.getByRole("link", { name: "납부 일정 확인", exact: true }).click();
  await expect(page.getByLabel("조회 월")).toHaveValue("2024-02");
  await page.getByRole("link", { name: "통장 잔액 보기" }).click();
  await expect(page.getByLabel("조회 월")).toHaveValue("2024-02");
});

test("전체 기능의 끝 슬래시 주소에서 자동 기장을 시작하지 않는다", async ({ page, ledgerApi }) => {
  const writes: string[] = [];
  page.on("request", req => {
    if (req.method() === "POST" && req.url().includes("/api/")) writes.push(req.url());
  });
  await page.goto("/tasks/", { waitUntil: "networkidle" });
  await expect(page.getByRole("searchbox")).toBeVisible();
  expect(writes).toEqual([]);
});

test("실제 장부의 현금표에서 홈으로 돌아간다", async ({ page, ledgerApi }) => {
  await page.goto("/scenarios/1/cash-month");
  await page.getByRole("link", { name: "홈으로 돌아가기" }).click();
  await expect(page).toHaveURL(/\/$/);
});

test("화면 이름과 동의어로 찾은 기능이 같은 페이지를 연다", async ({ page, ledgerApi }) => {
  await page.goto("/tasks");
  for (const [word, path] of [
    ["월별 급여표","/transactions/salaries"], ["월간 현금표","/scenarios/1/cash-month"],
    ["월 배분표","/statistics/allocations"], ["목돈 프로젝트","/transactions/projects"], ["가상자산","/fx/fills"],
  ]) {
    await page.getByRole("searchbox").fill(word);
    await expect(page.locator(".task-list a").first()).toHaveAttribute("href", path);
  }
});

test.describe("해외에서 월이 바뀔 때", () => {
  test.use({ timezoneId: "America/Los_Angeles" });
  test("서울 기준일로 홈의 날짜와 현금표를 맞춘다", async ({ page, ledgerApi, request }) => {
    await page.clock.setFixedTime(new Date("2025-02-28T16:00:00Z"));
    await accounts(request, ledgerApi, [["asset", "통장"]]);
    await page.addInitScript(() => localStorage.setItem("moneymap.opening_skipped", "1"));
    await page.goto("/");
    await expect(page.locator(".dashboard-heading time")).toHaveAttribute("datetime", "2025-03-01");
    await expect(page.getByRole("link", { name: "일별 잔액 보기" })).toHaveAttribute("href", /month=2025-03&as_of_date=2025-03-01/);
  });
});

test("월말 결산 기본 월과 과거 결제일 검토 월을 이어서 사용한다", async ({ page, ledgerApi }) => {
  await page.clock.setFixedTime(new Date("2025-03-11T12:00:00+09:00"));
  await page.goto("/net-worth");
  await page.getByRole("link", { name: "평가액 입력", exact: true }).click();
  await expect(page.getByLabel("평가월")).toHaveValue("2025-02");
  await page.goto("/statistics/expense-review?start=2024-02-01&end=2024-02-29&basis=settlement");
  await page.getByRole("link", { name: "카드값 연결" }).click();
  await expect(page.getByLabel("조회 월")).toHaveValue("2024-02");
});

test("저장한 지출 분류에 거래가 사라져도 다른 분류의 합계를 보여주지 않는다", async ({ page, ledgerApi, request }) => {
  const ids = await accounts(request, ledgerApi, [["asset", "통장"], ["expense", "식비"], ["expense", "교통비"]]);
  const response = await request.post(ledgerApi + "/transactions", { data: {
    date: "2024-02-01", description: "버스", postings: [{ account_id: ids[0], amount: -1500 }, { account_id: ids[2], amount: 1500 }],
  }});
  expect(response.ok()).toBeTruthy();
  await page.goto("/money-flow/calendar?month=2024-02&category=" + ids[1]);
  await expect(page.getByText(/선택한 분류에 지출이 없습니다/)).toBeVisible();
  await expect(page.getByText(/일별 합계/)).toHaveCount(0);
  await page.getByRole("combobox", { name: "지출 분류" }).selectOption("");
  await expect(page.getByText(/일별 합계 ₩1,500/)).toBeVisible();
});

test("휴대폰에서 바로가기와 직접 주소로 연 화면의 메뉴가 온전히 보인다", async ({ page, ledgerApi }) => {
  await page.setViewportSize({ width: 390, height: 844 });
  for (const path of ["/transactions/salaries", "/scenarios/compound", "/"]) {
    await page.goto(path);
    await expect(page.getByRole("navigation", { name: "주 메뉴" }).locator("[aria-current=page]"))
      .toBeInViewport({ ratio: 0.99 });
  }
});
