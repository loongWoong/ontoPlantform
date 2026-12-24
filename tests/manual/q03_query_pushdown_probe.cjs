const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1050}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  async function fillAndRun(alias, expected) {
    const select = page.getByLabel('应用查询', {exact: true});
    const option = await select.locator('option').filter({hasText: alias}).getAttribute('value');
    await select.selectOption(option);
    for (const [key, value] of Object.entries({
      start: '2026-11-01', end: '2026-11-05',
    })) await page.getByLabel(key, {exact: true}).fill(value);
    await page.getByRole('button', {name: '查询并生成视图', exact: true}).click();
    await expected();
  }
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state');
    await page.getByRole('button', {name: '查询外部对象', exact: true}).click();
    await fillAndRun('pass_stats', async () => {
      const aggregate = page.locator('[data-query-aggregate]');
      await aggregate.waitFor();
      const text = await aggregate.innerText();
      const lower = text.toLowerCase();
      for (const wanted of ['源端聚合结果', '鲁A12345', 'row_count', 'total_fee',
        'avg_fee', '91.5', '45.75'])
        assert.ok(lower.includes(wanted.toLowerCase()), `missing aggregate result: ${wanted}`);
      await page.getByText('读取来源与执行计划', {exact: false}).first().click();
      const plan = await page.locator('[data-query-plan]').innerText();
      assert.match(plan, /计划 aggregate/);
      assert.match(plan, /group_by plate/);
      const pushdown = await page.locator('[data-query-pushdown]').allInnerTexts();
      assert.ok(pushdown.some(t => t.includes('aggregate=source')
        && t.includes('sort=source') && t.includes('pagination=source')
        && t.includes('filter=source')), pushdown.join('\n'));
      console.log('Q03 browser: aggregate result table and source pushdown plan render for SQLite');
    });
    await fillAndRun('sorted_passes', async () => {
      await page.getByText('读取来源与执行计划', {exact: false}).first().click();
      await page.locator('[data-query-plan]').waitFor();
      const body = await page.locator('body').innerText();
      assert.ok(body.includes('按 fee 降序'), 'missing descending sort plan text');
      assert.ok(body.includes('已截断'), 'missing truncation indicator');
      assert.ok(body.includes('第 1 页 · 3 条主记录'), 'missing sorted result count');
      console.log('Q03 browser: source-side sort shows fee descending and truncation');
    });
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-5000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
