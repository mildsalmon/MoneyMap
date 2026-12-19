import { test, expect } from './test';
import { withLedger } from './withLedger';

test('분할 비용 판정과 결제일 배분을 따로 저장하고 환불을 원거래에 연결한다', async ({ page, request }, info) => {
  await withLedger(page, info.outputPath('review.db'), 'empty', async (base) => {
    async function post(path: string, data: object) {
      const res = await request.post(base + path, { data });
      expect(res.ok(), await res.text()).toBeTruthy();
      return res.json();
    }
    const account = async (name: string, type: string) => (await post('/accounts', { name, type })).id;
    const bank = await account('합성 통장', 'asset'),
      card = await account('합성 카드', 'liability');
    const cost = await account('구매', 'expense'),
      fee = await account('배송', 'expense');
    const txn = async (date: string, description: string, legs: number[][]) =>
      (
        await post('/transactions', {
          date,
          description,
          postings: legs.map(([account_id, amount]) => ({ account_id, amount })),
        })
      ).id;
    const buy = await txn('2026-01-31', '월말 구매', [
      [cost, 6],
      [fee, 4],
      [card, -10],
    ]);
    const paid = await txn('2026-02-10', '결제', [
      [card, 10],
      [bank, -10],
    ]);
    await txn('2026-02-12', '반품', [
      [card, 2],
      [cost, -2],
    ]);
    let receipt = await post('/commitments', {
      request_id: crypto.randomUUID(),
      version: 0,
      title: '물품',
      amount: '10',
      due_date: '2026-01-31',
      settlement_date: '2026-02-10',
    });
    for (const [stage, id] of [
      ['payment', buy],
      ['settlement', paid],
    ] as const) {
      const entry = (
        await (await request.get(base + '/commitments?month=2026-01&as_of=2026-02-12&transaction_id=' + id)).json()
      ).postings[0];
      receipt = await post('/commitments', {
        ...receipt,
        request_id: crypto.randomUUID(),
        stage,
        transaction_id: id,
        transaction_version: entry.transaction_version,
        posting_id: entry.posting_id,
        allocated_amount: '10',
      });
    }
    let writes = 0;
    page.on('request', (r) => {
      if (r.url().includes('/api/materialize')) writes++;
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/statistics?start=2026-01-01&end=2026-01-31');
    await page.getByRole('link', { name: '지출 검토' }).click({ timeout: 5000 });
    const button = (name: string) => page.getByRole('button', { name, exact: true });
    for (const [name, state, n] of [
      ['구매', 'candidate', '후보 6원'],
      ['배송', 'excluded', '제외 4원'],
    ]) {
      await page.getByLabel(name + ' 판정').selectOption(state);
      await expect(button('조회')).toBeDisabled();
      await expect(button((name === '구매' ? '배송' : '구매') + ' 저장')).toBeDisabled();
      await page.getByLabel(name + ' 사유').fill('점검');
      await button(name + ' 저장').click();
      await expect(page.getByText(n, { exact: true })).toBeVisible();
    }
    await page.getByLabel('구매 사유').fill('초안');
    await button('수정 취소').click();
    await expect(page.getByLabel('구매 사유')).toHaveValue('점검');
    await page.getByLabel('종료일').fill('2026-02-28');
    await button('조회').click();
    await page.getByLabel('환불 원분개').selectOption({ index: 1 });
    await button('환불 연결 저장').click();
    await expect(page.getByText('후보 4원', { exact: true })).toBeVisible();
    await page.getByLabel('시작일').fill('2026-02-01');
    await page.getByLabel('날짜 기준').selectOption('settlement');
    await button('조회').click();
    await expect(page.getByText('미배분 10원', { exact: true })).toBeVisible();
    await page.getByLabel('구매 배분액').fill('6');
    await page.getByLabel('배송 배분액').fill('4');
    await button('배분 저장').click();
    await expect(page.getByText('후보 6원', { exact: true })).toBeVisible();
    await page.reload();
    await expect(page.getByText('합계 10원', { exact: true })).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    expect(writes).toBe(0);
  });
});
