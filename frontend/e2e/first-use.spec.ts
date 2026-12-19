import { emptyLedgerTest as test } from "./withLedger";
import { expect, type APIRequestContext } from "./test";

async function account(request: APIRequestContext, api: string, type: string, name: string) {
  const response = await request.post(api + "/accounts", { data: { name, type } });
  expect(response.ok()).toBeTruthy();
  return (await response.json()).id;
}

test("급여표에서 여러 통장 중 내 입금을 골라 저장하고 그 명세를 바로 수정한다", async ({ page, request, ledgerApi }) => {
  const bank = await account(request, ledgerApi, "asset", "예금");
  const cash = await account(request, ledgerApi, "asset", "월급통장");
  const source = await account(request, ledgerApi, "income", "급여");
  const deposit = await request.post(ledgerApi + "/transactions", { data: {
    date: "2025-03-25", description: "봄 급여", postings: [
      { account_id: bank, amount: 100 }, { account_id: cash, amount: 2900000 }, { account_id: source, amount: -2900100 },
    ],
  } });
  expect(deposit.ok()).toBeTruthy();
  await page.setViewportSize({ width: 390, height: 844 });
  await page.goto("/transactions/salaries");
  await page.getByRole("button", { name: "월급 등록" }).click({ timeout: 3000 });
  await page.getByLabel("입금한 달").fill("2025-03");
  await page.getByRole("button", { name: /월급통장/ }).click();
  await page.getByRole("button", { name: "입금액으로 채우기" }).click();
  await expect(page.getByLabel("금액 1")).toHaveValue("2900000");
  await page.getByRole("button", { name: "명세 저장" }).click();
  await page.getByRole("button", { name: "명세 수정" }).click();
  await expect(page.getByLabel("금액 1")).toHaveValue("2900000");
  await page.getByLabel("금액 1").fill("3000000");
  await expect(page.getByText("입금액보다 ₩100,000 많아요")).toBeVisible();
  await page.getByRole("button", { name: "공제 추가" }).click();
  await page.getByLabel("항목명 2").fill("건강보험");
  await page.getByLabel("금액 2").fill("100000");
  await expect(page.getByText("입금액과 일치해요")).toBeVisible();
  await page.getByRole("button", { name: "명세 저장" }).click();
  await expect(page.getByText(/공제 · 건강보험/)).toBeVisible();
  await page.reload();
  await page.getByRole("button", { name: "월급 등록" }).click();
  await page.getByLabel("입금한 달").fill("2025-03");
  await expect(page.getByRole("button", { name: /예금/ })).toBeVisible();
  await expect(page.getByRole("button", { name: /월급통장/ })).toHaveCount(0);
});

test("회계 용어 없이 통장 이체와 지출을 기록하고 저장한 날의 내역으로 돌아간다", async ({ page, request, ledgerApi }) => {
  const a = await account(request, ledgerApi, "asset", "생활비");
  const b = await account(request, ledgerApi, "asset", "저축");
  const c = await account(request, ledgerApi, "expense", "간식");
  await page.goto("/");
  await page.getByRole("link", { name: "거래 기록", exact: true }).click();
  await page.getByRole("button", { name: "이체", exact: true }).click({ timeout: 3500 });
  await page.getByLabel("거래 날짜").fill("2025-02-17");
  await page.getByLabel("보낸 통장").selectOption(String(a));
  await page.getByLabel("받은 통장").selectOption(String(a));
  await page.getByLabel("금액 (원)").fill("12000");
  await expect(page.getByRole("button", { name: "이체 저장" })).toBeDisabled();
  await page.getByLabel("받은 통장").selectOption(String(b));
  await page.getByRole("button", { name: "이체 저장" }).click();
  await page.getByRole("button", { name: "한 건 더 기록" }).click();
  await page.getByRole("button", { name: "지출", exact: true }).click();
  await page.getByLabel("결제 수단").selectOption(String(a));
  await page.getByLabel("지출 항목").selectOption(String(c));
  await page.getByLabel("금액 (원)").fill("4200");
  await page.getByLabel("내역 (선택)").fill("초콜릿");
  await page.getByRole("button", { name: "지출 저장" }).click();
  await page.getByRole("link", { name: "이날 거래 확인" }).click();
  await expect(page.getByRole("row").filter({ hasText: "초콜릿" })).toContainText("4,200");
  await expect(page.getByRole("row").filter({ hasText: "이체" })).toContainText("12,000");
});

