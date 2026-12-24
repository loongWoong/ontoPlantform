const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid, parentGid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

const gidOf = page => page.evaluate(() => {
  const qs = location.hash.includes('?') ? location.hash.slice(location.hash.indexOf('?') + 1) : '';
  return new URLSearchParams(qs).get('generation');
});

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1550, height: 1100}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/aiview?tab=studio&generation=' + parentGid);
    await page.getByText('单组件局部修改', {exact: true}).waitFor();
    const component = page.getByLabel('选择组件', {exact: true});
    await component.selectOption('statistics');
    await page.getByLabel('组件标题', {exact: true}).fill('余额治理表');
    await page.getByLabel('组件选项 JSON', {exact: true}).fill(JSON.stringify({
      chartType: 'table', display: 'table',
      columns: ['plate', 'balance'], limit: 5,
    }));
    await page.getByRole('button', {name: '预览差异', exact: true}).click();
    const preview = page.locator('[data-local-edit-preview]');
    await preview.waitFor();
    assert.match(await preview.innerText(), /余额治理表/);
    assert.match(await preview.innerText(), /statistics\.options/);
    assert.equal(await gidOf(page), parentGid);
    console.log('V04 browser: single component preview shows title/options diff and creates no version yet');

    await page.getByRole('button', {name: '应用局部修改', exact: true}).click();
    await page.waitForFunction(previous => {
      const qs = location.hash.includes('?') ? location.hash.slice(location.hash.indexOf('?') + 1) : '';
      return new URLSearchParams(qs).get('generation') !== previous;
    }, parentGid);
    const appliedGid = await gidOf(page);
    await page.getByText('局部配置 · 无模型调用', {exact: true}).first().waitFor();
    await page.getByLabel('选择组件', {exact: true}).selectOption('statistics');
    assert.equal(await page.getByLabel('组件标题', {exact: true}).inputValue(), '余额治理表');
    console.log('V04 browser: applying the patch creates a child version and the edited component remains');

    await page.getByRole('button', {name: '撤销上一版修改', exact: true}).click();
    await page.waitForFunction(previous => {
      const qs = location.hash.includes('?') ? location.hash.slice(location.hash.indexOf('?') + 1) : '';
      return new URLSearchParams(qs).get('generation') !== previous;
    }, appliedGid);
    await page.getByText('局部配置 · 无模型调用', {exact: true}).first().waitFor();
    const options = await page.getByLabel('选择组件', {exact: true}).locator('option').allInnerTexts();
    assert.ok(!options.some(text => text.includes('余额治理表')));
    console.log('V04 browser: undo restores the previous blueprint as another auditable child version');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-4000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
