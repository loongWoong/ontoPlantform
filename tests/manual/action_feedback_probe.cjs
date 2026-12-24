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
  page.on('pageerror', e => errors.push(e.message));
  page.on('dialog', async dialog => {
    dialogs.push(dialog.message());
    await dialog.accept();
  });
  try {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid) + '/capability?type=Vehicle');
    const row = page.locator('tr').filter({hasText: '联动处置验证'});
    await row.getByRole('button', {name: '执行', exact: true}).click();
    const drawer = page.getByRole('dialog');
    await drawer.waitFor();
    await drawer.getByLabel('对象引用', {exact: true}).fill('Vehicle/V001');
    await drawer.getByPlaceholder('参数 amount').fill('30');
    const response = page.waitForResponse(r =>
      r.url().endsWith('/invoke') && r.request().method() === 'POST');
    await drawer.getByRole('button', {name: '执行', exact: true}).click();
    const result = await (await response).json();
    assert.equal(result.status, 'succeeded');
    assert.equal(dialogs.length, 1);
    const executionId = result.execution_id;
    assert.ok(executionId);

    // Target values, published rule evaluation, relationships and audit all
    // come from fresh authorized reads after the action.
    const comparison = drawer.locator('section').filter({hasText: '对象复验'});
    await comparison.getByText('对象复验 · Vehicle/V001').waitFor();
    await comparison.locator('tr').filter({hasText: 'balance'})
      .filter({hasText: '130'}).waitFor();
    await drawer.getByText(/低余额规则 · v\d+ · 命中 → 未命中/).waitFor();

    const relations = drawer.locator('[data-related-refresh]');
    await relations.waitFor();
    const passes = relations.locator('[data-related-key="passes:out"]');
    await passes.getByText('2 → 1 条').waitFor();
    await passes.getByText('移除：TollStation/ST002').waitFor();
    await passes.getByRole('button', {name: 'TollStation/ST001', exact: true}).waitFor();

    const audit = drawer.locator('[data-execution-audit]');
    await audit.getByText('审计记录', {exact: true}).waitFor();
    const invokeAudit = audit.locator('[data-audit-action="capability.invoke"]');
    await invokeAudit.waitFor();
    assert.equal(await invokeAudit.getAttribute('data-audit-execution'), executionId);
    assert.match(await invokeAudit.innerText(), /capability\.invoke/);
    await audit.getByRole('button', {name: '查看全部操作记录', exact: true}).waitFor();

    // The linked object view is reloaded from the post-action state.
    await drawer.getByRole('button', {name: '查看刷新后的对象详情', exact: true}).click();
    await page.waitForURL(/\/state\?ref=Vehicle/);
    await page.getByText('执行结果', {exact: true}).waitFor({state: 'detached'});
    await page.waitForFunction(() => document.querySelectorAll('[role="dialog"]').length === 1);
    const stateDrawer = page.getByRole('dialog');
    await stateDrawer.waitFor();
    await stateDrawer.getByText('130', {exact: true}).waitFor();
    const relationTab = stateDrawer.getByRole('tab', {name: /关系 1/});
    await relationTab.waitFor();
    await relationTab.click();
    await stateDrawer.getByRole('button', {name: 'TollStation/ST001', exact: true}).waitFor();
    assert.equal(await stateDrawer.getByText('TollStation/ST002', {exact: true}).count(), 0);

    assert.deepEqual(errors, []);
    console.log('A04 browser: refreshed target diff, rule flip, relation diff, audit and object view');
  } catch (e) {
    console.error(page.url(), (await page.locator('body').innerText()).slice(-1000));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
