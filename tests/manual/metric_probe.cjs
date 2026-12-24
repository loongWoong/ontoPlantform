const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
const AT = '2026-01-01T10:10:00+00:00';

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1000}});
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/metrics');
    await page.getByRole('heading', {name: '业务指标', exact: true}).waitFor();
    await page.getByText('还没有业务指标', {exact: true}).waitFor();
    await page.getByRole('button', {name: '新建指标', exact: true}).first().click();
    const drawer = page.getByRole('dialog');
    await drawer.waitFor();

    // Saving an empty form must not consume a version.
    await drawer.getByRole('button', {name: '保存指标', exact: true}).click();
    await drawer.getByText('名称和来源对象必填', {exact: true}).waitFor();

    await drawer.getByLabel('指标标识', {exact: true}).fill('order_amount');
    await drawer.getByLabel('指标名称', {exact: true}).fill('订单金额');
    await drawer.getByLabel('指标说明', {exact: true}).fill('最近 15 分钟订单金额');
    await drawer.getByLabel('来源对象', {exact: true}).selectOption({label: 'Order'});
    await drawer.getByLabel('聚合方式', {exact: true}).selectOption({label: '求和'});
    await drawer.getByLabel('来源属性', {exact: true}).selectOption({label: 'amount · number'});
    await drawer.getByLabel('单位', {exact: true}).fill('CNY');
    await drawer.getByLabel('精度', {exact: true}).fill('0');
    await drawer.getByLabel('维度 region', {exact: true}).check();
    await drawer.getByLabel('时间字段', {exact: true}).selectOption({label: 'ordered_at · datetime'});
    await drawer.getByLabel('时间窗口', {exact: true}).fill('600');
    await drawer.getByRole('button', {name: '保存指标', exact: true}).click();
    await drawer.waitFor({state: 'detached'});
    await page.getByRole('heading', {name: '指标详情 · 订单金额', exact: true}).waitFor();

    await page.getByLabel('评估时刻', {exact: true}).fill(AT);
    await page.getByRole('button', {name: '计算指标', exact: true}).click();
    const result = page.locator('[data-metric-result]');
    await result.waitFor();
    assert.match(await result.innerText(), /30 CNY/);
    await result.getByText('sum(Order.amount) group by region where ordered_at in last 600s', {exact: true}).waitFor();
    for (const label of ['对象 5', '参与 3', '取值 2', '空值 1', '窗口外 1', '缺时间 1'])
      await result.getByText(label, {exact: true}).waitFor();
    const north = result.locator('tr').filter({hasText: 'north'});
    await north.getByText('30 CNY', {exact: true}).waitFor();
    await result.locator('tr').filter({hasText: 'south'}).getByText('0 CNY', {exact: true}).waitFor();
    console.log('R01 browser: visual metric definition computes window, null handling and groups');

    // Editing produces a new version; the old version stays evaluable.
    await page.locator('tr').filter({hasText: 'order_amount'})
      .getByRole('button', {name: '编辑指标 订单金额', exact: true}).click();
    const versionDrawer = page.getByRole('dialog');
    await versionDrawer.getByLabel('精度', {exact: true}).fill('1');
    await versionDrawer.getByLabel('空值处理', {exact: true}).selectOption({label: '空值按 0'});
    await versionDrawer.getByRole('button', {name: '保存指标', exact: true}).click();
    await versionDrawer.waitFor({state: 'detached'});
    await page.waitForFunction(() => {
      const select = document.querySelector('select[aria-label="评估版本"]');
      return select && select.value === '2';
    });
    await page.getByRole('button', {name: '计算指标', exact: true}).click();
    await result.locator('strong').filter({hasText: '30.0 CNY'}).waitFor();
    await result.getByText('null/missing as 0', {exact: false}).waitFor();

    await page.getByLabel('评估版本', {exact: true}).selectOption('1');
    await page.getByRole('button', {name: '计算指标', exact: true}).click();
    await result.locator('strong').filter({hasText: '30 CNY'}).waitFor();
    await page.locator('tr').filter({hasText: 'order_amount'})
      .getByText('v2', {exact: true}).waitFor();
    console.log('R01 browser: edit creates v2 and old v1 remains recomputable');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url(), (await page.locator('body').innerText()).slice(-1100));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
