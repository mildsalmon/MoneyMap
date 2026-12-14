import { test, expect, type APIRequestContext, type Page } from "./test";

const base = process.env.MONEYMAP_E2E_API_BASE ?? `http://127.0.0.1:${process.env.MONEYMAP_E2E_BACKEND_PORT ?? 8765}/api`;
test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

async function touch(page: Page) {
  expect(await page.locator("a:visible,button:visible,select:visible,input:visible").evaluateAll(nodes =>
    nodes.map(n => {
      const { width, height } = n.getBoundingClientRect();
      return { width, height, element: n.outerHTML.slice(0,100) };
    }).filter(({width, height}) => width < 44 || height < 44))).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
}

test("390px 읽기 전용 진입과 단발 일정", async ({ page, request }) => {
  const tag = "월세" + Date.now();
  const get = async (path: string) => (await request.get(base + path)).json();
  const snapshot = async () => [await get("/transactions"), await get("/balances")];
  const before = await snapshot();
  const writes: string[] = [];
  page.on("request", r => { if (r.url().endsWith("/materialize")) writes.push(r.url()); });
  await page.goto("/rules");
  const entry = page.getByRole("link", { name: "월별 납부 일정" });
  await expect(entry).toBeVisible();
  console.log("390px entry", (await entry.boundingBox())!.height);
  await touch(page);
  await entry.click();
  await page.reload();
  await expect(page.getByRole("heading", { name: "월별 납부 일정" })).toBeVisible();
  await touch(page);
  expect(writes).toEqual([]);
  expect(await snapshot()).toEqual(before);
  await page.getByLabel("제목").fill(tag);
  await page.getByLabel("예정 금액").fill("30");
  await page.getByRole("button", { name: "일정 저장" }).click();
  await expect(page.getByRole("button", {name: tag})).toBeVisible();
});

async function sample(request: APIRequestContext) {
  const tag = "일정" + Date.now();
  async function account(type: string) {
    const res = await request.post(base + "/accounts", { data: { type, name: tag + type } });
    expect(res.status()).toBe(201);
    return (await res.json()).id;
  }
  const cash = await account("asset"), card = await account("liability"), expense = await account("expense");
  const txn = async (date: string, from: number, to: number, amount: number) => {
    const res = await request.post(base + "/transactions", { data: { date, description: tag,
      postings: [{account_id: from, amount: -amount}, {account_id: to, amount}] } });
    expect(res.status()).toBe(201);
    const {id} = await res.json();
    return (await (await request.get(base + "/transactions/" + id)).json());
  };
  return { tag, cash, card, expense, txn };
}

