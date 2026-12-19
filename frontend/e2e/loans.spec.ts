import { expect, test as sharedTest, type APIRequestContext, type Page } from './test';
import { withLedger } from './withLedger';

const test = sharedTest.extend<{ base: string }>({
  base: async ({ page }, use, info) => withLedger(page, info.outputPath('loans.db'), 'empty', use),
});
const path = '/accounts/reconciliation/loans';
test.use({ viewport: { width: 390, height: 844 }, hasTouch: true });

async function touch(page: Page) {
  const small = await page.locator('a:visible, button:visible, input:visible, select:visible, summary:visible').evaluateAll(nodes =>
    nodes.flatMap(node => {
      const { width, height } = node.getBoundingClientRect();
      return width < 44 || height < 44 ? [[node.outerHTML.slice(0, 90), width, height]] : [];
    }));
  expect(small).toEqual([]);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
}

async function setup(request: APIRequestContext, base: string) {
  async function post(url: string, data: object) {
    const response = await request.post(base + url, { data });
    expect(response.ok(), await response.text()).toBeTruthy();
    return response.json();
  }
  const tag = '계약' + crypto.randomUUID().slice(0, 8);
  const account = async (type: string) => (await post('/accounts', { type, name: tag + type })).id;
  const debt = await account('liability'), bank = await account('asset'), expense = await account('expense');
  const contract = { action: 'contract', name: tag, account_id: debt, opening_principal: '80', credit_limit: '120' };
  return { tag, debt, bank, expense, contract, post };
}

test('최신본과 초안 비교, 저장 중 전환 차단, 시간 초과와 잘못된 응답 복구', async ({ page, request, base }) => {
  const { contract, tag, post } = await setup(request, base);
  const first = await post('/loans', { request_id: crypto.randomUUID(), version: 0, change: contract });
  await page.addInitScript(() => {
    const timeout = AbortSignal.timeout.bind(AbortSignal);
    AbortSignal.timeout = ms => timeout(ms === 15000 ? 800 : ms);
  });
  const url = `${path}?id=${first.id}`;
  await page.goto(url);
  await page.getByText('계약 수정').click();
  await page.getByLabel('계약명').fill(tag + '수정');
  await post('/loans', { ...first, request_id: crypto.randomUUID(), change: { ...contract, credit_limit: '200' } });
  await page.getByText('저장', { exact: true }).click();
  await expect(page.getByText(/최신본 ·/)).toContainText('한도 200');
  await expect(page.getByLabel('계약명')).toHaveValue(tag + '수정');
  await expect(page.getByLabel('한도', { exact: true })).toHaveValue('200');
  const attempts: string[] = [];
  let release!: () => void;
  const hold = new Promise<void>(resolve => { release = resolve; });
  await page.route('**/api/loans', async route => {
    attempts.push(route.request().postData()!);
    if (attempts.length === 1) {
      expect((await route.fetch({ url: base + '/loans' })).ok()).toBe(true);
      await hold;
      return route.abort();
    }
    if (attempts.length === 2) return route.fulfill({ json: {} });
    return route.fallback();
  });
  await page.getByText('최신본에 저장').click();
  try {
    await expect(page.getByText('새 계약')).toBeDisabled();
    await page.getByRole('link', { name: '잔액 대사로 돌아가기' }).click();
    await expect(page).toHaveURL(new RegExp(path));
    await expect(page.getByText(/시간이 초과/)).toBeVisible();
  } finally { release(); }
  const retry = page.getByText('같은 요청으로 다시 확인');
  await retry.click();
  await expect(page.getByText(/저장 결과를 확인하지 못했습니다/)).toBeVisible();
  await page.reload();
  await retry.click();
  await expect(page.getByRole('heading', { name: tag + '수정' })).toBeVisible();
  expect(attempts).toHaveLength(3);
  expect(new Set(attempts).size).toBe(1);
  await page.route('**/api/loans?*', route => route.fulfill({ json: { accounts: [], loans: [null] } }));
  await page.reload();
  await expect(page.getByRole('alert')).toContainText('응답');
  await touch(page);
  await page.getByText('잔액 대사로 돌아가기').click();
  await expect(page.getByRole('heading', { name: '잔액 대사' })).toBeVisible();
});

