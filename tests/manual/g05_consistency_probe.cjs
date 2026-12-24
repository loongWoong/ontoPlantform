const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1050}});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state');
    await page.getByRole('button', {name: '查询外部对象', exact: true}).click();
    const select = page.getByLabel('应用查询', {exact: true});
    await select.selectOption(await select.locator('option').filter({hasText: 'route'}).getAttribute('value'));
    for (const [key, value] of Object.entries({
      plate: '鲁A12345', start: '2026-11-01', end: '2026-11-05',
    })) await page.getByLabel(key, {exact: true}).fill(value);
    await page.getByRole('button', {name: '查询并生成视图', exact: true}).click();
    const boundary = page.locator('[data-consistency-boundary="independent_reads"]');
    await boundary.waitFor();
    const text = await boundary.innerText();
    for (const wanted of [
      '不是事务快照', '2 个源', '3 次读取', '最早', '最晚', '跨度',
      'passes', '路网', 'passes', 'gantries', 'sections',
      'enters', 'enters → has_gantry', '读取时间', '结果指纹',
      '不是跨源事务快照', '/state/history', 'result_digest',
    ]) assert.ok(text.includes(wanted), `missing consistency text: ${wanted}`);
    assert.equal(await boundary.locator('[data-consistency-reads] tbody tr').count(), 3);
    const digest = await boundary.locator('[data-consistency-digest]').getAttribute('data-consistency-digest');
    assert.match(digest, /^sha256:[0-9a-f]{64}$/);
    console.log('G05 browser: external query shows independent-read boundary, 3 source read times, guidance and result digest');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-4000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
