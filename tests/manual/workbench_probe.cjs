const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid, appId, todoId] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  const workbench = url + '/#/w/' + encodeURIComponent(wid) + '/workbench';
  try {
    await page.goto(workbench);
    const todo = page.locator(`[data-workbench-todo="${todoId}"]`);
    await todo.waitFor();
    assert.match(await todo.innerText(), /收费监控|success_rate|0\.99/);
    await page.getByText('业务待办', {exact: true}).waitFor();

    // A business todo opens the owning application's objective tab.
    await todo.getByRole('button', {name: '去处理', exact: true}).click();
    await page.waitForURL(new RegExp('/application\\?.*app=' + appId));
    await page.waitForURL(/tab=objective/);
    assert.equal(await page.getByRole('tab', {name: '目标', exact: true})
      .getAttribute('aria-selected'), 'true');
    console.log('F01 browser: business todo opens its application objective');

    // A recent operation opens the audit log focused on the same record.
    await page.goto(workbench);
    const audit = page.locator('button.audit-row-button[data-workbench-audit]').first();
    await audit.waitFor();
    const auditedAction = await audit.getAttribute('data-workbench-audit');
    await audit.click();
    await page.waitForURL(/\/settings\?.*tab=audit/);
    await page.locator('tr[data-audit-focus="true"]').waitFor();
    await page.locator('[data-audit-focus-note]').waitFor();
    assert.match(await page.locator('[data-audit-focus-note]').innerText(),
      /已从工作台定位到指定操作记录/);
    assert.ok(auditedAction);
    console.log('F01 browser: recent operation opens focused audit record');

    // A failed part of the overview must be visible and recoverable, while the
    // other parts remain useful; it must not turn into an empty/zero summary.
    const events = /\/api\/workspaces\/[^/]+\/events\?/;
    await page.route(events, route => route.fulfill({
      status: 503,
      contentType: 'application/json',
      body: JSON.stringify({error: '模拟事件接口不可用', type: 'RuntimeUnavailableError',
        code: 'runtime_unavailable', retryable: true}),
    }));
    await page.goto(workbench);
    const partial = page.locator('[data-workbench-partial-error]');
    await partial.waitFor();
    assert.match(await partial.innerText(), /事件流/);
    await page.locator(`[data-workbench-todo="${todoId}"]`).waitFor();
    await page.unroute(events);
    await partial.getByRole('button', {name: '重试概览', exact: true}).click();
    await partial.waitFor({state: 'detached'});
    await page.locator(`[data-workbench-todo="${todoId}"]`).waitFor();
    console.log('F01 browser: partial overview failure is named, retryable and preserves other data');

    // A permission denial on exactly one section is also visible, and must
    // not turn a protected todo list into the "no todo" empty state.
    const todos = /\/api\/workspaces\/[^/]+\/todos\?/;
    await page.route(todos, route => route.fulfill({
      status: 403,
      contentType: 'application/json',
      body: JSON.stringify({error: 'missing permission', type: 'AccessDeniedError',
        code: 'access_denied', retryable: false}),
    }));
    await page.reload();
    const todoDenied = page.locator('[data-workbench-partial-error]');
    await todoDenied.waitFor();
    assert.match(await todoDenied.innerText(), /业务待办/);
    await page.getByText('业务待办读取失败，当前不能判断是否为空；请按上方提示重试。', {exact: true}).waitFor();
    assert.equal(await page.locator('[data-workbench-todo]').count(), 0);
    await page.unroute(todos);
    await todoDenied.getByRole('button', {name: '重试概览', exact: true}).click();
    await todoDenied.waitFor({state: 'detached'});
    await page.locator(`[data-workbench-todo="${todoId}"]`).waitFor();
    console.log('F01 browser: permission denial is not confused with an empty todo list');

    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url(), (await page.locator('body').innerText()).slice(-900));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
