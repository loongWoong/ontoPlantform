const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 950}});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const filterValues = () => page.locator('.r.filter input').evaluateAll(els => els.map(e => e.value));
  const filterOps = () => page.locator('.r.filter select[aria-label="比较方式"]')
    .evaluateAll(els => els.map(e => e.value));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state?type=Vehicle');
    await page.getByLabel('属性名', {exact: true}).first().selectOption('balance');
    await page.getByLabel('比较方式', {exact: true}).first().selectOption('gt');
    await page.locator('.r.filter input').first().fill('50');
    await page.getByRole('button', {name: '添加条件', exact: true}).click();
    const timeRow = page.locator('.r.filter').nth(1);
    await timeRow.getByLabel('属性名', {exact: true}).selectOption('ts');
    await timeRow.locator('select[aria-label="比较方式"]').selectOption('gte');
    await timeRow.locator('input').fill('2026-01-01');
    await page.getByRole('button', {name: '查询', exact: true}).click();
    await page.getByText('结果 1', {exact: true}).waitFor();
    await page.getByRole('button', {name: 'Vehicle/V001', exact: true}).click();
    let dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    await dialog.getByRole('tab', {name: /^关系/}).click();
    await dialog.getByRole('button', {name: 'TollStation/ST001', exact: true}).click();
    await page.waitForFunction(() =>
      (document.querySelector('.flow-context')?.textContent || '').includes('TollStation'));
    await page.waitForFunction(() => location.hash.includes('ref=TollStation%2FST001'));

    await page.goBack();
    await page.getByRole('dialog').getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    await page.waitForFunction(() => location.hash.includes('ref=Vehicle%2FV001'));
    await page.getByText('结果 1', {exact: true}).waitFor();
    assert.deepEqual(await filterValues(), ['50', '2026-01-01']);
    assert.deepEqual(await filterOps(), ['gt', 'gte']);
    assert.equal(await page.getByRole('button', {name: 'Vehicle/V002', exact: true}).count(), 0);
    console.log('E2 browser: returning from a related-type object restores object, filter rows and applied filter');

    await page.goBack();
    await page.getByRole('dialog').waitFor({state: 'detached'});
    await page.getByText('结果 1', {exact: true}).waitFor();
    assert.deepEqual(await filterValues(), ['50', '2026-01-01']);
    assert.deepEqual(await filterOps(), ['gt', 'gte']);
    assert.equal(await page.getByRole('button', {name: 'Vehicle/V002', exact: true}).count(), 0);
    console.log('E2 browser: a second back returns to the same filtered object list');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-3000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