test('배너 삭제와 원거래 정정은 초안과 배분 기록을 보존하고 재연결을 요구한다', async ({ page, request, base }) => {
  const { tag, debt, bank, contract, post } = await setup(request, base);
  const date = '2010-01-15';
  const rule = await post('/rules', { description: tag, from_account_id: bank, to_account_id: debt,
    amount: 10, schedule: 'monthly:15', start_date: date, end_date: date });
  let replacement: number | undefined;
  try {
    await page.goto('/accounts');
    const banner = page.locator('.banner.info .badge').filter({ hasText: tag });
    await expect(banner).toBeVisible();
    const first = await post('/loans', { request_id: crypto.randomUUID(), version: 0, change: contract });
    const report = await (await request.get(base + '/loans?as_of_date=' + date)).json();
    const source = report.postings.find((entry: { account_id: number }) => entry.account_id === debt);
    await post('/loans', { ...first, request_id: crypto.randomUUID(), change: { action: 'allocate',
      kind: 'regular_principal', allocated_amount: '10', posting_id: source.posting_id,
      transaction_id: source.transaction_id, transaction_version: source.transaction_version } });
    await page.getByRole('link', { name: '잔액 대사' }).click();
    await page.getByLabel('대사 계정').selectOption(String(debt));
    await expect(page.locator('.loan-account')).toContainText('미배분 잔액 −₩80');
    await touch(page);
    await page.getByRole('link', { name: '대출 계약' }).click();
    await expect(page.locator('main')).toContainText('기말 원금 ₩70');
    await page.getByText('계약 수정').click();
    await page.getByLabel('계약명').fill(tag + '초안');
    await touch(page);
    await banner.getByRole('button', { name: '삭제' }).click();
    await expect(page.locator('main')).toContainText('기말 원금 ₩80');
    await expect(page.getByLabel('계약명')).toHaveValue(tag + '초안');
    await page.getByText('취소', { exact: true }).click();
    await expect(page.getByText(/재연결 필요/)).toBeVisible();
    const created = await post('/transactions', { date, description: tag + '대체',
      postings: [{ account_id: debt, amount: 10 }, { account_id: bank, amount: -10 }] });
    replacement = created.id;
    await page.reload();
    await page.getByRole('button', { name: '재연결' }).click();
    const postings = page.getByRole('combobox', { name: '실제 분개' });
    await postings.selectOption((await postings.locator('option').filter({ hasText: tag + '대체' }).getAttribute('value'))!);
    await page.getByText('저장', { exact: true }).click();
    await expect(page.locator('main')).toContainText('기말 원금 ₩70');
    const tx = await (await request.get(base + '/transactions/' + replacement)).json();
    const updated = await request.put(base + '/transactions/' + replacement, { data: {
      date, description: tag + '정정', memo: '', tags: [], expected_version: tx.version, request_id: crypto.randomUUID(),
      postings: tx.postings.map(({ account_id, amount, posting_id }: Record<string, number>) => ({ account_id, amount, posting_id })) } });
    expect(updated.ok(), await updated.text()).toBeTruthy();
    await page.reload();
    await expect(page.locator('main')).toContainText('기말 원금 ₩80');
    await expect(page.getByText(/재연결 필요/)).toBeVisible();
  } finally {
    if (replacement) await request.delete(base + '/transactions/' + replacement);
    await request.delete(base + '/rules/' + rule.id);
  }
});