test("새 월급을 수입으로 한 번만 기록하고 명세로 이어간다", async ({ page, request, ledgerApi }) => {
  const a = await account(request, ledgerApi, "asset", "입금통장");
  const b = await account(request, ledgerApi, "income", "근로소득");
  await page.goto("/transactions/salaries");
  await page.getByRole("button", { name: "월급 등록" }).click();
  await page.getByRole("link", { name: "장부에 없는 월급 새로 기록하기" }).click();
  await page.getByLabel("수입 종류").selectOption(String(b));
  await page.getByLabel("받은 통장").selectOption(String(a));
  await page.getByLabel("금액 (원)").fill("3200000");
  await page.getByRole("button", { name: "수입 저장" }).dblclick();
  await page.getByRole("link", { name: "이 입금에 급여 명세 작성" }).click();
  await page.getByRole("button", { name: "입금액으로 채우기" }).click();
  await page.getByRole("button", { name: "명세 저장" }).click();
  await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
  await page.getByRole("link", { name: "거래 내역으로" }).click();
  await expect(page.getByRole("row").filter({ hasText: "월급" })).toHaveCount(1);
});

test("전체 기능에서 업무별로 골라 통장 추가 화면을 열고 이전 검색으로 돌아간다", async ({ page, ledgerApi }) => {
  await page.goto("/tasks");
  await page.getByRole("button", { name: "장부 관리", exact: true }).click({ timeout: 3000 });
  await page.getByRole("link", { name: "통장이나 카드를 추가해요" }).click();
  await page.getByRole("button", { name: "통장 만들기", exact: true }).click();
  await expect(page.getByLabel("계정 이름", { exact: true })).toBeFocused();
  await page.getByLabel("계정 이름", { exact: true }).fill("첫 급여 통장");
  await page.getByRole("button", { name: "계정 추가", exact: true }).click();
  await expect(page.getByRole("link", { name: "첫 급여 통장", exact: true })).toBeVisible();
  await page.goBack();
  await expect(page.getByRole("button", { name: "장부 관리" })).toHaveAttribute("aria-pressed", "true");
  await page.getByRole("searchbox").fill("할부");
  await expect(page.getByRole("link", { name: "할부로 물건을 샀어요" })).toBeVisible();
});

test("복리 비교와 납부 일정은 긴 화면에서도 필요한 입력칸으로 바로 이동한다", async ({ page, ledgerApi }) => {
  await page.goto("/scenarios/compound");
  await page.getByRole("button", { name: "매달 저축액으로 계산" }).click({timeout:3000});
  await page.getByLabel("매달 모을 금액").fill("100000");
  await page.getByRole("button", { name: "두 가정에 적용" }).click();
  await expect(page.getByLabel("연간 납입액 (원)").first()).toHaveValue("1200000");
  await expect(page.getByLabel("납입 주기").last()).toHaveValue("month");
  await page.goto("/rules/commitments");
  await page.getByRole("button", { name: "납부 일정 작성" }).click();
  await expect(page.getByLabel("제목", { exact: true })).toBeFocused();
});

test("달력에서 지난달로 이동하고 배분표에서 같은 달 급여를 찾는다", async ({ page, ledgerApi }) => {
  await page.clock.setFixedTime(new Date("2025-01-15T10:00:00+09:00"));
  await page.goto("/money-flow/calendar");
  await expect(page.getByRole("button", { name: "다음 달" })).toBeDisabled();
  await page.getByRole("button", { name: "이전 달" }).click();
  await expect(page.getByLabel("조회 월")).toHaveValue("2024-12");
  await page.goto("/statistics/allocations?month=2024-12");
  await page.getByRole("link", { name: "이달 급여 등록하기" }).click();
  await expect(page.getByLabel("입금한 달")).toHaveValue("2024-12");
});

test("달러 배당은 센트와 달러가 어떻게 다른지 저장 전에 보여 준다", async ({page,ledgerApi}) => {
  await page.goto("/fx/dividends");
  await page.getByLabel("명세 통화").selectOption("USD");
  await page.getByLabel("세전액").fill("1050");
  await page.getByLabel("세금", {exact:true}).fill("150");
  await expect(page.getByText(/^받을 금액 (?:US)?\$9\.00$/)).toBeVisible();
  await page.getByLabel("세전액").fill("1.50");
  await expect(page.getByText(/^받을 금액 (?:US)?\$9\.00$/)).toHaveCount(0);
});

