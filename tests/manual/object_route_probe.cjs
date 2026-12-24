const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

const params = async (page) => page.evaluate(() => {
  const hash = location.hash;
  const qs = hash.includes('?') ? hash.slice(hash.indexOf('?') + 1) : '';
  return Object.fromEntries(new URLSearchParams(qs).entries());
});

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1100}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state?type=Vehicle');
    await page.getByRole('button', {name: 'Vehicle/V001', exact: true}).click();
    let dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    let query = await params(page);
    assert.equal(query.ref, 'Vehicle/V001');
    assert.equal(query.type, 'Vehicle');

    await page.reload();
    dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    console.log('O01 browser: object detail has a refreshable, type-scoped route');

    await page.goBack();
    await page.getByRole('dialog').waitFor({state: 'detached'});
    query = await params(page);
    assert.equal(query.ref, undefined);
    await page.getByRole('button', {name: 'Vehicle/V002', exact: true}).click();
    dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'Vehicle/V002', exact: true}).waitFor();
    await dialog.getByRole('tab', {name: /^关系/}).click();
    await dialog.getByRole('button', {name: 'TollStation/ST001', exact: true}).click();
    dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'TollStation/ST001', exact: true}).waitFor();
    query = await params(page);
    assert.equal(query.ref, 'TollStation/ST001');
    assert.equal(query.type, 'TollStation');
    await page.waitForFunction(() =>
      (document.querySelector('.flow-context')?.textContent || '').includes('TollStation'));

    await page.goBack();
    await page.waitForFunction(() =>
      (document.querySelector('.flow-context')?.textContent || '').includes('Vehicle'));
    dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'Vehicle/V002', exact: true}).waitFor();
    query = await params(page);
    assert.equal(query.ref, 'Vehicle/V002');
    assert.equal(query.type, 'Vehicle');
    console.log('O01 browser: browser back and related-object switch keep object/type context');

    await dialog.getByRole('button', {name: '关闭', exact: true}).click();
    await page.getByRole('dialog').waitFor({state: 'detached'});
    query = await params(page);
    assert.equal(query.ref, undefined);
    assert.equal(query.type, 'Vehicle');

    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/workbench');
    await page.getByRole('button', {name: '打开对象 Vehicle/V001', exact: true}).waitFor();
    await page.getByRole('button', {name: '打开对象 Vehicle/V001', exact: true}).click();
    await page.getByRole('dialog').getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    query = await params(page);
    assert.equal(query.ref, 'Vehicle/V001');
    console.log('O01 browser: Workbench activity target opens the same object-detail route');

    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/smartui');
    await page.getByRole('button', {name: '打开焦点对象', exact: true}).waitFor();
    await page.getByRole('button', {name: '打开焦点对象', exact: true}).click();
    await page.getByRole('dialog').getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    query = await params(page);
    assert.equal(query.ref, 'Vehicle/V001');
    assert.equal(query.type, 'Vehicle');
    console.log('O01 browser: SmartUI focus handoff opens the same detail route with context');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-2000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
