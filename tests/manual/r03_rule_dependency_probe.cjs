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
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/state?ref=Vehicle%2FV002');
    await page.getByRole('tab', {name: '业务规则'}).click();
    const order = page.locator('[data-rule-order]');
    await order.waitFor();
    const orderText = await order.innerText();
    assert.ok(orderText.includes('推导顺序'));
    assert.ok(orderText.indexOf('A 低余额') < orderText.indexOf('B 低余额复核'));
    assert.ok(orderText.indexOf('A 低余额') < orderText.indexOf('C 极低余额'));
    assert.ok(orderText.indexOf('C 极低余额') < orderText.indexOf('B 低余额复核'));
    const conflicts = page.locator('[data-rule-conflicts]');
    await conflicts.waitFor();
    const conflictText = await conflicts.innerText();
    assert.ok(conflictText.includes('规则冲突') && conflictText.includes('同时命中'));

    const recommendations = page.locator('[data-rule-recommendations]');
    await recommendations.waitFor();
    const recText = await recommendations.innerText();
    for (const wanted of ['推荐动作', '车辆充值', '低余额复核', '前提已满足'])
      assert.ok(recText.toLowerCase().includes(wanted.toLowerCase()), `missing recommendation text: ${wanted}`);
    assert.equal(await page.locator('[data-rule-recommendation="Vehicle.low_review"]').count(), 1);
    assert.equal(await page.locator('[data-rule-recommendation="Vehicle.recharge"]').count(), 1);
    assert.equal(await page.locator('[data-rule-blocked="Vehicle.vip_review"]').count(), 1);
    assert.ok(recText.includes('执行前提不满足'));
    console.log('R03 browser: rule order, conflict banner, eligible actions and blocked precondition are visible');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-6000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
