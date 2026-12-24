const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid, aid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1200}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/application?app='
      + encodeURIComponent(aid) + '&tab=pages');
    await page.locator('[data-page-tab="vehicles"]').waitFor();
    await page.getByText('已发布应用不可就地改页面').waitFor();
    const maxBalance = page.getByLabel('页面参数 max_balance', {exact: true});
    assert.equal(await maxBalance.inputValue(), '50');
    await page.getByRole('button', {name: '预览当前页', exact: true}).click();
    const preview = page.locator('[data-page-preview]');
    await preview.waitFor();
    assert.equal(await preview.getAttribute('data-page-preview-id'), 'vehicles');
    const firstText = await preview.innerText();
    assert.ok(firstText.includes('Vehicle/V002'));
    assert.ok(!firstText.includes('Vehicle/V001'));
    assert.ok(firstText.includes('低余额车辆'));
    await maxBalance.fill('200');
    await page.getByRole('button', {name: '预览当前页', exact: true}).click();
    await preview.getByText('Vehicle/V001').waitFor();
    assert.ok((await preview.innerText()).includes('Vehicle/V002'));

    await page.locator('[data-page-link="stations"]').click();
    await page.locator('[data-page-preview-id="stations"]').waitFor();
    const stationText = await page.locator('[data-page-component="station_table"]').innerText();
    assert.ok(stationText.includes('TollStation/ST001'));
    assert.ok(!stationText.includes('TollStation/ST002'));
    assert.equal(await page.getByLabel('页面参数 status', {exact: true}).inputValue(), 'congested');

    await page.getByRole('tab', {name: '版本', exact: true}).click();
    await page.getByText('2 视图 · 0 查询 · 2 页面').waitFor();
    await page.getByRole('button', {name: '回滚到版本 1 为新草稿', exact: true}).click();
    await page.waitForFunction(old => !location.hash.includes('app=' + old), aid);
    await page.getByText('回滚草稿').first().waitFor();
    await page.getByRole('tab', {name: '版本', exact: true}).click();
    await page.getByText('共 1 个发布版本').waitFor();
    await page.getByRole('tab', {name: '页面 2', exact: true}).click();
    await page.locator('[data-page-tab="vehicles"]').waitFor();
    console.log('F06 browser: published page params, link carry, version list and rollback draft are visible');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-8000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
