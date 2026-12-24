const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1000}});
  page.setDefaultTimeout(12000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const frame = page.frameLocator('iframe.smartui-frame');
  const ask = async (question) => {
    await frame.getByLabel('业务提问').fill(question);
    await frame.getByRole('button', {name: '生成视图', exact: true}).click();
  };
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/smartui');
    await frame.getByLabel('业务提问').waitFor();
    await ask('查看收费站');
    await frame.getByText('对象 · TollStation', {exact: true}).waitFor();
    await frame.getByText('聚焦 · 济南西收费站', {exact: true}).waitFor();
    await frame.getByText('收费站概览', {exact: true}).waitFor();
    console.log('V01 browser: question can switch target object from default Vehicle to TollStation');

    await ask('鲁B67890 的余额趋势');
    await frame.getByText('对象 · Vehicle', {exact: true}).waitFor();
    await frame.getByText('聚焦 · 鲁B67890', {exact: true}).waitFor();
    await frame.getByText('车辆趋势', {exact: true}).waitFor();
    const body = await frame.locator('body').innerText();
    assert.match(body, /AI 意图 · trend/);
    assert.match(body, /3 个视角/);
    console.log('V01 browser: instance and metric wording refocus the view and select a trend plan');

    await frame.getByTitle('打开编译链路').click();
    await frame.getByText('RESOLUTION PATH', {exact: true}).waitFor();
    const trace = await frame.locator('body').innerText();
    assert.match(trace, /问题解析：实例 Vehicle\/V002 \(plate=鲁B67890\) → Vehicle · 匹配运行时实例/);
    assert.match(trace, /指标：sum\(balance\) · balance · 数值属性/);
    assert.match(trace, /业务目标：trend/);
    assert.match(trace, /最终视角：identity, statistics, state/);
    assert.match(trace, /裁剪：timeline · 本体不支持/);
    assert.match(trace, /角色权限（owner）/);
    await frame.getByText('CAPABILITIES / 6', {exact: true}).waitFor();
    await frame.getByText('StatisticChart', {exact: true}).first().waitFor();
    console.log('V02 browser: compile trace shows intent, chosen/pruned views, rule and role reasons');

    // A fresh load avoids the open trace drawer; no server state has changed.
    await page.reload();
    await frame.getByLabel('业务提问').waitFor();
    await ask('查看车辆和收费站');
    await frame.getByText(/编译失败：需要补充条件：问题匹配多个对象类型/).waitFor();
    const ambiguous = await frame.locator('body').innerText();
    assert.match(ambiguous, /可选：Vehicle \/ TollStation/);
    console.log('V01 browser: multiple object candidates are rejected with an explicit choice instead of guessing');

    await ask('车辆收入趋势');
    await frame.getByText(/问题提到「收入」/).waitFor();
    const missing = await frame.locator('body').innerText();
    assert.match(missing, /请补充指标字段或先定义业务指标/);
    console.log('V01 browser: missing metric wording asks for the field instead of inventing a number');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url(), (await frame.locator('body').innerText().catch(() => '')).slice(-1500));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
