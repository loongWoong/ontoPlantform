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
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state');
    await page.getByRole('button', {name: '查询外部对象', exact: true}).click();
    const select = page.getByLabel('应用查询', {exact: true});
    const option = await select.locator('option').filter({hasText: 'vehicles_ext'}).getAttribute('value');
    await select.selectOption(option);
    await page.getByRole('button', {name: '查询并生成视图', exact: true}).click();
    await page.getByRole('button', {name: '按业务主键合并运行时', exact: true}).click();
    const result = page.locator('[data-unified-result]');
    await result.waitFor();
    const text = await result.innerText();
    for (const wanted of [
      '统一读取 · 原始 4 → 去重 2', '身份字段 code', '重复组 2',
      '已合并 2', '冲突 0', '运行时（2）', 'vehicles_ext（2）',
      '以调用方给出的路径顺序为准', 'C001', 'Vehicle/V001',
      'runtime + virtual', 'preferred_path_same_identity',
    ]) assert.ok(text.includes(wanted), `missing unified result: ${wanted}`);
    assert.equal(await result.locator('tbody tr').count(), 2);
    console.log('Q01 browser: unified read merges 4 path rows into 2 business keys with provenance and selection reason');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-5000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