test("두 단계 배분과 초안 보존, 최신본 비교, 거래 정정과 삭제", async ({page, request}, info) => {
  const month = (2006 + info.repeatEachIndex) + "-01";
  const {tag, cash, card, expense, txn} = await sample(request);
  const payment = await txn(month + "-09", card, expense, 30);
  const other = await txn(month + "-09", card, expense, 31);
  const settlement = await txn(month + "-20", cash, card, 20);
  const command = { request_id: crypto.randomUUID(), version: 0, title: tag, amount: "30",
    due_date: month + "-10", settlement_date: month + "-20" };
  const post = (data: object) => request.post(base + "/commitments", {data});
  const receipt = await (await post(command)).json();
  expect(await (await post(command)).json()).toEqual(receipt);
  expect((await post({...command, title:"변경"})).status()).toBe(409);
  const row = page.locator(`[data-commitment="${receipt.id}"]`);
  const picker = page.getByLabel("출금 분개");
  const allocated = page.getByLabel("배분 금액");
  const title = page.getByLabel("제목");
  const link = page.getByRole("button", { name:"거래 연결", exact:true });
  const day = page.getByLabel("거래일");
  const choose = async (tx: typeof payment) => picker.selectOption(String(tx.postings.find((p:{amount:number}) => p.amount < 0).posting_id));
  try {
    await page.goto("/rules/commitments");
    await page.getByLabel("조회 월").fill(month);
    await page.getByLabel("연체 기준일").fill(month + "-11");
    await row.getByRole("button").click();
    await expect(row).toContainText("연체");
    await title.fill(tag + "초안");
    await day.fill(month + "-09");
    await choose(payment);
    await allocated.fill("30");
    await choose(other);
    await expect(allocated).toHaveValue("");
    await choose(payment);
    await page.getByRole("button", {name:"새 일정"}).click();
    await row.getByRole("button").click();
    await expect(title).toHaveValue(tag + "초안");
    await expect(allocated).toHaveValue("30");
    await link.click();
    await expect(row).toContainText("미납 ₩0");
    await expect(row).not.toContainText("연체");
    await expect(page.locator(`[data-cash="${month}-20"]`)).toContainText("₩30");
    await page.getByLabel("단계").selectOption("settlement");
    await day.fill(month + "-20");
    await choose(settlement);
    await allocated.fill("21");
    await link.click();
    await expect(page.getByRole("status")).toContainText("초과");
    await expect(picker).toHaveValue(String(settlement.postings.find((p:{amount:number})=>p.amount<0).posting_id));
    await allocated.fill("20");
    await link.click();
    await expect(row).toContainText("미결제 ₩10");
    await expect(page.locator(`[data-cash="${month}-20"]`)).toContainText("₩10");
    await touch(page);
    const category = await request.post(base + "/living-categories", {data:{name:tag}});
    expect(category.status()).toBe(201);
    const external = {due_date: month.slice(0,4)+"-02-01", account_id: cash, category_id: (await category.json()).id};
    const update = await post({...command, ...receipt, request_id: crypto.randomUUID(), version:3, ...external, title:tag + "외부"});
    expect(update.status()).toBe(200);
    await page.getByRole("button",{name:"일정 저장"}).click();
    await expect(page.getByRole("alert")).toContainText(tag + "외부");
    await expect(page.getByLabel("조회 월")).toHaveValue(month.slice(0,4)+"-02");
    await expect(title).toHaveValue(tag + "초안");
    let release!: () => void;
    const wait = new Promise<void>(resolve => { release = resolve; });
    await page.route("**/api/commitments", async r => { await wait; await r.continue(); }, {times:1});
    await page.getByRole("button",{name:"최신 버전에 초안 저장"}).click();
    await expect(picker).toBeDisabled();
    await expect(row.getByRole("button")).toBeDisabled();
    await expect(page.getByLabel("조회 월")).toBeDisabled();
    release();
    await expect(row).toContainText(tag + "초안");
    const latest = await (await request.get(base + "/commitments?month=" + external.due_date.slice(0,7))).json();
    expect(latest.rows.find((r:{id:number})=>r.id === receipt.id)).toMatchObject({...external, title:tag + "초안"});
    const edit = await request.put(base + "/transactions/" + payment.id, {data:{
      request_id:crypto.randomUUID(), expected_version:payment.version, date:payment.date, description:tag + "정정",
      memo:payment.memo, tags:payment.tags, postings:payment.postings.map(({account_id, posting_id, amount}: Record<string,number>)=>({account_id, posting_id, amount})),
    }});
    expect(edit.status()).toBe(200);
    expect((await request.delete(base + "/transactions/" + settlement.id)).ok()).toBeTruthy();
    await page.reload();
    await page.getByLabel("조회 월").fill(external.due_date.slice(0,7));
    await expect(row).toContainText("재연결 필요");
    await expect(row).toContainText("미납 ₩30");
    await expect(row).toContainText("미결제 ₩30");
  } finally {
    for (const tx of [payment,other,settlement]) await request.delete(base + "/transactions/" + tx.id);
  }
});