test("실수령액이 다른 달에도 이전 명세를 복사하고 새 금액만 바꿀 수 있다", async ({ page, request, ledgerApi }) => {
  const bank = await account(request, ledgerApi, "asset", "급여 통장");
  const income = await account(request, ledgerApi, "income", "월급");
  for (const [index, date] of ["2024-12-25", "2025-01-25"].entries()) {
    const r = await request.post(ledgerApi + "/transactions", { data: {
      date, description: "월급", postings: [
        { account_id: bank, amount: 1000 + index }, { account_id: income, amount: -1000 - index },
      ],
    } });
    await page.goto("/transactions/salaries?transaction_id=" + (await r.json()).id);
    if (index === 0) {
      await page.getByRole("button", { name: "입금액으로 채우기" }).click();
    } else {
      await page.getByRole("button", { name: "2024-12 명세 불러오기" }).click();
      await expect(page.getByText("입금액보다 ₩1 적어요")).toBeVisible();
      await page.getByLabel("금액 1").fill("1001");
    }
    await page.getByRole("button", { name: "명세 저장" }).click();
    await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
  }
  await expect(page.locator("[data-salary-id]")).toHaveCount(2);
  await expect(page.getByRole("table", { name: "월별 입금 실적" })).toContainText("+₩1");
});

for (const failure of ["연결 종료", "응답 지연"]) {
  test("간편 상환은 저장 후 다시 제출하지 않는다 · " + failure, async ({page, request, ledgerApi}) => {
    await page.addInitScript(() => {
      const timeout = AbortSignal.timeout.bind(AbortSignal);
      AbortSignal.timeout = ms => timeout(ms === 15000 ? 1200 : ms);
    });
    const cash = await account(request, ledgerApi, "asset", "주거래 통장");
    const loan = await account(request, ledgerApi, "liability", "자동차 대출");
    await page.goto("/quick?type=repay");
    await page.getByLabel("금액 (원)").fill("9007199254740993");
    await page.getByLabel("출금 통장").selectOption(String(cash));
    await page.getByLabel("갚은 부채").selectOption(String(loan));
    const save = page.getByRole("button", { name:"상환 저장" });
    await expect(save).toBeDisabled();
    await page.getByLabel("금액 (원)").fill("10000");
    await page.route("**/api/transactions", async route => {
      const result = await request.post(ledgerApi + "/transactions", { data:route.request().postDataJSON() });
      expect(result.ok()).toBeTruthy();
      if (failure === "연결 종료") await route.abort();
    }, { times:1 });
    await save.click();
    await expect(page.getByRole("alert")).toContainText("저장 결과");
    await expect(save).toBeDisabled();
    await page.getByRole("link", { name:"이날 거래 확인" }).click();
    await expect(page.getByRole("row").filter({hasText:"10,000"})).toHaveCount(1);
  });
}

test("처음 쓰는 지출·수입 항목을 등록해도 작성 중인 거래를 잃지 않는다", async ({page, ledgerApi}) => {
  await page.goto("/quick");
  await page.getByLabel("내역 (선택)").fill("점심");
  await page.getByLabel("금액 (원)").fill("8000");
  for (const name of ["생활 통장", "식비"]) {
    await page.getByRole("link", {name:/원화 계정 만들기/}).click();
    await page.getByLabel("계정 이름", { exact: true }).fill(name, {timeout:3000});
    await page.getByRole("button", { name: "계정 추가", exact: true }).click();
    await expect(page.getByRole("link", { name, exact: true })).toBeVisible();
    await page.getByRole("button", { name:"작성 중인 거래로 돌아가기" }).click();
    await expect(page.getByLabel("금액 (원)")).toHaveValue("8,000");
    await expect(page.getByLabel("내역 (선택)")).toHaveValue("점심");
  }
  await page.getByLabel("결제 수단").selectOption({label:"자산 > 생활 통장"});
  await page.getByLabel("지출 항목").selectOption({label:"비용 > 식비"});
  await page.getByRole("button", {name:"지출 저장"}).click();
  await expect(page.getByText(/지출 거래를 저장했어요/)).toBeVisible();
});

