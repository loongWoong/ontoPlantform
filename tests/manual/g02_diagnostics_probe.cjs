const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid, timeoutWid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1100}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/operations');
    await page.getByRole('tab', {name: '故障诊断', exact: true}).click();
    await page.getByText('故障诊断 · 只读观测', {exact: true}).waitFor();
    await page.locator('[data-diagnostic-freshness]').waitFor();
    const text = await page.locator('body').innerText();
    for (const wanted of [
      '查询耗时与源端请求', '规则执行', '动作失败', '数据新鲜度',
      'Vehicle.nope', 'FunctionNotFound',
      '评估对象 2', '命中 2', '主数据投影', '交易库',
      '最近 1 小时', '超时演练定位',
    ]) assert.ok(text.includes(wanted), `missing diagnostics text: ${wanted}`);
    console.log('G02 browser: standard workspace diagnostics shows rule work, failed action and projection freshness');

    await page.goto(url + '/#/w/' + encodeURIComponent(timeoutWid) + '/operations?tab=diagnostics');
    await page.getByText('故障诊断 · 只读观测', {exact: true}).waitFor();
    const timeout = page.locator('[data-diagnostic-timeout]');
    await timeout.waitFor();
    const timeoutText = await timeout.innerText();
    for (const wanted of [
      '最近一次查询超时', '实时清分核对 / route', 'query_source_timeout',
      '可重试：是', '失败步骤', 'PassRecord', 'passes', '根查询',
    ]) assert.ok(timeoutText.includes(wanted), `missing timeout drill text: ${wanted}`);
    const sources = page.locator('[data-diagnostic-source-requests] tbody tr');
    await page.waitForFunction(() => document.querySelectorAll('[data-diagnostic-source-requests] tbody tr').length === 3);
    assert.equal(await sources.count(), 3);
    const sourceText = await page.locator('[data-diagnostic-source-requests]').innerText();
    for (const wanted of ['passes', 'gantries', 'sections', 'enters → has_gantry', 'sqlite', 'static'])
      assert.ok(sourceText.includes(wanted), `missing source request text: ${wanted}`);
    console.log('G02 browser: timeout drill points to PassRecord/passes root step; successful query shows 3 source requests with latency');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-5000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