test("규칙·할부 회차 확정, 주말과 미정 금액, 배너 삭제 후 즉시 재조회", async ({page,request}, info) => {
  const {tag, cash, card, expense} = await sample(request);
  const year = 2000 + info.repeatEachIndex;
  const month = year + "-04";
  const day = new Date(Date.UTC(year, 3, 1));
  while (day.getUTCDay() !== 6) day.setUTCDate(day.getUTCDate()+1);
  const due = day.toISOString().slice(0,10);
  day.setUTCDate(day.getUTCDate()+2);
  const monday = day.toISOString().slice(0,10);
  const envelope = async () => ({request_id:crypto.randomUUID(),
    expected_revision:(await (await request.get(base+"/installments")).json()).revision});
  const plan = await request.post(base+"/installments",{data:{ ...await envelope(), date:due, description:tag,
    debit_account_id:expense, card_account_id:card, cash_account_id:cash, principal:60, months:2, first_due_date:due }});
  expect(plan.status()).toBe(201);
  const {id:planId,purchase_id} = await plan.json();
  const rule = await request.post(base+"/rules",{data:{description:tag, from_account_id:cash, to_account_id:card,
    amount:30,schedule:"monthly:"+Number(due.slice(-2)),start_date:due,end_date:due}});
  expect(rule.status()).toBe(201);
  const ruleId = (await rule.json()).id;
  const manual = await request.post(base+"/commitments",{data:{request_id:crypto.randomUUID(),version:0,
    due_date:due, title:"목",amount:"30"}});
  const manualId = (await manual.json()).id;
  const chooseMonth = () => page.getByLabel("조회 월").fill(month);
  try {
    await page.goto("/rules");
    await page.getByRole("link",{name:"월별 납부 일정"}).click();
    await chooseMonth();
    const group = page.locator("article").filter({hasText:tag}).filter({hasText:"중복 보류"});
    await expect(group).toContainText("할부");
    await expect(group).toContainText("반복 규칙");
    await touch(page);
    const saved = page.waitForResponse(r=>r.url().endsWith("/api/commitments"));
    await group.getByRole("button",{name:/반복 규칙/}).click();
    const {id} = await (await saved).json();
    const row = page.locator(`[data-commitment="${id}"]`);
    await expect(row).toContainText("결제일 미정");
    await page.reload();
    await chooseMonth();
    await expect(row).toHaveCount(1);
    await expect(group).toHaveCount(0);
    await expect(page.locator(`[data-commitment="${manualId}"]`)).toContainText("목");
    await expect(page.getByText("결제일 미정 미결제액",{exact:false})).toContainText("₩60");
    await expect(row).toContainText("주말");
    await page.getByLabel("주말 이월").selectOption("next_business_day");
    await expect(row).toContainText(monday);
    await page.getByLabel("주말 이월").selectOption("none");
    await expect(row).not.toContainText(monday);
    await expect(row).toContainText(due);
    await page.goto("/accounts");
    const banner = page.locator(".banner.info .badge").filter({hasText:tag});
    await expect(banner).toBeVisible();
    await page.getByRole("button",{name:"반복 규칙",exact:true}).click();
    await page.getByRole("link",{name:"월별 납부 일정"}).click();
    await chooseMonth();
    await row.getByRole("button").click();
    await touch(page);
    await page.getByLabel("거래일").fill(due);
    const posting = (await (await request.get(base+"/commitments/postings?day="+due)).json())
      .find((p:{source_rule_id:number})=>p.source_rule_id===ruleId);
    await page.getByLabel("출금 분개").selectOption(String(posting.posting_id));
    await page.getByLabel("배분 금액").fill("30");
    await page.getByRole("button",{name:"거래 연결",exact:true}).click();
    await expect(row).toContainText("미납 ₩0");
    await page.getByLabel("제목").fill(tag+"초안");
    await banner.getByRole("button",{name:"삭제"}).click();
    await expect(row).toContainText("재연결 필요");
    await expect(page.getByLabel("제목")).toHaveValue(tag+"초안");
  } finally {
    await request.delete(base+"/rules/"+ruleId);
    await request.delete(base+"/installments/"+planId,{data:await envelope()});
    await request.delete(base+"/transactions/"+purchase_id);
  }
});

