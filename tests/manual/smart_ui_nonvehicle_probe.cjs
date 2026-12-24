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
    await frame.getByText('产品画像', {exact: true}).waitFor();
    const initial = await frame.locator('body').innerText();
    assert.match(initial, /咖啡豆/);
    assert.doesNotMatch(initial, /车牌|通行费|收费站/);
    assert.doesNotMatch(initial, /EventTimeline|GeoMap|ActionPanel/);
    console.log('V05 browser: Product sample renders its own identity, labels and facts without vehicle copy or unsupported panels');

    await frame.getByLabel('业务提问').fill('价格低于 1 的产品，用表格展示');
    await frame.getByRole('button', {name: '生成视图', exact: true}).click();
    const table = frame.locator('.panel-table');
    await table.waitFor();
    await table.getByText('没有可展示的记录', {exact: true}).waitFor();
    const tableText = await table.innerText();
    assert.match(tableText, /0\/0 条/);
    assert.match(tableText, /DATATABLE/i);
    assert.doesNotMatch(tableText, /咖啡豆|茶叶|杯子/);
    console.log('V05 browser: an empty filtered result is shown as 0 rows, not filled with unrelated or fabricated records');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url(), (await frame.locator('body').innerText().catch(() => '')).slice(-2000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
