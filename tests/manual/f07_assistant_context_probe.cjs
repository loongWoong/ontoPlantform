const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, wid, appId] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1150}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state?ref=Vehicle%2FV002');
    await page.getByRole('button', {name: '问 AI 关于此对象', exact: true}).click();
    await page.waitForURL(/\/assistant/);
    const refInput = page.getByLabel('引用当前对象', {exact: true});
    await refInput.waitFor();
    assert.equal(await refInput.inputValue(), 'Vehicle/V002');
    const setSelect = page.getByLabel('引用对象集合', {exact: true});
    const setOption = await setSelect.locator('option').filter({hasText: 'set_low_balance'}).getAttribute('value');
    assert.equal(setOption, appId + '|set_low_balance');
    await setSelect.selectOption(setOption);
    await page.getByLabel('业务目标', {exact: true}).fill('解释这个对象的规则命中并给出处置建议');
    await page.getByRole('button', {name: '开始', exact: true}).click();
    const context = page.locator('[data-agent-context]');
    await context.waitFor();
    const contextText = await context.innerText();
    for (const wanted of ['本次引用', 'Vehicle/V002', '0', 'set_low_balance', '1 条'])
      assert.ok(contextText.includes(wanted), `missing context text: ${wanted}`);
    await page.getByText(/V002 余额 20/).waitFor();
    const calls = page.locator('[data-agent-tool-calls]');
    await calls.waitFor();
    const callText = await calls.innerText();
    for (const wanted of ['no_such_tool · 失败', 'get · 成功', 'finish · 成功'])
      assert.ok(callText.includes(wanted), `missing tool call state: ${wanted}`);
    await page.getByText(/工具调用失败：tool error: unknown tool/).waitFor();
    const timeline = await page.locator('.timeline').innerText();
    assert.ok(timeline.includes('tool error: unknown tool'));
    console.log('F07 browser: referenced object and saved set are sent; tool calls show success and failure reason');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-6000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