test("저장 응답이 불완전해도 초안과 요청 번호를 보존한다", async ({page}) => {
  const tag = "응답" + Date.now();
  const ids: string[] = [];
  await page.route("**/api/commitments", async route => {
    ids.push(route.request().postDataJSON().request_id);
    const response = await route.fetch();
    if (ids.length === 1) await route.fulfill({json:{}});
    else await route.fulfill({response});
  });
  await page.goto("/rules/commitments");
  await page.getByLabel("제목").fill(tag);
  await page.getByLabel("예정 금액").fill("30");
  const save = page.getByRole("button",{name:"일정 저장"});
  await save.click();
  await expect(page.getByRole("status")).toContainText("저장 결과를 확인하지 못했습니다");
  await expect(page.getByLabel("제목")).toHaveValue(tag);
  await save.click();
  await expect(page.getByRole("button",{name:tag})).toHaveCount(1);
  expect(ids).toEqual([ids[0],ids[0]]);
});

test("포함 한도가 불명확한 할부는 직접 확정할 수 없다", async ({page}) => {
  await page.route("**/api/commitments?*", route => route.fulfill({json:{
    unpaid_total:"0", overdue_total:"0", unscheduled_settlement_total:"0", rows:[], cash:{},
    candidates:[{status:"pending_duplicate", token:"hold", needs_projection_decision:true, options:[
      {kind:"installment", key:"installment/17", source_id:"17", title:"가전", amount:"30", due_date:"2026-01-10"}
    ]}]
  }}));
  await page.goto("/rules/commitments");
  const group = page.locator("article").filter({hasText:"가전"});
  await expect(group.getByRole("button")).toHaveCount(0);
  await expect(group.getByRole("link", {name:"할부 관리"})).toHaveAttribute("href", "/installments");
  await touch(page);
});

test("규칙 기간 이동 후 과거 카드 청구와 할부를 월별 화면에서 직접 확정한다", async ({page, request}, info) => {
  const {tag, cash, card, expense} = await sample(request);
  const year = 2002 + info.repeatEachIndex;
  const month = year + "-01";
  const envelope = async () => ({
    request_id: crypto.randomUUID(),
    expected_revision: (await (await request.get(base + "/installments")).json()).revision,
  });
  const plan = await request.post(base + "/installments", {data: {
    ...await envelope(), date: month + "-01", description: tag, debit_account_id: expense,
    card_account_id: card, cash_account_id: cash, principal: 60, months: 2, first_due_date: month + "-10",
  }});
  expect(plan.status()).toBe(201);
  const {id: planId, purchase_id} = await plan.json();
  const body = {description: tag, from_account_id: cash, to_account_id: card,
    amount: 50, schedule: "monthly:10", start_date: month + "-10", end_date: year + "-02-10"};
  const created = await request.post(base + "/rules", {data: body});
  expect(created.status()).toBe(201);
  const {id} = await created.json();
  const generated = (await (await request.post(base + "/materialize")).json()).transactions
    .filter((t: {description: string}) => t.description === tag);
  try {
    expect(generated).toHaveLength(2);
    const rule = (await (await request.get(base + "/rules")).json()).find((r: {id: number}) => r.id === id);
    const moved = await request.put(base + "/rules/" + id, {headers: {"If-Match": rule.edit_token},
      data: {...body, start_date: year + "-03-10", end_date: year + "-04-10"}});
    expect(moved.ok()).toBeTruthy();
    await page.goto("/rules/commitments");
    await page.getByLabel("조회 월").fill(month);
    const group = page.locator("article").filter({hasText: tag}).filter({hasText: "중복 보류"});
    await expect(group.getByRole("link", {name:"할부 관리"})).toHaveCount(0);
    await expect(group.getByRole("button", {name:/할부/})).toBeVisible();
    await group.getByRole("button", {name:/반복 규칙/}).click();
    const row = page.locator("[data-commitment]").filter({hasText: tag});
    await expect(row).toContainText("미납 ₩50");
    await page.reload();
    await page.getByLabel("조회 월").fill(month);
    await expect(row).toHaveCount(1);
    await expect(page.getByRole("button", {name: new RegExp(tag + ".*확정")})).toHaveCount(0);
  } finally {
    for (const tx of generated) await request.delete(base + "/transactions/" + tx.id);
    await request.delete(base + "/rules/" + id);
    await request.delete(base + "/installments/" + planId, {data: await envelope()});
    await request.delete(base + "/transactions/" + purchase_id);
  }
});
