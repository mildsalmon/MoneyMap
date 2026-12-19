import { test, expect, type Page } from "./test";

const base =
  process.env.MONEYMAP_E2E_API_BASE ?? `http://127.0.0.1:${process.env.MONEYMAP_E2E_BACKEND_PORT ?? 8765}/api`;
test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

async function touch(page: Page) {
  const small = await page.locator("a:visible, button:visible, input:visible, select:visible").evaluateAll((nodes) =>
    nodes.flatMap((n) => {
      const { width, height } = n.getBoundingClientRect();
      return width < 44 || height < 44 ? [[n.outerHTML.slice(0, 120), width, height]] : [];
    }),
  );
  expect(small).toEqual([]);
}

test("월 배분표 진입과 새로고침은 기장하지 않는다", async ({ page }) => {
  const writes: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST") writes.push(r.url());
  });
  for (const path of ["/statistics", "/salaries", "/transactions/salaries"]) {
    await page.goto(path);
    const link = page.getByRole("link", { name: "월 배분표" });
    await expect(link).toBeVisible();
    await touch(page);
    await link.click();
    await expect(page.getByText("미배분액")).toBeVisible();
    await page.reload();
    await expect(page.getByText("미배분액")).toBeVisible();
    await touch(page);
  }
  expect(writes).toEqual([]);
});

test("목표와 실적, 중복 해제, 충돌 후 재저장, 원거래와 일정", async ({ page, request }, info) => {
  const month = 1980 + info.repeatEachIndex + "-02";
  const tag = "배분" + Date.now();
  const post = async (path: string, data: object) => {
    const res = await request.post(base + path, { data });
    expect(res.ok(), await res.text()).toBeTruthy();
    return res.json();
  };
  const account = async (name: string, type = "asset") => (await post("/accounts", { name: tag + name, type })).id;
  const bank = await account("은행"),
    a = await account("적금"),
    b = await account("예금"),
    stock = await account("증권");
  const debt = await account("대출", "liability"),
    income = await account("급여", "income"),
    expense = await account("지출", "expense");
  const ids: number[] = [];
  const pay = async (from: number, to: number, amount: number) =>
    post("/transactions", {
      date: month + "-05",
      description: tag,
      postings: [
        { account_id: to, amount },
        { account_id: from, amount: -amount },
      ],
    }).then((tx) => {
      ids.push(tx.id);
      return tx;
    });
  try {
    const salary = await pay(income, bank, 100);
    const tx = await (await request.get(base + "/transactions/" + salary.id)).json();
    await post("/salaries", {
      request_id: crypto.randomUUID(),
      version: 0,
      currency: "KRW",
      pay_month: month,
      transaction_id: tx.id,
      transaction_version: tx.version,
      posting_id: tx.postings[0].posting_id,
      items: [{ name: "급여", kind: "earning", amount: "100" }],
    });
    await pay(bank, a, 25);
    await pay(a, bank, 5);
    await pay(a, b, 8);
    await pay(bank, stock, 10);
    await pay(bank, debt, 5);
    await pay(bank, expense, 31);
    await pay(expense, bank, 3);
    await pay(bank, await account("이자", "expense"), 2);
    await pay(income, bank, 15);
    await post("/commitments", {
      request_id: crypto.randomUUID(),
      version: 0,
      title: tag,
      amount: "4",
      due_date: month + "-15",
      account_id: bank,
    });
    const target = (purpose: string, account_ids: number[], changes = {}) =>
      post("/allocations", {
        request_id: crypto.randomUUID(),
        month,
        purpose,
        account_ids,
        target_amount: "10",
        version: 0,
        ...changes,
      });
    await target("savings", [a, b], { month: month.slice(0, 4) + "-01" });
    await target("investment", [stock]);
    await target("debt_principal", [debt]);
    const path = "/statistics/allocations?month=" + month;
    await page.goto(path);
    const row = page.locator('[data-purpose="savings"]');
    await row.getByRole("button", { name: "목표 설정" }).click();
    await row.getByLabel("목표 방식").selectOption("ratio");
    await row.getByLabel("목표 비율").fill("30");
    await row.getByRole("button", { name: tag + "적금" }).click();
    await row.getByRole("button", { name: tag + "예금" }).click();
    await row.getByRole("button", { name: new RegExp(tag + " ·") }).click();
    await touch(page);
    const attempts: string[] = [];
    await page.route(
      "**/api/allocations",
      async (route) => {
        attempts.push(route.request().postDataJSON().request_id);
        if (attempts.length === 1) {
          await route.fetch();
          await route.fulfill({ json: {} });
        } else await route.continue();
      },
      { times: 2 },
    );
    await row.getByText("저장", { exact: true }).click();
    await expect(page.getByText(/저장 결과를 확인하지/)).toBeVisible();
    await row.getByText("저장", { exact: true }).click();
    await expect(row).toContainText("실제 ₩20");
    expect(attempts).toEqual([attempts[0], attempts[0]]);
    await expect(row).toContainText("20%");
    await expect(row).toContainText("잔여₩6");
    await expect(row).toContainText("월평균₩10");
    await expect(page.getByText("미배분액").locator("..")).toContainText("₩31");
    await page.getByLabel("소득 기준").selectOption("total_income");
    await expect(row).toContainText("목표₩35");
    await page.getByLabel("원 단위").selectOption("floor");
    await expect(row).toContainText("목표₩34");
    await target("investment", [stock, a], { version: 1 });
    await page.reload();
    await expect(row).toContainText("중복 보류");
    const investment = page.locator('[data-purpose="investment"]');
    await investment.getByText("목표 설정").click();
    await investment.getByRole("button", { name: tag + "적금" }).click();
    await investment.getByText("저장", { exact: true }).click();
    await expect(row).toContainText("실제 ₩20");
    await row.getByText("목표 설정").click();
    await row.getByLabel("목표 비율").fill("40");
    await target("savings", [a], { version: 1 });
    await row.getByText("저장", { exact: true }).click();
    await expect(row.getByRole("alert")).toContainText("₩10");
    await expect(row.getByLabel("목표 비율")).toHaveValue("40");
    let release!: () => void;
    const gate = new Promise<void>((resolve) => {
      release = resolve;
    });
    await page.route(
      "**/api/allocations",
      async (route) => {
        await gate;
        await route.continue();
      },
      { times: 1 },
    );
    await row.getByText("최신본에 내 초안 저장").click();
    try {
      await expect(page.getByLabel("소득 기준")).toBeDisabled();
      await expect(page.getByLabel("배분 월")).toBeDisabled();
      await page.getByRole("button", { name: "거래 내역", exact: true }).click();
      await expect(page).toHaveURL(new RegExp("allocations"));
    } finally {
      release();
    }
    await expect(row).toContainText("목표₩40");
    await expect(row).toContainText("실제 ₩12");
    await row.getByRole("link", { name: /실제/ }).click();
    await expect(page).toHaveURL(/\/transactions\?start=/);
    await page.goto(path);
    await row.getByRole("link", { name: /예정/ }).click();
    await expect(page).toHaveURL(/\/rules\/commitments\?month=/);
    await expect(page.getByLabel("조회 월")).toHaveValue(month);
  } finally {
    for (const id of ids) await request.delete(base + "/transactions/" + id);
  }
});