test('명세 차이와 금리 경계, 배분 한도, 월 실적 및 읽기 전용 재진입', async ({ page, request, base }, info) => {
  const { tag, debt, bank, expense, contract, post } = await setup(request, base);
  const month = `${1960 + info.repeatEachIndex}-04`;
  const ids: number[] = [];
  const transfer = async (from: number, to: number, amount: number, date = month + '-02') => {
    const result = await post('/transactions', { description: tag + amount, date,
      postings: [{ account_id: from, amount: -amount }, { account_id: to, amount }] });
    ids.push(result.id);
  };
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  const field = (name: string) => ['부채 계정','구분','실제 분개','연결 명세'].includes(name)
    ? page.getByRole('combobox', { name, exact: true }) : page.getByLabel(name, { exact: true });
  const save = async () => {
    await touch(page);
    await button('저장').click();
    await expect(button('저장')).toHaveCount(0);
    await expect(page.getByRole('heading', { name: tag, exact: true })).toBeVisible();
  };
  try {
    await transfer(debt, bank, 100, '1950-03-01');
    await transfer(debt, bank, 20);
    await transfer(bank, debt, 10);
    await transfer(bank, debt, 5);
    await transfer(bank, expense, 2);
    await transfer(bank, debt, 90, month + '-03');
    await post('/allocations', { request_id: crypto.randomUUID(), version: 0, month,
      purpose: 'debt_principal', account_ids: [debt], target_amount: '15' });
    const actual = async () => (await (await request.get(base + '/allocations?month=' + month)).json()).rows.debt_principal.actual;
    expect(await actual()).toBe('105');
    const ledger = async () => (await request.get(base + '/transactions')).json();
    const before = await ledger();
    const writes: string[] = [];
    page.on('request', request => { if (request.method() === 'POST' && new URL(request.url()).pathname !== '/api/loans') writes.push(request.url()); });
    await page.goto('/accounts/reconciliation');
    const link = page.getByRole('link', { name: '대출 계약' });
    await expect(link).toBeVisible({ timeout: 3000 });
    await touch(page);
    await page.reload();
    await link.click();
    await field('기준일').fill(month + '-30');
    await button('새 계약').click();
    await field('계약명').fill(tag);
    await field('부채 계정').selectOption(String(debt));
    await field('기초 원금').fill('80');
    await field('한도').fill('120');
    await save();
    for (const [day, rate] of [['01','3'],['15','4'],['15','5']]) {
      await button('금리 추가').click();
      await field('적용일').fill(month + '-' + day);
      await field('연이율 (%)').fill(rate);
      if (rate !== '5') await save();
      else {
        await button('저장').click();
        await expect(page.getByRole('alert')).toContainText('같은 적용일');
        await button('취소').click();
      }
    }
    await field('기준일').fill(month + '-14');
    await expect(page.getByText('적용 연이율 3%')).toBeVisible();
    await field('기준일').fill(month + '-15');
    await expect(page.getByText('적용 연이율 4%')).toBeVisible();
    await field('기준일').fill(month + '-30');
    await button('명세 추가').click();
    await field('명세 잔액').fill('86');
    await save();
    for (const [kind, amount, error] of [['인출','20'],['정기 원금','10'],['추가 원금','5'],['이자','2'],
      ['추가 원금','90','잔여 원금'],['정기 원금','10','분개 금액']]) {
      await button('분개 연결').click();
      await field('구분').selectOption({ label: kind });
      const option = field('실제 분개').locator('option').filter({ hasText: tag + amount + ' ' });
      await field('실제 분개').selectOption((await option.getAttribute('value'))!);
      await field('배분 금액').fill(amount);
      await field('연결 명세').selectOption(month + '-30');
      if (!error) await save();
      else {
        await button('저장').click();
        await expect(page.getByRole('alert')).toContainText(error);
        await button('취소').click();
      }
    }
    await post('/loans', { request_id: crypto.randomUUID(), version: 0,
      change: { ...contract, name: tag + '둘째', opening_principal: '20' } });
    await page.reload();
    for (const text of ['기말 원금 ₩85','이자 비용 ₩2','한도 잔여 ₩35','계정 원장 부채 잔액 ₩15','소속 계약 기말 원금 합계 ₩105','미배분 잔액 −₩90']) {
      await expect(page.locator('main')).toContainText(text);
    }
    await page.getByText(/차이 −₩1/).click();
    await expect(page.locator('details[open]').filter({ has: page.getByText(/차이 −₩1/) })).toContainText(tag + '10');
    await touch(page);
    await page.getByText('잔액 대사로 돌아가기').click();
    await page.getByLabel('대사 계정').selectOption(String(debt));
    await page.getByLabel('마감일', { exact: true }).fill(month + '-30');
    await expect(page.locator('.loan-account')).toContainText('소속 계약 기말 원금 합계 ₩105');
    await expect(page.locator('.loan-account')).toContainText('미배분 잔액 −₩90');
    expect(await actual()).toBe('105');
    expect(await ledger()).toEqual(before);
    expect(writes).toEqual([]);
  } finally {
    for (const id of ids) await request.delete(base + '/transactions/' + id);
  }
});

