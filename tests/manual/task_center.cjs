/* Chromium end-to-end checks for the production build. See scripts/verify_task_center.py. */
const { chromium } = require("../../frontend/node_modules/playwright");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const cfg = JSON.parse(fs.readFileSync(0,"utf8"));
const failures = [];
const audits = [];
async function audit(page, label, selector=".tc") {
  if(!await page.evaluate(()=>!!window.axe))
    await page.addScriptTag({path:require.resolve("../../frontend/node_modules/axe-core/axe.min.js")});
  const issues=await page.evaluate(async selector=>{
    await document.fonts.ready;
    const {violations}=await window.axe.run(selector,{ runOnly:{type:"tag",values:["wcag2a","wcag2aa"]} });
    return violations.map(v=>({id:v.id, count:v.nodes.length, examples:v.nodes.slice(0,5).map(n=>({
      target:n.target, detail:n.failureSummary
    }))}));
  },selector);
  audits.push({label,issues});
  fs.writeFileSync(cfg.out+"/accessibility.json",JSON.stringify(audits,null,2));
  if(issues.length) console.warn("A11y",label,issues.map(v=>v.id+":"+v.count));
}
const btn = (page,name) => page.getByRole("button",{name, exact: typeof name === "string"});
const field = (page,label) => page.getByLabel(label,{exact:true});
const text = (page,name) => page.getByText(name,{exact:true}).first().waitFor();
const shot = (page,name) => page.screenshot({path:cfg.out + "/" + name + ".png", fullPage:true});
const go = async (page,path="tasks",wid=cfg.wid) => {
  await page.goto(cfg.base + "/#/w/" + wid + "/" + path, { waitUntil:"networkidle" });
};
async function actor(browser,user) {
  const ctx = await browser.newContext({ viewport:{width:1440,height:1000},locale:"zh-CN" });
  await ctx.addInitScript(token => sessionStorage.setItem("onto.api_token",token),cfg.users[user]);
  const page = await ctx.newPage();
  page.setDefaultTimeout(5000);
  page.on("pageerror",e => failures.push(e.message));
  page.on("console",e => {if (e.type()==="error") failures.push(e.text().slice(0,250));});
  page.on("response",async res => {
    if (res.status()>=400) failures.push([res.status(),new URL(res.url()).pathname.split("/").slice(-2).join("/")]);
  });
  return page;
}
async function width(page,n) {
  await page.setViewportSize({width:n,height:n<500 ? 844 : 1000});
  await page.evaluate(() => document.fonts.ready);
  await page.evaluate(() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
  await page.evaluate(() => Promise.all(document.getAnimations()
    .filter(a=>a.effect?.getTiming().iterations !== Infinity)
    .map(a=>a.finished.catch(()=>{}))));
  while(await btn(page,"关闭提示").count()) await btn(page,"关闭提示").first().click({timeout:700}).catch(()=>{});
  const excess=await page.evaluate(()=> {
    const root=document.querySelector(".tc");
    return Math.max(document.documentElement.scrollWidth - innerWidth,root ? root.scrollWidth-root.clientWidth:0);
  });
  assert.ok(excess<=1, "horizontal overflow " + n + " " + excess);
  const clipped = await page.evaluate(() => [...document.querySelectorAll(".tc-template,.tc-row,.tc .card-head-main")]
    .filter(el => el.getBoundingClientRect().height > 0 &&
      (el.scrollHeight > el.clientHeight + 1 || (el.classList.contains("card-head-main") && el.clientHeight > 180)))
    .map(el => el.innerText.substring(0,28)));
  assert.deepEqual(clipped,[], "overlapping rows or stretched headings at "+n+"px "+clipped);
}
async function run(browser) {
  const page = await actor(browser,"admin");
  try {
    await go(page); await text(page,"今天要完成什么？");
    await audit(page,"catalog");
    for(const n of [1440,1024,820,768,390,320]) {
      await width(page,n); await shot(page,"catalog-"+n);
    }
    await width(page,1440);
    if(cfg.scenario==="catalog") return;
    if(cfg.scenario==="virtual") return await virtual(page);
    if(cfg.scenario==="practice") return await practice(page);
    await workflows(browser,page);
    if(cfg.scenario==="all") await practice(page);
    if(cfg.scenario==="all") await virtual(page);
  } catch(e) {
    console.error(e.message);
    await shot(page,"failure");
    console.error((await page.locator("body").innerText()).slice(-850));
    throw e;
  } finally {
    for (const row of audits) {
      if (row.issues.length) failures.push(["accessibility",row.label,row.issues.map(v=>v.id)]);
    }
    if (failures.length) console.error("browser errors",failures.slice(0,10));
    assert.deepEqual(failures,[]);
  }
}
(async () => {
  const channel=process.env.CHROME_CHANNEL || "chrome";
  const browser=await chromium.launch({channel:channel==="bundled" ? undefined : channel,headless:true});
  try { await run(browser); } finally {await browser.close();}
})().catch(error=>{console.error(error.message, error.stack?.split("\n").slice(-4).join("\n"));process.exitCode=1;});


async function select(page,name,value) {
  const ctrl=field(page,name);
  if (value instanceof RegExp) {
    const option=ctrl.locator("option").filter({hasText:value}).first();
    await option.waitFor({state:"attached"});
    await ctrl.selectOption({value:await option.getAttribute("value") || await option.innerText()});
  } else await ctrl.selectOption(value);
}
async function open(page,id,wid=cfg.wid) {
  console.log("Opening",id);
  await go(page,"tasks",wid);
  await page.locator('[data-template="'+id+'"]').click();
  await btn(page,"检查并预览计划").waitFor();
}
async function create(page) {
  await btn(page,"检查并预览计划").click();
  await btn(page,"创建任务").click();
  await btn(page,"刷新进度").waitFor();
}
async function replacePlan(page){
  const old=page.url();
  await btn(page,"检查并预览计划").click();
  await btn(page,"替换原任务").click();
  await btn(page,"查看原任务记录").waitFor();
  assert.notEqual(page.url(),old);
  assert.equal(await btn(page,"撤销").count(),0);
}
async function confirm(page,name) {
  await btn(page,name).click();
  const dialog=page.getByRole("dialog");
  await btn(dialog,name).click();
  await dialog.waitFor({state:"hidden"});
}
async function finish(page,reviewer,fault) {
  const seen=new Set();
  for(let i=0;i<18;i++) {
    await btn(page,"刷新进度").waitFor();
    const view=page.locator(".tc-main");
    const current=view.locator(".tc-current");
    if(!await current.count()){
      if (await btn(page,"新建同类任务").isVisible()) {
        await page.locator(".tc-table:visible,.tc-verified:visible").first().waitFor();
        await width(page,1440);
        return;
      }
      throw new Error("stopped "+(await view.innerText()).slice(0,240));
    }
    const step=await current.locator("> h3").first().innerText();
    if(seen.has(step)) throw new Error("no progress at "+step);
    if(await current.getByText(/等待另一位编辑者/).isVisible()) {
      assert(reviewer);
      if (reviewer.url().endsWith("tasks?tab=reviews")) await btn(reviewer,/^待我审批/).click();
      else await go(reviewer,"tasks?tab=reviews");
      await reviewer.locator(".tc-row").first().click();
      if(fault==="reject"){
        await field(reviewer,"审批意见").fill("请重新核对金额");
        await btn(reviewer,"拒绝").click();
        await btn(reviewer.getByRole("dialog"),"确认拒绝").click();
        await reviewer.getByRole("dialog").waitFor({state:"hidden"});
        await btn(page,"刷新进度").click();
        await page.getByText("请重新核对金额",{exact:true}).first().waitFor();
        await btn(page,"核对后重新申请").click();
        await field(page,"动作参数 amount").fill("10");
        await replacePlan(page);
        return finish(page, reviewer);
      }
      await field(reviewer,"审批意见").fill("已核对目标和预期影响");
      await shot(reviewer,"review");
      await btn(reviewer,"批准").click();
      await btn(reviewer.getByRole("dialog"),"确认批准").click();
      await reviewer.getByRole("dialog").waitFor({state:"hidden"});
      await btn(page,"刷新进度").click();
      await current.getByText("已批准",{exact:true}).waitFor();
      continue;
    }
    seen.add(step);
    // The write reaches the server exactly once, then the UI gets a truncated
    // success response. It must refresh the checkpoint without retrying.
    const interrupt=step === "执行业务动作";
    if(interrupt) await page.route("**/task/*/resume", async route=>{
      const server=await route.fetch({maxRetries:0});
      assert(server.ok());
      const result=await server.json();
      assert.equal(result.step_id,"invoke_action");
      assert(!result.error);
      await route.fulfill({response:server,body:'{"step_id":'});
    },{times:1});
    const next = page.waitForResponse(res => (res.url().endsWith("/resume") || res.url().endsWith("/checks")) && res.request().method()==="POST");
    if(await btn(view,"连续完成检查").isVisible()) await btn(view,"连续完成检查").click();
    else await confirm(page,step);
    const res=await next;
    if(!res.ok()) throw new Error("resume failed "+res.status()+" "+await res.text());
    if(interrupt){
      await view.getByText(/请先刷新进度/).waitFor();
      assert.equal(await btn(view,step).count(),0);
      await btn(view,"刷新进度").click();
      await view.locator(".tc-current > h3").filter({hasText:"验证执行结果"}).waitFor();
      console.log("Confirmed interrupted action receipt recovery");
      continue;
    }
    const state=await res.json();
    if(state.error && fault==="conversion" && step==="预览映射"){
      await btn(page,"修正映射并重新检查").waitFor();
      await page.reload({waitUntil:"networkidle"});
      await text(page,"查看字段校验报告");
      await page.getByText("查看字段校验报告",{exact:true}).click();
      await text(page,"映射字段检查");
      await audit(page,"blocked-mapping");
      await shot(page,"blocked-mapping");
      await btn(page,"修正映射并重新检查").click();
      assert.equal(await field(page,"plate 转换").inputValue(),"int");
      await select(page,"plate 转换","raw");
      await replacePlan(page);
      return finish(page);
    }
    if(state.error) throw new Error(state.error);
    await page.waitForFunction(previous => {
      const cur=document.querySelector(".tc-current > h3");
      return (cur && cur.textContent!==previous) || !!document.querySelector(".tc-table,.tc-verified,.tc [role=alert]");
    },step);
  }
  throw new Error("unexpected template length");
}

async function practice(page) {
  await go(page,"workbench");
  await btn(page,"第一次查询 · 跟着做").click();
  await btn(page,"开始体验").click();
  await field(page,"选择要查询的对象").waitFor();
  await audit(page,"practice-workbench",".practice");
  await page.reload({waitUntil:"networkidle"});
  await field(page,"选择要查询的对象").selectOption("Vehicle");
  await btn(page,"保存查询任务").click();
  await btn(page,"查看提示").click();
  await text(page,"求助 1 次 · 核对未通过 0 次");
  await btn(page,"连续完成检查").click();
  await field(page,"核对一条结果").fill("INCORRECT-ANSWER");
  await btn(page,"核对答案").click();
  await text(page,"与本页结果不一致，请核对对象标识，注意大小写。");
  await audit(page,"practice-correction");
  await width(page,390);
  await shot(page,"practice-correction");
  await width(page,320);
  await page.reload({waitUntil:"networkidle"});
  await text(page,"求助 1 次 · 核对未通过 1 次");
  await field(page,"核对一条结果").fill("V001");
  await btn(page,"核对答案").click();
  await text(page,"已核对查询结果");
  await width(page,1440);
  await shot(page,"practice-result");
  console.log("Practice persisted across reloads; one hint, one correction, verified result");
}

async function workflows(browser,page) {
  const reviewer=await actor(browser,"reviewer");
  const helper=await actor(browser,"helper");
  await go(page,"workbench");
  await field(page,"要办理的任务").fill("查询余额大于10的车辆，最多返回20条");
  await btn(page,"生成任务计划").click();
  await page.locator(".tc-matches [data-template=query_objects]").click();
  await field(page,"筛选条件 1 属性").locator('option[value="balance"]').waitFor({state:"attached"});
  assert.equal(await field(page,"对象类型").inputValue(),"Vehicle");
  assert.equal(await field(page,"筛选条件 1 属性").inputValue(),"balance");
  assert.equal(await field(page,"筛选条件 1 比较").inputValue(),"gt");
  assert.equal(await field(page,"筛选条件 1 值").inputValue(),"10");
  assert.equal(await field(page,"最多返回条数").inputValue(),"20");
  await shot(page,"suggestions");
  await create(page);
  await page.reload({waitUntil:"networkidle"});
  await btn(page,"添加协作者").click();
  await select(page,"协作者","helper");
  await field(page,"明确查询范围").check();
  await btn(page,"确认授权").click();
  await btn(page,"撤销").waitFor();
  const ownerTask = page.url();
  await go(page,"tasks?tab=shared");
  await text(page,"没有有效的接力授权");
  await field(page,"接力方向").selectOption("issued");
  await page.locator(".tc-row").filter({hasText:"委托给"}).click();
  await btn(page,"撤销").waitFor();
  assert.equal(page.url(),ownerTask);
  await go(helper,"tasks?tab=shared");
  await helper.locator(".tc-row").first().click();
  await btn(helper,/继续检查/).click();
  await helper.getByText(/当前步骤由发起人处理/).waitFor();
  await shot(helper,"handoff");
  await btn(page,"撤销").click();
  await btn(page,"撤销").waitFor({state:"hidden"});
  await btn(page,"刷新进度").click();
  await page.getByText("1 / 5 步已完成",{exact:true}).waitFor();
  const queryUrl=page.url();
  await btn(page,"交给助手").click();
  const buddy=page.locator(".task-companion");
  await btn(buddy,"助手继续检查").click();
  await btn(buddy,"核对任务结果").click();
  await page.locator(".tc-table:visible").first().waitFor();
  assert.equal(page.url(),queryUrl);
  await text(page,"V001");
  await field(page,"在结果中搜索").fill("V002");
  assert.equal(await page.locator(".tc-table tbody tr").count(),1);
  await field(page,"在结果中搜索").fill("");
  await audit(page,"query");
  await shot(page,"query");
  await width(page,390); await shot(page,"query-mobile"); await width(page,1440);
  console.log("Verified query and handoff");
  if(cfg.scenario==="query") return;
  await open(page,"connect_data");
  await select(page,"数据源",/交易库/); await select(page,"数据表","vehicles");
  await create(page);
  const intakeUrl=page.url();
  await go(page,"assistant");
  await select(page,"选择要继续的任务",new URLSearchParams(intakeUrl.split("?")[1]).get("task"));
  await btn(buddy,"助手继续检查").click();
  await buddy.getByText(/4 \/ 5 步已完成 · 确认接入元数据 · 待确认/).waitFor();
  assert.equal(await btn(buddy,"助手继续检查").count(),0);
  await shot(page,"assistant");
  await btn(buddy,"查看任务详情").click();
  await btn(page,"刷新进度").waitFor();
  assert.equal(page.url(),intakeUrl);
  await finish(page);
  await open(page,"configure_mapping");
  await select(page,"数据源",/交易库/); await select(page,"数据表","vehicles");
  await btn(page,"从当前本体创建草稿").click();
  await select(page,"对象类型","Vehicle");
  await btn(page,"匹配同名字段").click();
  await field(page,"plate 主键").check();
  await audit(page,"mapping");
  await width(page,390); await shot(page,"mapping-mobile"); await width(page,1440);
  await select(page,"plate 转换","int");
  await create(page); await finish(page,undefined,"conversion");
  await go(page,"operations");
  await select(page,"按任务办理","publish_ontology");
  await select(page,"发布快照",/浏览器验收版/);
  await create(page); await finish(page);
  await open(page,"create_rule");
  await field(page,"规则名称").fill("余额不足");
  await select(page,"对象类型","Vehicle");
  await select(page,"违规条件 1 属性","balance");
  await select(page,"违规条件 1 比较","lt");
  await field(page,"违规条件 1 值").fill("115");
  await field(page,"Vehicle/V001").check();
  await create(page); await finish(page);
  await go(page,"state?type=Vehicle");
  await select(page,"按任务办理","analyze_anomaly");
  await select(page,"已发布规则",/余额不足/);
  assert.equal(await field(page,"对象类型").inputValue(),"Vehicle");
  await field(page,"Vehicle/V001").check();
  await field(page,"对比两个历史时点").check();
  await btn(page,"使用可用起止时间").click();
  await create(page); await finish(page);
  await text(page,"起止时点命中对比");
  await open(page,"build_dashboard");
  await field(page,"驾驶舱标题").fill("车辆余额核对");
  await select(page,"用对象类型创建查询","Vehicle");
  await btn(page,"查询并保存前 50 条").click();
  await page.locator(".tc-checks input:checked").first().waitFor();
  await create(page); await finish(page); await text(page,"V001"); await shot(page,"dashboard");
  await go(page,"capability?type=Vehicle&ref=Vehicle%2FV001");
  await select(page,"按任务办理","execute_action");
  await field(page,"目标对象").locator('option[value="Vehicle/V001"]').waitFor({state:"attached"});
  assert.equal(await field(page,"对象类型").inputValue(),"Vehicle");
  assert.equal(await field(page,"目标对象").inputValue(),"Vehicle/V001");
  await text(page,"将已发布能力登记为业务动作");
  await page.getByText("将已发布能力登记为业务动作",{exact:true}).click();
  await select(page,"已发布能力",/车辆充值/); await field(page,"balance").check();
  await btn(page,"登记动作并要求独立审批").click();
  await field(page,"动作参数 amount").fill("20");
  await create(page); await finish(page,reviewer,"reject");
  await text(page,"110"); await audit(page,"receipt"); await shot(page,"receipt");
  await open(page,"diagnose_repair");
  await field(page,"故障现象").fill("低于规则定义的余额");
  await select(page,"对象类型","Vehicle"); await select(page,"已发布规则",/余额不足/);
  await select(page,"故障对象","Vehicle/V001"); await select(page,"修复动作",/车辆充值/);
  await field(page,"动作参数 amount").fill("10");
  await create(page); await finish(page,reviewer); await text(page,"120");
  await go(page,"ontology",cfg.empty);
  await btn(page,"分步搭建本体").click();
  await btn(page,"检查并预览计划").waitFor();
  await field(page,"本体名称").fill("设施");
  for (const [i,name] of ["Device","Site"].entries()){
    if(i) await btn(page,"添加对象").click();
    await field(page,"对象名称").nth(i).fill(name);
    await field(page,"对象说明").nth(i).fill(i?"园区":"设备");
    await field(page,"对象 "+(i+1)+" 属性 1 名称").fill("code");
    await field(page,"主键").nth(i).check();
  }
  await btn(page,"添加关系").click(); await field(page,"关系名称").fill("locatedAt");
  await select(page,"起点对象","Device"); await select(page,"终点对象","Site");
  await select(page,"关系基数","many-to-one");
  await width(page,390);await audit(page,"model-mobile");await shot(page,"model-mobile");await width(page,1440);
  await create(page); await finish(page);
  console.log("Verified all ten guided templates");
}


async function virtual(page) {
  await open(page,"query_objects",cfg.virtual);
  await select(page,"对象类型","Vehicle");
  await select(page,"添加读取路径",/vehicles_ext/);
  await field(page,"minimum · balance 大于等于").fill("10");
  await btn(page,"上移").click();
  await width(page,390); await audit(page,"virtual-form"); await shot(page,"virtual-form"); await width(page,1440);
  await create(page); await finish(page);
  await text(page,"来源与合并"); await text(page.locator(".tc-table:visible"),"80");
  await page.getByText(/合并 2 条重复记录 · 1 个对象有冲突/).waitFor();
  await page.getByText(/核对本页的 1 处差异/).click();
  await text(page,"100");
  await shot(page,"virtual-result"); await width(page,390); await shot(page,"virtual-mobile");
  assert.ok(!await page.locator(".ai-fab").isVisible());
  await btn(page,"问一问").waitFor();
  assert.equal(await page.locator(".tc-table td[data-title]").evaluateAll(cells =>
    cells.filter(el=>el.offsetWidth && el.scrollWidth>el.clientWidth+1).length),0);
  await width(page,1440);
  await btn(page,"用这次查询创建看板").click();
  await btn(page.getByRole("dialog"),"保存查询").click();
  await page.locator(".tc-checks input:checked").first().waitFor();
  await create(page); await finish(page);
  await text(page,"80"); await text(page,"20");
  await shot(page,"virtual-dashboard");
  console.log("Verified scoped virtual query, path priority, conflicts and linked dashboard");
}