test("급여 없는 달의 배너 삭제는 실적만 갱신하고 편집을 유지한다", async ({ page, request }, info) => {
  const tag = "월검산" + Date.now();
  const month = 1990 + info.repeatEachIndex + "-03";
  const date = month + "-15";
  const account = async (type: string) =>
    (await (await request.post(base + "/accounts", { data: { type, name: tag + type } })).json()).id;
  const rule = await request.post(base + "/rules", {
    data: {
      description: tag,
      from_account_id: await account("asset"),
      to_account_id: await account("expense"),
      amount: 23,
      schedule: "monthly:15",
      start_date: date,
      end_date: date,
    },
  });
  expect(rule.status()).toBe(201);
  const { id } = await rule.json();
  try {
    await page.goto("/statistics/allocations?month=" + month);
    const row = page.locator('[data-purpose="spending"]');
    await expect(row).toContainText("실제 ₩0 (—)");
    await page.goto("/accounts");
    const banner = page.locator(".banner.info .badge").filter({ hasText: tag });
    await expect(banner).toBeVisible();
    await page.getByRole("button", { name: "통계", exact: true }).click();
    await page.getByRole("link", { name: "월 배분표" }).click();
    await page.getByLabel("배분 월").fill(month);
    await expect(row).toContainText("실제 ₩23 (—)");
    await row.getByText("목표 설정").click();
    await row.getByLabel("목표 금액").fill("123");
    await touch(page);
    await banner.getByRole("button", { name: "삭제" }).click();
    await expect(row).toContainText("실제 ₩0 (—)");
    await expect(row.getByLabel("목표 금액")).toHaveValue("123");
  } finally {
    await request.delete(base + "/rules/" + id);
  }
});