test('명세일 이후 상환은 기준일을 바꿔 편집하고 그룹화된 계약은 말단 계정으로 이전해 재연결한다', async ({ page, request, base }) => {
  const { tag, debt, bank, contract, post } = await setup(request, base);
  const statement = '2026-01-31', date = '2026-02-05';
  const paid = await post('/transactions', { description: tag, date,
    postings: [{ account_id: debt, amount: 10 }, { account_id: bank, amount: -10 }] });
  const button = (name: string) => page.getByRole('button', { name, exact: true });
  try {
    const first = await post('/loans', { request_id: crypto.randomUUID(), version: 0, change: contract });
    const next = await post('/loans', { ...first, request_id: crypto.randomUUID(), change: {
      action: 'statement', statement_date: statement, statement_balance: '80' } });
    const tx = await (await request.get(base + '/transactions/' + paid.id)).json();
    const posting = tx.postings.find((row: { account_id: number }) => row.account_id === debt);
    await post('/loans', { ...next, request_id: crypto.randomUUID(), change: { action: 'allocate',
      kind: 'regular_principal', allocated_amount: '10', statement_date: statement, posting_id: posting.posting_id,
      transaction_id: paid.id, transaction_version: tx.version } });
    await page.goto(`${path}?id=${first.id}&date=${statement}`);
    const details = page.locator('.loans details');
    await details.locator('summary').click();
    await expect(details).toContainText('기준일 이후 거래');
    await expect(details).toContainText('기준일을 변경해 편집');
    await expect(details).not.toContainText(/재연결 필요|변경됨|바뀌었습니다/);
    await expect(details.getByRole('button', { name: /배분 수정|재연결/ })).toHaveCount(0);
    await touch(page);
    await page.getByLabel('기준일', { exact: true }).fill(date);
    const entries = page.getByRole('article').filter({ hasText: '기준일까지의 분개 배분' });
    await entries.getByRole('button', { name: '배분 수정' }).click();
    await expect(button('저장')).toBeEnabled();
    await button('취소').click();

    const child = await post('/accounts', { type: 'liability', name: tag + '자녀', parent_id: debt });
    await page.getByRole('link', { name: '잔액 대사로 돌아가기' }).click();
    await page.getByLabel('마감일', { exact: true }).fill(date);
    const parent = page.locator('.loan-transfer').filter({ hasText: tag + 'liability' });
    await expect(parent).toContainText('계정 그룹화됨');
    await expect(parent).toContainText('소속 계약 기말 원금 합계 ₩70');
    await touch(page);
    await post(`/accounts/${debt}/reclassify-direct?to=${child.id}`, {});
    await parent.getByRole('link', { name: tag }).click();
    await expect(page.locator('.loans')).toContainText('말단 부채 계정으로 이전');
    await expect(button('분개 연결')).toBeDisabled();
    await button('계약 수정').click();
    await expect(button('저장')).toBeDisabled();
    await page.getByRole('combobox', { name: '부채 계정' }).selectOption(String(child.id));
    await touch(page);
    await button('저장').click();
    await expect(page.locator('.loan-account')).toContainText(tag + '자녀');
    await entries.getByRole('button', { name: '재연결' }).click();
    const options = page.getByRole('combobox', { name: '실제 분개' });
    await options.selectOption((await options.locator('option').filter({ hasText: tag }).getAttribute('value'))!);
    await button('저장').click();
    await expect(page.locator('.loan-account')).toContainText('소속 계약 기말 원금 합계 ₩70');
    await expect(entries).not.toContainText('재연결 필요');
    await touch(page);
  } finally {
    await request.delete(base + '/transactions/' + paid.id);
  }
});
