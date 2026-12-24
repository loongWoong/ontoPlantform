const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
  page.setDefaultTimeout(8000);
  const errors = [];
  const dialogs = [];
  const invocations = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('dialog', async dialog => {
    dialogs.push(dialog.message());
    await dialog.accept();
  });
  page.on('request', request => {
    if (request.method() === 'POST' && request.url().endsWith('/invoke')) {
      invocations.push(request.postDataJSON());
    }
  });

  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/capability?type=Vehicle');
    const row = page.locator('tr').filter({hasText: '高风险受约束动作'});
    await row.getByText('高风险', {exact: true}).waitFor();
    await row.getByRole('button', {name: '执行', exact: true}).click();
    const drawer = page.getByRole('dialog');
    await drawer.waitFor();
    await drawer.getByText('执行上下文').waitFor();

    // The form is generated from the capability definition, not hard-coded.
    const amount = drawer.getByLabel('参数 amount', {exact: true});
    await amount.waitFor();
    assert.equal(await amount.getAttribute('type'), 'number');
    assert.equal(await amount.getAttribute('min'), '1');
    assert.equal(await amount.getAttribute('max'), '1000');
    assert.equal(await drawer.getByLabel('参数 day', {exact: true}).getAttribute('type'), 'date');
    const reasons = await drawer.getByLabel('参数 reason', {exact: true}).locator('option').allTextContents();
    assert.deepEqual(reasons, ['请选择', '维护', '测试']);
    await drawer.getByLabel('参数 approver', {exact: true}).waitFor();
    await drawer.getByPlaceholder('参数 memo').waitFor();
    const ref = drawer.getByLabel('对象引用', {exact: true});
    await ref.fill('Vehicle/V001');

    // Empty required input and an out-of-range number must not reach /invoke
    // or open a confirmation dialog.
    await drawer.getByRole('button', {name: '执行', exact: true}).click();
    await drawer.getByText('请填写必填参数 amount', {exact: true}).waitFor();
    assert.equal(dialogs.length, 0);
    assert.equal(invocations.length, 0);

    await amount.fill('0');
    await drawer.getByRole('button', {name: '执行', exact: true}).click();
    await drawer.getByText('参数 amount 不能小于 1', {exact: true}).waitFor();
    assert.equal(dialogs.length, 0);
    assert.equal(invocations.length, 0);

    await amount.fill('30');
    await drawer.getByLabel('参数 day', {exact: true}).fill('2026-12-24');
    await drawer.getByLabel('参数 reason', {exact: true}).selectOption({label: '维护'});
    await drawer.getByLabel('参数 approver', {exact: true}).fill('Vehicle/V001');

    // A missing target object is caught before confirmation and invocation.
    await ref.fill('Vehicle/V999');
    await drawer.getByRole('button', {name: '执行', exact: true}).click();
    await drawer.getByText('目标对象不存在或无权读取', {exact: true}).waitFor();
    assert.equal(dialogs.length, 0);
    assert.equal(invocations.length, 0);

    await ref.fill('Vehicle/V001');
    const response = page.waitForResponse(r =>
      r.url().endsWith('/invoke') && r.request().method() === 'POST');
    await drawer.getByRole('button', {name: '执行', exact: true}).click();
    const result = await (await response).json();
    assert.equal(result.status, 'succeeded');
    assert.equal(result.ok, true);
    assert.equal(dialogs.length, 2, 'high-risk action must ask twice');
    assert.match(dialogs[0], /执行对象：Vehicle\/V001/);
    assert.match(dialogs[0], /参数：\{"amount":30,"day":"2026-12-24","reason":"维护","approver":"Vehicle\/V001"\}/);
    assert.match(dialogs[0], /前置条件：/);
    assert.match(dialogs[0], /预期影响：balance/);
    assert.match(dialogs[1], /高风险动作二次确认/);

    // Optional blank is omitted, not sent as a placeholder. The backend
    // supplies the kernel-shaped default after validation.
    const sent = invocations.at(-1);
    assert.deepEqual(sent.args, {
      amount: 30, day: '2026-12-24', reason: '维护', approver: 'Vehicle/V001',
    });
    assert.equal(Object.hasOwn(sent.args, 'memo'), false);
    await drawer.getByText('执行结果', {exact: true}).waitFor();
    assert.deepEqual(errors, []);
    console.log('A01/A02 browser: typed form, required/range/target checks, two confirms, optional omitted');
  } catch (e) {
    console.error(page.url(), (await page.locator('body').innerText()).slice(-800));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
