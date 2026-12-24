const {chromium} = require('playwright');
const assert = require('node:assert/strict');
const [url, compatible, incompatible] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1500, height: 1100}});
  page.setDefaultTimeout(15000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(compatible) + '/ontology');
    await page.getByRole('tab', {name: '全部定义'}).click();
    await page.getByLabel('编辑对象 Vehicle').click();
    await page.getByRole('dialog').getByText('编辑对象 · Vehicle').waitFor();
    const constraints = page.getByRole('dialog').getByRole('button', {name: '约束'});
    await constraints.last().click();
    await page.getByText('派生表达式', {exact: true}).waitFor();
    const derivedValue = await page.locator('input').evaluateAll(
      inputs => inputs.filter(input => input.value === 'balance * 2').length);
    assert.equal(derivedValue, 1);
    await page.getByRole('dialog').getByRole('button', {name: '关闭'}).first().click();
    console.log('F03 browser: TypeDesigner exposes derived expression for doubled balance');

    await page.getByRole('button', {name: '发布影响', exact: true}).click();
    const compatibleImpact = page.locator('[data-ontology-impact]');
    await compatibleImpact.waitFor();
    const compatibleText = await compatibleImpact.innerText();
    for (const wanted of ['v1 → v2', '没有发现不兼容变更', '属性 +1',
      'Vehicle.doubleBalance'])
      assert.ok(compatibleText.includes(wanted), `missing compatible impact: ${wanted}`);
    await page.getByRole('dialog').getByRole('button', {name: '关闭'}).last().click();
    console.log('F03 browser: additive derived property impact is shown as compatible');

    await page.goto(url + '/#/w/' + encodeURIComponent(incompatible) + '/ontology');
    await page.getByRole('tab', {name: '全部定义'}).click();
    await page.getByRole('button', {name: '发布', exact: true}).click();
    const breakingImpact = page.locator('[data-ontology-impact]');
    await breakingImpact.waitFor();
    const breakingText = await breakingImpact.innerText();
    for (const wanted of ['不兼容变更', 'maximum lowered', '高于新上限',
      'Vehicle.balance', 'allow_breaking'])
      assert.ok(breakingText.includes(wanted), `missing breaking impact: ${wanted}`);
    assert.equal(await page.getByRole('button', {name: '确认发布'}).count(), 0);
    console.log('F03 browser: publish click shows blocking impact and migration plan before any confirmation');
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url());
    console.error((await page.locator('body').innerText().catch(() => '')).slice(-5000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