test("자산 비교와 지출 검토에서 기준만 바꾸고 선택한 기간을 유지한다", async ({ page, ledgerApi }) => {
  await page.goto("/net-worth?start=2024-11&end=2024-12");
  await page.getByRole("button", { name:"작년 같은 달과 비교" }).click();
  await expect(page.getByLabel("기준월")).toHaveValue("2023-12");
  await page.getByRole("button", { name:"직전 달과 비교" }).click();
  await expect(page.getByLabel("기준월")).toHaveValue("2024-11");
  await page.goto("/statistics/expense-review?start=2025-01-01&end=2025-01-31");
  await page.getByRole("button", { name:"돈이 빠진 날로 다시 보기" }).click();
  await expect(page.getByLabel("날짜 기준")).toHaveValue("settlement");
  await expect(page.getByLabel("종료일")).toHaveValue("2025-01-31");
});

test("전체 기능의 28개 링크를 빈 장부에서 열어도 모바일 화면이 넘치거나 막히지 않는다", async ({page, ledgerApi}) => {
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  page.on("response", res => { if (res.status() >= 400 && res.url().includes("/api/")) errors.push(res.url()); });
  await page.setViewportSize({ width:390, height:844 });
  await page.goto("/tasks");
  const cards = page.locator(".task-list a");
  await expect(cards).toHaveCount(28);
  const routes = await cards.evaluateAll(nodes => nodes.map(a => a.getAttribute("href")));
  expect(new Set(routes).size).toBe(28);
  for (const [index, path] of routes.entries()) {
    await cards.nth(index).click();
    await expect(page.locator("main h1").first(), path!).toBeVisible();
    await expect(page.getByText("페이지를 찾을 수 없습니다")).toHaveCount(0);
    await expect(page.locator("main [role=alert]:visible"), path!).toHaveCount(0);
    expect(await page.locator("main").evaluate(el => el.scrollWidth <= el.clientWidth), path!).toBeTruthy();
    await page.getByRole("link", { name: "전체 기능", exact: true }).first().click();
  }
  expect(errors).toEqual([]);
});

test("급여표 아래에서 명세 수정을 눌러도 첫 입력칸과 닫기가 바로 보인다", async ({page,request,ledgerApi}) => {
  const bank = await account(request,ledgerApi,"asset","통장");
  const income = await account(request,ledgerApi,"income","급여");
  const res = await request.post(ledgerApi+"/transactions",{data:{date:"2025-03-05",description:"월급",
    postings:[{account_id:bank,amount:500},{account_id:income,amount:-500}]}});
  await page.setViewportSize({width:390,height:580});
  await page.goto("/transactions/salaries?transaction_id="+(await res.json()).id);
  await page.getByRole("button",{name:"입금액으로 채우기"}).click();
  await page.getByRole("button",{name:"명세 저장"}).click();
  await page.getByRole("button",{name:"명세 수정"}).click();
  await expect(page.getByRole("link",{name:"편집 닫기",exact:true})).toBeInViewport({ratio:1,timeout:2500});
  await page.getByRole("link",{name:"편집 닫기",exact:true}).click();
  await expect(page.getByRole("button",{name:"월급 등록"})).toBeVisible();
});

test("같은 이름의 다른 통장에는 지난 급여 명세를 제안하지 않는다", async ({ page, request, ledgerApi }) => {
  const source = await account(request, ledgerApi, "income", "월급");
  for (const [i, name] of ["가은행", "나은행"].entries()) {
    const parent_id = await account(request, ledgerApi, "asset", name);
    const bank = await request.post(ledgerApi + "/accounts", { data: { name: "생활비", type: "asset", parent_id } });
    expect(bank.ok()).toBeTruthy();
    const tx = await request.post(ledgerApi + "/transactions", { data: {
      date: "2025-0" + (i + 1) + "-25", description: "월급",
      postings: [{ account_id: (await bank.json()).id, amount: 100 }, { account_id: source, amount: -100 }],
    } });
    expect(tx.ok()).toBeTruthy();
    await page.goto("/transactions/salaries?transaction_id=" + (await tx.json()).id);
    const fill = page.getByRole("button", { name: "입금액으로 채우기" });
    await expect(fill).toBeVisible();
    if (i === 0) {
      await fill.click();
      await page.getByRole("button", { name: "명세 저장" }).click();
      await expect(page.getByText("급여 명세를 저장했습니다.")).toBeVisible();
    } else {
      await expect(page.getByRole("button", { name: /명세 불러오기/ })).toHaveCount(0);
      await page.goto("/transactions/salaries?pick=2025-02");
      await expect(page.getByRole("button", { name: /나은행 > 생활비/ })).toBeVisible();
    }
  }
});
