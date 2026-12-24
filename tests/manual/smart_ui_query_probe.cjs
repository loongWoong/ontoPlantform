const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1100}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const frame = page.frameLocator('iframe.smartui-frame');
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/smartui');
    await frame.getByLabel('业务提问').waitFor();
    await frame.getByLabel('业务提问').fill(
      '2026-01-01 至 2026-01-01 金额大于 15 的订单，按 region 对比订单金额合计，' +
      '按金额从高到低排序，前 1 条，用表格展示');
    await frame.getByRole('button', {name: '生成视图', exact: true}).click();
    const tablePanel = frame.locator('.panel-table');
    await tablePanel.waitFor();
    await tablePanel.getByText('south', {exact: true}).waitFor();
    const tableText = await tablePanel.innerText();
    assert.match(tableText, /DATATABLE/i);
    assert.match(tableText, /所属区域/);
    assert.match(tableText, /金额合计/);
    assert.match(tableText, /south/);
    assert.match(tableText, /30\.00/);
    assert.match(tableText, /1\/2 条/);
    assert.doesNotMatch(tableText, /north/);
    console.log('V03 browser: typed time/filter/group/metric/sort/limit drives one real table row from five objects');

    await frame.getByTitle('打开编译链路').click();
    await frame.getByText('RESOLUTION PATH', {exact: true}).waitFor();
    const trace = await frame.locator('body').innerText();
    assert.match(trace, /查询下推：statistics -> DataTable/);
    assert.match(trace, /过滤 amount gt 15\.0, ordered_at gte 2026-01-01, ordered_at lt 2026-01-02/);
    assert.match(trace, /分组 region/);
    assert.match(trace, /指标 sum\(amount\)/);
    assert.match(trace, /排序 amount desc/);
    assert.match(trace, /前 1 条/);
    console.log('V03 browser: compile trace proves time range, filter, group, metric, sort and limit reached the query');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url(), (await frame.locator('body').innerText().catch(() => '')).slice(-2500));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
