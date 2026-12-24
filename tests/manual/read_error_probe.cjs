// Run only through read_error_probe.py against its temporary local server.
const {chromium} = require('playwright');
const assert = require('node:assert/strict');

const [url, wid, aid, phase] = process.argv.slice(2);
assert.match(url, /^http:\/\/127\.0\.0\.1:\d+$/);
assert.ok(['states', 'field_drift', 'timeout'].includes(phase));

(async () => {
  const browser = await chromium.launch({channel: 'chrome', headless: true});
  const page = await browser.newPage({viewport: {width: 1440, height: 900}});
  page.setDefaultTimeout(8000);
  const errors = [];
  page.on('pageerror', e => errors.push(e.message));
  page.on('dialog', d => d.accept());

  const appBase = `/api/workspaces/${encodeURIComponent(wid)}/applications/${encodeURIComponent(aid)}`;
  async function api(suffix, body) {
    const response = await fetch(url + appBase + suffix, {
      method: 'POST',
      headers: {'Content-Type': 'application/json'},
      body: JSON.stringify(body),
    });
    const payload = await response.json();
    if (!response.ok) throw new Error(`${response.status} ${JSON.stringify(payload)}`);
    return payload;
  }
  async function editPlan(change) {
    const current = await api('/read-plan', {alias: 'trace_pass'});
    assert.ok(current.spec, 'the browser mutation helper needs an existing binding');
    const next = JSON.parse(JSON.stringify(current.spec));
    change(next);
    return api('/read-plan', {alias: 'trace_pass', spec: next});
  }
  const click = async name => {
    const button = page.getByRole('button', {name, exact: true}).first();
    await button.waitFor();
    await button.click();
  };
  const wait = text => page.getByText(text).first().waitFor();
  async function fillQuery(plate) {
    await page.getByLabel('plate', {exact: true}).fill(plate);
    await page.getByLabel('start', {exact: true}).fill('2026-11-01');
    await page.getByLabel('end', {exact: true}).fill('2026-11-05');
  }
  async function openExternal() {
    await page.goto(url + '/#/w/' + encodeURIComponent(wid)
      + '/smartui?app=' + encodeURIComponent(aid) + '&alias=trace_pass');
    await page.getByLabel('应用查询', {exact: true}).waitFor();
    await page.getByLabel('plate', {exact: true}).waitFor();
  }

  try {
    await openExternal();
    if (phase === 'states') {
      // 1) An executed query with no matches is a success with an empty
      //    outcome, not an error and not "go synchronize data".
      await fillQuery('not-present');
      await click('查询并生成视图');
      const empty = page.locator('[data-query-outcome="empty"]');
      await empty.waitFor();
      assert.match(await empty.innerText(), /真实空结果/);
      assert.equal(await page.locator('[data-query-error]').count(), 0);
      assert.equal(await page.getByText('没有对象', {exact: true}).count(), 0);
      await click('清空筛选条件');
      assert.equal(await page.getByLabel('plate', {exact: true}).inputValue(), '');
      await empty.waitFor({state: 'detached'});
      console.log('Q04 browser: true empty result and clear-filter recovery');

      // 2) Revoke the reader in a new plan. The old page still sends its old
      //    revision; the server must say denied, then refresh shows no access.
      await editPlan(next => { next.readers = ['reader'] });
      await fillQuery('鲁A12345');
      await click('查询并生成视图');
      const denied = page.locator('[data-query-error="access_denied"]');
      await denied.waitFor();
      assert.match(await denied.innerText(), /当前账号无权读取/);
      await click('刷新查询目录');
      await page.getByLabel('plate', {exact: true}).waitFor({state: 'detached'});
      await wait('当前账号无权读取这个查询');
      await editPlan(next => { next.readers = ['admin'] });
      await click('刷新查询目录');
      await page.getByLabel('plate', {exact: true}).waitFor();
      console.log('Q04 browser: permission denial and refresh after regrant');

      // 3) Same binding, new revision. The old revision must not read, and
      //    refreshing makes the new revision runnable.
      await fillQuery('鲁A12345');
      await editPlan(() => {});
      await click('查询并生成视图');
      const stale = page.locator('[data-query-error="query_binding_changed"]');
      await stale.waitFor();
      assert.match(await stale.innerText(), /读取绑定已变化/);
      await click('刷新查询目录');
      await stale.waitFor({state: 'detached'});
      await fillQuery('鲁A12345');
      await click('查询并生成视图');
      await wait('关联对象 · 3');
      const readOnly = page.locator('[data-readonly-action="disabled"]');
      await readOnly.waitFor();
      assert.match(await readOnly.innerText(), /外部只读对象不能执行业务动作/);
      assert.equal(await readOnly.getByRole('button',
        {name: '业务动作不可用', exact: true}).isDisabled(), true);
      console.log('Q04 browser: external read-only action disabled');
      console.log('Q04 browser: stale revision refused, refresh runs current binding');

      // 4) Unbinding must not masquerade as an empty result. The recovery
      //    link reaches the owning application's query section.
      await api('/read-plan', {alias: 'trace_pass', spec: null});
      await click('刷新当前页');
      const unbound = page.locator('[data-query-error="query_not_configured"]');
      await unbound.waitFor();
      assert.match(await unbound.innerText(), /尚未配置外部读取绑定/);
      await page.getByRole('button', {name: '检查读取绑定', exact: true}).waitFor();
      await click('检查读取绑定');
      await page.waitForURL(/\/application/);
      await wait('trace_pass');
      console.log('Q04 browser: unconfigured state and edit-binding recovery link');
    } else if (phase === 'field_drift') {
      await fillQuery('鲁A12345');
      await click('查询并生成视图');
      const drift = page.locator('[data-query-error="query_field_mismatch"]');
      await drift.waitFor();
      assert.match(await drift.innerText(), /源字段与绑定不一致/);
      assert.match(await drift.innerText(), /没有返回空数据/);
      await click('检查读取绑定');
      await page.waitForURL(/\/application/);
      await wait('trace_pass');
      // The same failure and recovery controls work in the application's
      // query drawer, not only in the external-view panel.
      const drawer = page.getByRole('dialog');
      await drawer.waitFor();
      await fillQuery('鲁A12345');
      await click('执行查询');
      const inDrawer = drawer.locator('[data-query-error="query_field_mismatch"]');
      await inDrawer.waitFor();
      assert.match(await inDrawer.innerText(), /重新校验并发布读取绑定/);
      await click('检查读取绑定');
      await wait('配置外部读取 · trace_pass');
      console.log('Q04 browser: source column drift and edit-binding recovery link');
    } else {
      await fillQuery('鲁A12345');
      await click('查询并生成视图');
      const timeout = page.locator('[data-query-error="query_source_timeout"]');
      await timeout.waitFor();
      assert.match(await timeout.innerText(), /数据源读取超时/);
      assert.equal(await page.locator('[data-query-outcome="empty"]').count(), 0);
      await click('重试查询');
      await timeout.waitFor({state: 'detached'});
      await wait('关联对象 · 3');
      assert.equal(await page.locator('[data-query-error]').count(), 0);
      console.log('Q04 browser: timeout is not empty; retry reads the real rows');
    }
    assert.deepEqual(errors, []);
  } catch (e) {
    console.error(page.url(), (await page.locator('body').innerText()).slice(-800));
    throw e;
  } finally {
    await browser.close();
  }
})().catch(e => { console.error(e); process.exitCode = 1; });