test("저장 한도를 넘는 예정 합계와 미배분액도 원 단위로 표시한다", async ({ page, request }, info) => {
  const month = 1970 + info.repeatEachIndex + "-03";
  const ids: number[] = [];
  for (let n = 0; n < 2; n++) {
    const response = await request.post(base + "/commitments", {
      data: {
        request_id: crypto.randomUUID(),
        version: 0,
        title: "대형 합성 일정" + n,
        amount: "9223372036854775807",
        due_date: month + "-01",
      },
    });
    expect(response.ok()).toBeTruthy();
    ids.push((await response.json()).id);
  }
  expect(
    (
      await request.post(base + "/allocations", {
        data: {
          request_id: crypto.randomUUID(),
          version: 0,
          month,
          purpose: "spending",
          target_amount: "1",
          commitment_ids: ids,
        },
      })
    ).ok(),
  ).toBeTruthy();
  await page.goto("/statistics/allocations?month=" + month);
  await expect(page.locator(".allocation-summary")).toContainText("−₩18,446,744,073,709,551,614");
  await expect(page.locator('[data-purpose="spending"]')).toContainText("예정 ₩18,446,744,073,709,551,614");
  await touch(page);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
});

for (const kind of ["savings", "spending"])
  test("당월 27일 거래를 실제와 계정 링크에서 월말까지 조회한다 · " + kind, async ({ page, request }, info) => {
    const month = (kind === "savings" ? 2008 : 2010) + info.repeatEachIndex + "-12";
    await page.clock.setFixedTime(new Date(month + "-15T03:00:00Z"));
    const tag = "말일검산" + Date.now();
    const account = async (name: string, type = "asset") =>
      (await (await request.post(base + "/accounts", { data: { type, name: tag + name } })).json()).id;
    const bank = await account("통장"),
      label = kind === "savings" ? "적금" : "식비",
      saving = await account(label, kind === "savings" ? "asset" : "expense");
    const tx = await request.post(base + "/transactions", {
      data: {
        date: month + "-27",
        description: tag,
        postings: [
          { account_id: saving, amount: 30 },
          { account_id: bank, amount: -30 },
        ],
      },
    });
    expect(tx.ok()).toBeTruthy();
    try {
      const response = await request.post(base + "/allocations", {
        data: {
          request_id: crypto.randomUUID(),
          month,
          purpose: kind,
          version: 0,
          target_amount: "30",
          account_ids: kind === "savings" ? [saving] : [],
        },
      });
      expect(response.ok()).toBeTruthy();
      for (const name of [/실제/, tag + label]) {
        await page.goto("/statistics/allocations");
        const row = page.locator(`[data-purpose="${kind}"]`);
        await expect(row).toContainText("실제 ₩30");
        await row.getByRole("link", { name }).click();
        await expect(page).toHaveURL(/\/transactions\?/);
        const params = new URL(page.url()).searchParams;
        expect(params.get("end")).toEqual(month + "-31");
        expect(params.get("account_id")).toEqual(String(saving));
        await expect(page.getByRole("row").filter({ hasText: tag })).toContainText(month + "-27");
      }
    } finally {
      await request.delete(base + "/transactions/" + (await tx.json()).id);
    }
  });

test("비정상 200 응답 후 메뉴를 유지하고 다시 조회한다", async ({ page }) => {
  for (const broken of [{}, { plans: [], accounts: [], rows: {}, period: [] }]) {
    await page.route("**/api/allocations?*", (route) => route.fulfill({ json: broken }));
    await page.goto("/statistics/allocations");
    await expect(page.getByRole("alert")).toContainText("응답");
    await expect(page.getByRole("navigation", { name: "주 메뉴" })).toBeVisible();
    await page.unroute("**/api/allocations?*");
    await page.getByRole("button", { name: "다시 조회" }).click();
    await expect(page.getByText("미배분액")).toBeVisible();
  }
});

test("저장 시간 초과 후 잠금을 풀고 같은 요청 번호로 재시도한다", async ({ page }, info) => {
  const month = 2008 + info.repeatEachIndex + "-11";
  const ids: string[] = [];
  await page.addInitScript(() => {
    const timeout = AbortSignal.timeout.bind(AbortSignal);
    AbortSignal.timeout = (ms) => timeout(ms === 15000 ? 300 : ms);
  });
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  await page.route("**/api/allocations", async (route) => {
    ids.push(route.request().postDataJSON().request_id);
    if (ids.length === 1) {
      await route.fetch();
      await gate;
      await route.abort();
    } else await route.continue();
  });
  await page.goto("/statistics/allocations?month=" + month);
  const row = page.locator('[data-purpose="spending"]');
  await row.getByText("목표 설정").click();
  await row.getByLabel("목표 금액").fill("45");
  await row.getByText("저장", { exact: true }).click();
  try {
    await expect(page.getByRole("status")).toContainText("시간");
    await expect(page.getByLabel("소득 기준")).toBeEnabled();
    await expect(row.getByLabel("목표 금액")).toHaveValue("45");
  } finally {
    release();
  }
  await row.getByText("저장", { exact: true }).click();
  await expect(row).toContainText("목표₩45");
  expect(ids).toEqual([ids[0], ids[0]]);
  await page.getByRole("button", { name: "거래 내역", exact: true }).click();
  await expect(page).toHaveURL(/\/transactions/);
});

