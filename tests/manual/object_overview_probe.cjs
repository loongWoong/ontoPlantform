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
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state?type=Vehicle&ref=Vehicle%2FV001');
    let dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'Vehicle/V001', exact: true}).waitFor();
    await dialog.getByRole('tab', {name: '总览', exact: true}).click();
    await dialog.getByText('车辆余额合计', {exact: true}).waitFor();
    let text = await dialog.innerText();
    for (const wanted of [
      '基本信息与实时状态', '对象引用', '实时属性', '关联对象',
      '车辆余额合计', 'sum(balance)', '车辆充值',
      '主数据投影', '交易库', 'vehicles', '主键字段 vid',
      'balance→balance', '最近变更时间线', '审计', 'state.object.update',
    ]) {
      assert.ok(text.includes(wanted), `missing overview text: ${wanted}`);
    }
    assert.match(text, /1 组关系 · 2 个引用/);
    assert.match(text, /没有启用的已发布规则/);
    console.log('O02 browser: overview shows identity/properties/relations/rules/metrics/actions/source/timeline/audit');

    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state?type=TollStation&ref=TollStation%2FST001');
    dialog = page.getByRole('dialog');
    await dialog.getByRole('heading', {name: 'TollStation/ST001', exact: true}).waitFor();
    await dialog.getByRole('tab', {name: '总览', exact: true}).click();
    await dialog.getByText('这个对象类型还没有业务指标定义', {exact: false}).waitFor();
    text = await dialog.innerText();
    assert.match(text, /这个对象类型还没有业务指标定义/);
    assert.match(text, /这个对象类型没有定义能力（动作）/);
    assert.match(text, /没有启用的已发布规则/);
    assert.match(text, /没有以该引用为 target 或包含该引用的记录/);
    assert.match(text, /主数据投影/);
    console.log('O02 browser: missing metrics/actions/rules/audit have explicit reasons instead of blank panels');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-3000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
