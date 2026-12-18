import { test, expect } from './test';
import { withLedger } from './withLedger';

test('목돈 조달, 지급 배분, 소명과 원거래 삭제 확인', async ({ page, request }, info) => {
  await withLedger(page, info.outputPath('projects.db'), 'empty', async (base) => {
    const bank = await (await request.post(base + '/accounts', { data: { name: '합성통장', type: 'asset' } })).json();
    const cost = await (await request.post(base + '/accounts', { data: { name: '비용', type: 'expense' } })).json();
    const txn = await (
      await request.post(base + '/transactions', {
        data: {
          date: '2026-01-02',
          description: '계약',
          postings: [
            { account_id: bank.id, amount: -40 },
            { account_id: cost.id, amount: 40 },
          ],
        },
      })
    ).json();
    let writes = 0;
    page.on('request', (r) => {
      if (r.url().includes('/api/materialize')) writes++;
    });
    await page.setViewportSize({ width: 390, height: 844 });
    await page.goto('/transactions');
    await page.getByRole('link', { name: '목돈 프로젝트' }).click({ timeout: 5000 });
    const button = (name: string) => page.getByRole('button', { name, exact: true });
    await page.getByLabel('프로젝트 이름').fill('새집');
    for (const [i, name, amount] of [
      [0, '예금', '60'],
      [1, '적금', '30'],
    ] as const) {
      await button('조달원 추가').click();
      await page.getByLabel('조달원 이름').nth(i).fill(name);
      await page.getByLabel('한도 (원)').nth(i).fill(amount);
      await page.getByLabel(name + ' 배정액').fill(amount);
    }
    await page.getByLabel('단계 이름').fill('계약금');
    await page.getByLabel('마감일').fill('2026-01-31');
    await page.getByLabel('필요액 (원)').fill('100');
    await button('프로젝트 저장').click();
    await expect(page.getByText('계획 부족 10원')).toBeVisible();
    await button('실제').click();
    await button('지급 추가').click();
    await page.getByLabel('출금 분개').selectOption({ index: 1 });
    await page.getByLabel('지급액 (원)').fill('40');
    await button('프로젝트 저장').click();
    await expect(page.getByText('남은 지급액 60원')).toBeVisible();
    await button('소명').click();
    await expect(page.getByText('소명 누락 1건')).toBeVisible();
    await page.getByLabel('자금 출처').fill('예금');
    await page.getByLabel('사용 용도').fill('계약');
    await page.getByLabel('증빙 참조').fill('A-1');
    await button('프로젝트 저장').click();
    await expect(page.getByText('소명 누락 0건')).toBeVisible();
    await request.delete(base + '/transactions/' + txn.id);
    await page.reload();
    await expect(page.getByText(/원거래 재확인/).first()).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(390);
    expect(writes).toBe(0);
  });
});
