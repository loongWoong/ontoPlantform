const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid, badId] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(badId);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1600, height: 1200}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/data');
    await page.getByRole('heading', {name: '数据', exact: true}).waitFor();
    await page.getByRole('button', {name: '诊断数据源 交易库', exact: true}).click();
    let drawer = page.getByRole('dialog');
    await drawer.getByRole('heading', {name: '数据源诊断 · 交易库'}).waitFor();
    const text = await drawer.innerText();
    for (const wanted of ['连接正常', '已配置', '已绑定', '执行成功', '已有字段基线',
      '只读读取通过', '运行时对象数前后一致'])
      assert.match(text, new RegExp(wanted));
    assert.match(text, /vehicles/);
    assert.match(text, /3 行 · 3 列/);
    assert.match(text, /新增 score/);
    assert.match(text, /移除 plate/);
    assert.match(text, /balance integer → string/);
    assert.match(text, /映射字段 'plate' 不在数据表 vehicles 的当前列中/);
    assert.match(text, /重复主键 1/);
    assert.match(text, /映射行 5/);
    console.log('F02 browser: diagnosis shows connection, metadata, field drift, quality and binding errors');
    await drawer.getByRole('button', {name: '关闭', exact: true}).first().click();

    await page.getByRole('button', {name: '诊断数据源 断开的 SQLite', exact: true}).click();
    drawer = page.getByRole('dialog');
    await drawer.getByRole('heading', {name: '数据源诊断 · 断开的 SQLite'}).waitFor();
    const failed = await drawer.innerText();
    assert.match(failed, /连接失败/);
    assert.match(failed, /连接失败：datasource connection failed/);
    assert.match(failed, /未绑定/);
    assert.match(failed, /未执行成功/);
    assert.doesNotMatch(failed, /只读读取通过/);
    console.log('F02 browser: connection failure is reported explicitly and no read verification is claimed');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error(await page.locator('body').innerText().catch(() => ''));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