test("납부월에서 할부 배분 보류를 확인하고 할부 관리로 이동한다", async ({ page, request }, info) => {
  const year = 1974 + info.repeatEachIndex;
  const bill = year + "-01",
    paid = year + "-02";
  const tag = "확인" + Date.now();
  const get = async (path: string) => (await request.get(base + path)).json();
  const post = async (path: string, data: object) => {
    const response = await request.post(base + path, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  };
  const account = async (name: string, type = "expense") => (await post("/accounts", { name: tag + name, type })).id;
  const card = await account("카드", "liability"),
    cash = await account("은행", "asset"),
    interest = await account("이자");
  const envelope = async () => ({
    request_id: crypto.randomUUID(),
    expected_revision: (await get("/installments")).revision,
  });
  const purchase = await post("/installments", {
    ...(await envelope()),
    date: year - 1 + "-12-15",
    description: tag,
    debit_account_id: await account("제품"),
    card_account_id: card,
    cash_account_id: cash,
    principal: 20000,
    months: 2,
    first_due_date: bill + "-10",
    interest_account_id: interest,
    fee_account_id: await account("수수료"),
    statement: [
      { principal: 10000, interest: 600, fee: 100 },
      { principal: 10000, interest: 0, fee: 0 },
    ],
  });
  const txns: number[] = [];
  const transfer = async (month: string, debit: number, credit: number, amount: number) => {
    const tx = await post("/transactions", {
      description: tag,
      date: month + "-02",
      postings: [
        { account_id: debit, amount },
        { account_id: credit, amount: -amount },
      ],
    });
    txns.push(tx.id);
    return tx.id;
  };
  try {
    const plans = (await get("/installments")).plans;
    const item = plans.find((p: { id: number }) => p.id === purchase.id).installments[0].id;
    const url = "/commitments?month=" + bill;
    const group = (await get(url)).candidates.find((g: { options: { key: string }[] }) =>
      g.options.some((o) => o.key === "installment/" + item),
    );
    const plan = await post("/commitments", {
      request_id: crypto.randomUUID(),
      version: 0,
      month: bill,
      token: group.token,
      source_key: "installment/" + item,
    });
    for (const month of [bill, paid]) {
      await post("/allocations", {
        request_id: crypto.randomUUID(),
        version: 0,
        month,
        purpose: "debt_principal",
        account_ids: [card],
        target_amount: "10000",
      });
    }
    const charge = await transfer(bill, interest, card, 600);
    const allocate = async (transaction_id: number, kind: string, allocation: object) => {
      const data = {
        ...(await envelope()),
        transaction_id,
        kind,
        allocations: [{ installment_id: item, ...allocation }],
      };
      expect((await request.put(base + "/installments/allocations", { data })).ok()).toBeTruthy();
    };
    await allocate(charge, "charge", { amount: 0, interest: 600 });
    const payment = await transfer(paid, card, cash, 5000);
    const [leg] = (await get(url + "&transaction_id=" + payment)).postings;
    await post("/commitments", {
      ...plan,
      request_id: crypto.randomUUID(),
      stage: "payment",
      allocated_amount: "5000",
      transaction_id: payment,
      posting_id: leg.posting_id,
      transaction_version: leg.transaction_version,
    });
    const path = "/statistics/allocations?month=" + paid;
    await page.goto(path);
    const notice = page.getByRole("alert").filter({ hasText: tag + "카드" });
    await expect(notice).toContainText(bill);
    await expect(notice).toContainText(paid);
    await expect(notice).toContainText("₩5,000");
    await expect(notice.getByRole("link", { name: "청구 일정 확인" })).toHaveAttribute(
      "href",
      "/rules/commitments?month=" + bill,
    );
    const row = page.locator('[data-purpose="debt_principal"]');
    await expect(row).toContainText("1개월 확인");
    await expect(row).toContainText("상환액 확인 중");
    await touch(page);
    expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBeTruthy();
    await notice.getByRole("link", { name: "할부 배분 확인" }).click();
    await expect(page).toHaveURL(/\/installments$/);
    await allocate(payment, "billed_payment", { amount: 4400, interest: 600, interest_charge_id: charge });
    await page.goto(path);
    await expect(row).toContainText("월평균₩2,200");
    await expect(row).toContainText("2개월 확인");
    await expect(notice).toHaveCount(0);
  } finally {
    for (const transaction_id of txns.reverse()) {
      const data = { ...(await envelope()), transaction_id, kind: "payment", allocations: [] };
      await request.put(base + "/installments/allocations", { data });
      await request.delete(base + "/transactions/" + transaction_id);
    }
    await request.delete(base + "/installments/" + purchase.id, { data: await envelope() });
    await request.delete(base + "/transactions/" + purchase.purchase_id);
  }
});
