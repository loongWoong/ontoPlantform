const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state');
    await page.getByRole('button', {name: '查询外部对象', exact: true}).click();
    const select = page.getByLabel('应用查询', {exact: true});
    const option = select.locator('option').filter({hasText: 'route'});
    await select.selectOption(await option.getAttribute('value'));
    for (const [key, value] of Object.entries({
      plate: '鲁A12345', start: '2026-11-01', end: '2026-11-05',
    })) await page.getByLabel(key, {exact: true}).fill(value);
    await page.getByRole('button', {name: '查询并生成视图', exact: true}).click();
    const warning = page.locator('[data-unresolved-targets]').first();
    await warning.waitFor();
    assert.equal(await warning.getAttribute('data-unresolved-targets'), '1');
    assert.match(await warning.innerText(), /PassRecord\/P001/);
    console.log('O03 browser: missing expansion target is reported with its source reference');
    await page.getByRole('button', {name: /P006/}).click();
    await page.locator('summary').filter({hasText: 'Gantry / G-A1'}).click();
    await page.locator('summary').filter({hasText: 'Section / SEC-A'}).click();
    await page.getByText(/rate_per_km/).first().waitFor();
    console.log('O03 browser: remaining two-hop cross-source path still expands after a missing sibling');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-3000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
