import { randomUUID } from "node:crypto";
import { expect, type APIRequestContext, type Page } from "./test";
import { emptyLedgerTest as test } from "./withLedger";

test.use({ locale: "ko-KR" });

function book(request: APIRequestContext, api: string) {
  const post = async (path: string, data: object) => {
    const response = await request.post(api + path, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  };
  const account = async (name: string, type: string, parent_id?: number) =>
    (await post("/accounts", { name, type, parent_id })).id;
  const txn = async (date: string, description: string, ...legs: [number, number, number?][]) =>
    (
      await post("/transactions", {
        date,
        description,
        postings: legs.map(([account_id, amount, category_id]) => ({ account_id, amount, category_id })),
      })
    ).id;
  return { post, account, txn };
}

const button = (page: Page, name: string) => page.getByRole("button", { name, exact: true });

test("목돈 프로젝트에서 한 번 출금한 금액을 두 단계에 나누고 한도와 소명을 확인한다", async ({
  page,
  request,
  ledgerApi,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const { account, txn } = book(request, ledgerApi);
  const bank = await account("이사통장", "asset");
  const cost = await account("이사비", "expense");
  await txn("2024-04-10", "포장이사 선금과 잔금", [bank, -85000], [cost, 85000]);
  await page.goto("/");
  await button(page, "거래 내역").click();
  await page.getByRole("link", { name: "목돈 프로젝트" }).click();
  const save = button(page, "프로젝트 저장");
  await expect(save).toBeDisabled();
  await page.getByLabel("프로젝트 이름").fill("4월 이사");
  await button(page, "조달원 추가").click();
  await page.getByLabel("조달원 이름").fill("예금");
  await page.getByLabel("한도 (원)").fill("100000");
  await button(page, "단계 추가").click();
  for (const [i, title, amount] of [
    [0, "선금", "25000"],
    [1, "잔금", "80000"],
  ] as const) {
    await page.getByLabel("단계 이름").nth(i).fill(title);
    await page
      .getByLabel("마감일")
      .nth(i)
      .fill("2024-04-1" + i);
    await page.getByLabel("필요액 (원)").nth(i).fill(amount);
    await page.getByLabel("예금 배정액").nth(i).fill(amount);
  }
  await save.click();
  await expect(page.getByRole("alert")).toContainText("조달 한도를 넘었습니다");
  await page.getByLabel("예금 배정액").last().fill("75000");
  await save.click();
  await expect(page.getByText("계획 부족 5,000원")).toBeVisible();
  await button(page, "실제").click();
  for (const [i, amount] of ["25000", "60001"].entries()) {
    await button(page, "지급 추가").nth(i).click();
    await page.getByLabel("출금 분개").nth(i).selectOption({ index: 1 });
    await page.getByLabel("지급액 (원)").nth(i).fill(amount);
  }
  await save.click();
  await expect(page.getByRole("alert")).toContainText("출금 분개 금액을 넘었습니다");
  await page.getByLabel("지급액 (원)").last().fill("60000");
  await save.click();
  await expect(page.getByText("남은 지급액 20,000원")).toBeVisible();
  await button(page, "소명").click();
  await page.getByLabel("자금 출처").first().fill("예금");
  await page.getByLabel("사용 용도").first().fill("예약");
  await page.getByLabel("증빙 참조").first().fill("MOVE-04");
  await save.click();
  await expect(page.getByText("소명 누락 0건")).toBeVisible();
  await page.reload();
  await button(page, "소명").click();
  await expect(page.getByLabel("증빙 참조").first()).toHaveValue("MOVE-04");
  await expect(page.getByText("소명 누락 1건")).toBeVisible();
  await expect(page.getByText("실제 지급 60,000원")).toBeVisible();
  await page.getByRole("link", { name: "원거래 날짜 보기" }).last().click();
  await expect(page.locator("tbody tr")).toHaveCount(1);
  await expect(page.locator("tbody")).toContainText("85,000");
  await button(page, "수정").click();
  await page.getByLabel("금액", { exact: true }).fill("84000");
  await button(page, "변경사항 저장").click();
  await expect(page.locator("tbody")).toContainText("84,000");
  await page.getByRole("link", { name: "목돈 프로젝트" }).click();
  await expect(page.getByText("원거래 재확인 1건 · 지급액에서 제외")).toHaveCount(2);
  await expect(page.getByText("실제 지급 0원")).toHaveCount(2);
});

test.describe("휴대폰", () => {
  test.use({ viewport: { width: 390, height: 844 }, hasTouch: true, isMobile: true });
  test("다른 거래의 결제수단과 비용 추천을 조합해 저장하고 달력과 검토표에서 환불 후 순액을 맞춘다", async ({
    page,
    request,
    ledgerApi,
  }) => {
    const { account, txn, post } = book(request, ledgerApi);
    const parent = await account("생활비", "expense");
    const meal = await account("식비", "expense", parent);
    const bookCost = await account("도서비", "expense", parent);
    const cash = await account("생활비 통장", "asset");
    const card = await account("생활비 카드", "liability");
    const category = await post("/living-categories", { name: "외식" });
    await txn("2024-01-05", "복합매장", [meal, 4500, category.id], [cash, -4500]);
    await txn("2024-01-08", "복합매장", [bookCost, 7600], [card, -7600]);
    await txn("2024-02-29", "부분 환불", [card, 1300], [meal, -1300]);
    await page.goto("/");
    await button(page, "거래 입력").tap();
    await page.getByLabel("날짜", { exact: true }).fill("2024-02-28");
    const item = page.getByLabel("아이템 (선택)", { exact: true });
    await item.fill("복합매장");
    const hints = page.getByRole("region", { name: "최근 거래 추천" });
    await expect(hints.getByRole("button", { name: /외식/ })).toBeVisible();
    await page.getByLabel("날짜", { exact: true }).fill("2023-12-28");
    await expect(hints).toBeHidden();
    await page.getByLabel("날짜", { exact: true }).fill("2024-02-28");
    await page.getByLabel("금액", { exact: true }).fill("8800");
    await hints.getByRole("button", { name: /외식/ }).tap();
    await hints.getByRole("button", { name: /생활비 카드/ }).tap();
    await expect(page.getByLabel("차변 생활 분류")).toHaveValue(String(category.id));
    await expect(page.getByLabel("금액", { exact: true })).toHaveValue("8,800");
    await page.getByLabel("금액", { exact: true }).fill("0");
    await expect(button(page, "저장 (Enter)")).toBeDisabled();
    await page.getByLabel("금액", { exact: true }).fill("8800");
    await button(page, "저장 (Enter)").tap();
    await expect(page.getByText(/복합매장 .*8,800 저장됨/)).toBeVisible();
    await page.reload();
    await button(page, "자금 흐름").tap();
    await page.getByLabel("조회 연도").selectOption("2024");
    await page.getByLabel("조회 월").selectOption("02");
    await expect(page.getByRole("region", { name: "기간 합계" })).toContainText("순지출₩7,500");
    await button(page, "분류별 추이").tap();
    await page.getByLabel("세부 분류").selectOption(String(parent));
    await button(page, "2024-02 지출 달력").tap();
    const calendar = page.getByRole("region", { name: "2024-02 지출 달력" });
    await calendar.getByLabel("주 시작 요일").selectOption("mon");
    await expect(calendar).toContainText("일별 합계 ₩7,500 · 월간 표 ₩7,500 · 일치");
    await expect(calendar.getByRole("link", { name: /2024-02-29/ })).toHaveAccessibleName(/−₩1,300/);
    for (const name of [/2024-02-28/, /2024-02-29/]) {
      const amount = calendar.getByRole("link", { name }).locator(".day-amount");
      expect(
        await amount.evaluate((el) => el.getBoundingClientRect().height / parseFloat(getComputedStyle(el).lineHeight)),
      ).toBeLessThan(1.5);
    }
    await expect(calendar.getByRole("link", { name: /2024-02-29/ }).locator(".day-amount")).toHaveText("−1,300", {
      useInnerText: true,
    });
    await page.setViewportSize({ width: 320, height: 740 });
    expect(await calendar.evaluate((el) => el.scrollWidth - el.clientWidth)).toBe(0);
    await page.setViewportSize({ width: 1440, height: 1000 });
    await expect(calendar.getByRole("link", { name: /2024-02-29/ }).locator(".day-amount")).toHaveText("−₩1,300", {
      useInnerText: true,
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await calendar.getByRole("link", { name: /2024-02-28/ }).tap();
    await expect(page.locator("tbody")).toContainText("복합매장");
    await expect(page.locator("tbody")).toContainText("생활비 카드");
    await expect(page.locator(".history-amount")).toContainText("₩8,800");
    await button(page, "통계").tap();
    await page.getByRole("link", { name: "지출 검토" }).tap();
    await expect(page.getByRole("heading", { name: "지출 검토" })).toBeVisible();
    await page.getByLabel("시작일").fill("2024-02-01");
    await page.getByLabel("종료일").fill("2024-02-29");
    await button(page, "조회").tap();
    await expect(page.getByText("합계 7,500원", { exact: true })).toBeVisible();
    await expect(page.getByText("외식 · 결제 계정 생활비 카드")).toBeVisible();
    await page.getByLabel("식비 판정").selectOption("candidate");
    await button(page, "식비 저장").tap();
    await expect(page.getByText("후보 8,800원", { exact: true })).toBeVisible();
    await page.getByLabel("환불 원거래 검색").fill("2024-02-28");
    await page.getByLabel("환불 원분개").selectOption({ index: 1 });
    await button(page, "환불 연결 저장").tap();
    await expect(page.getByText("후보 7,500원", { exact: true })).toBeVisible();
    await page.reload();
    await expect(page.getByText("후보 7,500원", { exact: true })).toBeVisible();
    await expect(page.getByText("미확인 0원", { exact: true })).toBeVisible();
  });
});

test("지출 검토의 거래일 분류와 결제일 비례 배분을 원 단위로 검산하고 저장한 배분을 정정한다", async ({
  page,
  request,
  ledgerApi,
}) => {
  await page.setViewportSize({ width: 1440, height: 1000 });
  const { account, txn, post } = book(request, ledgerApi);
  const card = await account("장보기 카드", "liability");
  const cash = await account("결제통장", "asset");
  const groceries = await account("장보기", "expense");
  const freight = await account("배송료", "expense");
  const order = await txn("2024-04-30", "식품 주문", [groceries, 7500], [freight, 2500], [card, -10000]);
  const payment = await txn("2024-05-10", "부분 결제", [card, 5001], [cash, -5001]);
  let bill = await post("/commitments", {
    version: 0,
    request_id: randomUUID(),
    title: "식품 대금",
    amount: "10000",
    due_date: "2024-04-30",
    settlement_date: "2024-05-10",
  });
  for (const [stage, id, amount] of [
    ["payment", order, "10000"],
    ["settlement", payment, "5001"],
  ]) {
    const response = await request.get(ledgerApi + "/commitments?month=2024-04&as_of=2024-05-11&transaction_id=" + id);
    const [leg] = (await response.json()).postings;
    bill = await post("/commitments", {
      ...bill,
      request_id: randomUUID(),
      stage,
      transaction_id: id,
      transaction_version: leg.transaction_version,
      posting_id: leg.posting_id,
      allocated_amount: amount,
    });
  }
  await page.goto("/");
  await button(page, "통계").click();
  await page.getByRole("link", { name: "지출 검토" }).click();
  await expect(page.getByRole("heading", { name: "지출 검토" })).toBeVisible();
  const query = button(page, "조회");
  await page.getByLabel("시작일").fill("2024-05-01");
  await page.getByLabel("종료일").fill("2024-05-31");
  await query.click();
  await expect(page.getByRole("heading", { name: "2024-05-01 ~ 2024-05-31 · 거래일" })).toBeVisible();
  await expect(page.getByText("해당 기준으로 합산한 지출이 없습니다.")).toBeVisible();
  await page.getByLabel("시작일").fill("2024-04-01");
  await query.click();
  await expect(page.getByText("합계 10,000원", { exact: true })).toBeVisible();
  await page.getByLabel("장보기 판정").selectOption("candidate");
  await page.getByLabel("장보기 사유").fill("카드 매출전표 대조");
  await button(page, "장보기 저장").click();
  await expect(page.getByText("후보 7,500원", { exact: true })).toBeVisible();
  await page.getByLabel("날짜 기준").selectOption("settlement");
  await query.click();
  await expect(page.getByText("미배분 5,001원", { exact: true })).toBeVisible();
  const save = button(page, "배분 저장");
  await page.getByLabel("장보기 배분액").fill("5002");
  await save.click();
  await expect(page.getByRole("alert")).toContainText("결제액 초과");
  await page.getByLabel("배분 방식").selectOption("proportional");
  await save.click();
  await expect(page.getByText("후보 3,751원", { exact: true })).toBeVisible();
  await expect(page.getByText("미확인 1,250원", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByLabel("장보기 배분액")).toHaveValue("3751");
  await page.getByLabel("장보기 배분액").fill("3501");
  await page.getByLabel("배송료 배분액").fill("1500");
  await save.click();
  await expect(page.getByText("후보 3,501원", { exact: true })).toBeVisible();
  await page.reload();
  await expect(page.getByText("합계 5,001원", { exact: true })).toBeVisible();
  await expect(page.getByText("미배분 0원", { exact: true })).toBeVisible();
  await expect(page.getByText("미확인 1,500원", { exact: true })).toBeVisible();
  await page.getByText(/분류 선택 · 전체/).click();
  await page.getByRole("checkbox", { name: "계정 · 장보기" }).check();
  await query.click();
  await expect(page.getByText("합계 3,501원", { exact: true })).toBeVisible();
  await page.getByRole("link", { name: /결제일 2024-05-10/ }).click();
  await expect(page.locator("tbody")).toContainText("부분 결제");
  await expect(page.locator("tbody")).toContainText("5,001");
});
