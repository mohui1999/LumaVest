import { expect, test } from '@playwright/test';

test('renders a stock chart and quote, then restores both from session history', async ({ page }) => {
  const browserErrors = [];
  page.on('pageerror', (error) => browserErrors.push(error.message));

  const healthResponse = await page.request.get('/api/health');
  expect(healthResponse.ok()).toBeTruthy();
  expect(await healthResponse.json()).toMatchObject({
    ok: true,
    llmConfigured: true,
    lasp: { ok: true },
  });

  await page.goto('/');
  const prompt = page.getByPlaceholder('输入问题，或按住麦克风说话…');
  const send = page.getByRole('button', { name: '发送', exact: true });
  const newSession = page.waitForResponse((response) =>
    response.url().endsWith('/api/agent/sessions') && response.request().method() === 'POST');
  await page.getByRole('button', { name: '新建分析任务' }).click();
  const session = await newSession;
  expect(session.ok()).toBeTruthy();

  const trendQuery = '查看 AAPL 最近一个月的股价走势';
  await prompt.fill(trendQuery);
  await send.click();
  const chart = page.getByText('AAPL 股价走势', { exact: true });
  await expect(chart).toBeVisible();
  await expect(page.locator('.recharts-line-curve')).toBeVisible();
  await expect(send).toBeVisible();

  const quoteQuery = '查看 AAPL 的实时行情';
  await prompt.fill(quoteQuery);
  await prompt.press('Enter');
  const quote = page.locator('.market-overview-item').filter({ hasText: 'AAPL' });
  await expect(quote).toContainText('120.5');
  await expect(send).toBeVisible();

  await page.reload();
  await expect(page.getByText(trendQuery, { exact: true })).toBeVisible();
  await expect(page.getByText(quoteQuery, { exact: true })).toBeVisible();
  await expect(chart).toBeVisible();
  await expect(quote).toContainText('120.5');
  expect(browserErrors).toEqual([]);
});

test('opens the data workspace on a fresh local database', async ({ page }) => {
  await page.goto('/');
  const dataTab = page.getByRole('tab', { name: '数据', exact: true });
  const portfolio = page.waitForResponse((response) =>
    new URL(response.url()).pathname === '/api/backend/portfolio/us/data');
  await dataTab.click();
  expect((await portfolio).ok()).toBeTruthy();
  await expect(dataTab).toHaveAttribute('aria-selected', 'true');
  await expect(page.getByRole('heading', { name: '开始建立你的本地投资档案' })).toBeVisible();
  await page.getByRole('tab', { name: '投研', exact: true }).click();
  await expect(page.getByPlaceholder('输入问题，或按住麦克风说话…')).toBeVisible();
});
