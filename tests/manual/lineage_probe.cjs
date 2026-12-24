const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1050}});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/metrics');
    await page.getByRole('heading', {name: '业务指标', exact: true}).waitFor();
    await page.locator('tr').filter({hasText: 'vehicle_balance_total'})
      .getByRole('button', {name: '评估', exact: true}).click();
    await page.getByRole('heading', {name: '指标详情 · 车辆余额合计', exact: true}).waitFor();
    await page.getByRole('button', {name: '计算指标', exact: true}).click();
    const metricResult = page.locator('[data-metric-result]');
    await metricResult.waitFor();
    await page.getByRole('button', {name: '查看血缘', exact: true}).click();
    let lineage = page.getByRole('dialog').filter({hasText: '指标血缘 · 车辆余额合计'});
    await lineage.getByRole('heading', {name: '指标血缘 · 车辆余额合计', exact: true}).waitFor();
    await lineage.getByText(/主数据投影 \/ vehicles/).first().waitFor();
    let text = await lineage.innerText();
    for (const wanted of [
      '主数据投影 / vehicles', '交易库 · static', 'sum(Vehicle.balance)',
      '字段映射', 'balance → balance', '主数据投影', '数据源', 'vehicles',
      '查询条件', '读取时间', '最近同步', '时间与范围',
    ]) assert.ok(text.includes(wanted), `missing metric lineage text: ${wanted}`);
    assert.match(text, /\b120\b/);
    console.log('R04 browser: metric value traces to formula, object, mapping, source asset and read time');
    await lineage.getByRole('button', {name: '关闭血缘', exact: true}).click();
    await lineage.waitFor({state: 'detached'});

    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state?type=Vehicle&ref=Vehicle%2FV001');
    await page.getByRole('dialog').getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    await page.getByRole('button', {name: '查看 balance 血缘', exact: true}).click();
    lineage = page.getByRole('dialog').filter({hasText: '属性血缘 · Vehicle.balance'});
    await lineage.getByRole('heading', {name: '属性血缘 · Vehicle.balance', exact: true}).waitFor();
    await lineage.getByText(/主数据投影 \/ vehicles/).first().waitFor();
    text = await lineage.innerText();
    for (const wanted of [
      '主数据投影 → vehicles', '交易库', 'balance → balance', '引用此属性的指标',
      '车辆余额合计 · v1', '查询条件', '读取时间', '主数据投影 / vehicles',
    ]) assert.ok(text.includes(wanted), `missing property lineage text: ${wanted}`);
    console.log('R04 browser: property lineage links field mapping, source asset, metric references and read time');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-3500));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
