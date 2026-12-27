import { describe, expect, it } from "vitest";
import type { Progress, Run, Template } from "./api";
import { allowedInputs, canReset, changeInputs, encodeClauses, groups, nextInstruction, nextStep,
  displayObjectRows, own, normalizeClauses, parseValue, queryClauses, routeInputs } from "./logic";

describe("任务表单", () => {
  it("十类入口互斥且完整", () => {
    expect(groups.flatMap(g => g.ids).sort()).toEqual(["analyze_anomaly", "build_dashboard", "configure_mapping",
      "connect_data", "create_ontology", "create_rule", "diagnose_repair", "execute_action",
      "publish_ontology", "query_objects"]);
  });
  it("仅发送模板字段，保留零值和显式否定", () => {
    const t = {fields: ["count","active","absent","placeholder","filters","paths"].map(key => ({key}))} as Template;
    expect(allowedInputs(t,{count:0,active:false,absent:null,placeholder:"",filters:{},paths:[],approval_ref:"invalid"}))
      .toEqual({count:0,active:false});
  });
  it("跨页面只传递匹配的对象和类型，忽略批准、凭据及变更参数", () => {
    const params = {type:"X",ref:"X/1",approval_ref:"fake",args:"{}",token:"private"};
    expect(routeInputs("execute_action",params)).toEqual({target:"X/1"});
    expect(routeInputs("diagnose_repair",params)).toEqual({object_ref:"X/1"});
    expect(routeInputs("analyze_anomaly",params)).toEqual({object_type:"X",object_refs:["X/1"]});
    expect(routeInputs("query_objects",params)).toEqual({object_type:"X"});
    expect(routeInputs("execute_action",{...params,ref:"Y/2"})).toEqual({object_type:"X"});
    expect(routeInputs("publish_ontology",params)).toEqual({});
  });
  it("更换类型会清空关联对象、读取计划、时间范围、条件及动作参数", () => {
    const prev = { limit:10, object_type:"Old", object_ref:"Old/1", object_refs:["Old/2"], target:"Old/1",
      condition:{}, rule_version:"old", filters:{}, capability_id:"old", action_ref:"old", paths:[{kind:"virtual"}],
      time_range:{start:"2025"}, args:{count:9}, key_fields:["old"], mappings:[{}] };
    expect(changeInputs(prev,"object_type","New")).toEqual({object_type:"New",limit:10});
    expect(prev.object_type).toBe("Old");
  });
  it("切换数据源只保留本体侧选择，切换草稿清空类型和映射", () => {
    const prev = {source:"s",dataset:"d",asset:"a",object_type:"Old",draft_ref:"v",key_fields:["x"],mappings:[{}]};
    expect(changeInputs(prev,"source","n")).toEqual({source:"n",object_type:"Old",draft_ref:"v"});
    expect(changeInputs(prev,"draft_ref","next")).toEqual({source:"s",dataset:"d",asset:"a",draft_ref:"next"});
  });
  it("无效布尔值和不精确整数留给校验器拒绝", () => {
    expect(parseValue("false","boolean")).toBe(false);
    expect(parseValue("no","boolean")).toBe("no");
    expect(parseValue("9007199254740993","integer")).toBe("9007199254740993");
    expect(parseValue("  ","number")).toBe("  ");
    expect(parseValue("-12.34","number")).toBe(-12.34);
  });
  it("保留多个上下界条件并解析中英文逗号", () => {
    const filters = {balance__gte:0,balance__lt:60,rank__in:"1，2,3",active:false};
    expect(encodeClauses(normalizeClauses(queryClauses(filters),[{name:"rank",type:"integer"}])))
      .toEqual({...filters,rank__in:[1,2,3]});
  });
  it("缺值、重复条件和非法布尔列表在请求前被拦截", () => {
    const c = {field:"flag",op:"eq",value:false};
    expect(()=>encodeClauses([c,c])).toThrow(/只能添加一次/);
    expect(()=>encodeClauses([{...c,value:""}])).toThrow(/补全/);
    expect(()=>normalizeClauses([{...c,op:"in",value:"true,x"}],[{name:"flag",type:"boolean"}])).toThrow(/布尔/);
    expect(normalizeClauses([{...c,op:"is_null"}],[])).toEqual([{field:"flag",op:"is_null"}]);
  });
  it("特殊键作为数据保留，不改变筛选对象原型",()=>{
    const data=encodeClauses([{field:"__proto__",op:"eq",value:"x"}]);
    expect(Object.getPrototypeOf(data)).toBeNull();
    expect(JSON.stringify(data)).toBe('{"__proto__":"x"}');
  });
});

describe("任务接力", () => {
  const t = { steps:[{id:"a",effect:"check"},{id:"b",effect:"draft"}] } as Template;
  const r = { status:"active", steps:[{id:"a",attempts:1,status:"succeeded"},{id:"b",attempts:0,status:"ready"}] } as Run;
  it("只能在尚未尝试写入时替换计划", () => {
    expect(nextStep(r)?.id).toBe("b");
    expect(canReset(r,t)).toBe(true);
    expect(canReset({...r,plan_stale:true}, t)).toBe(false);
    expect(canReset({...r,status:"reconciliation_required"},t)).toBe(false);
    expect(canReset({...r,status:"failed",steps:r.steps.map(s=>({...s,attempts:1}))},t)).toBe(false);
  });
  it.each([["confirm","核对影响"],["review","审批状态"],["reconcile","核对回执"],["return_to_owner","交回发起人"],
    ["refresh","不要重复执行"],["replan","新版本"],["resume","执行前会停下"]])("助手提示 %s", (action, expected) => {
    expect(nextInstruction({next_action:action} as Progress)).toContain(expected);
  });
});


describe("本体结果的可读列",()=>{
  it("保留原始属性与溯源同名列，首列显示可核对的对象标识",()=>{
    const rows = displayObjectRows([
      {id:"O1",properties:{"对象标识":"internal","采用来源":"via","操作":1,balance:0}},
      {id:"O2",properties:{"属性 · 对象标识":false}},
    ],[{name:"balance",description:"可用余额",unit:"元"}],[{source:"runtime",paths:[],conflicts:1}]);
    expect(Object.keys(rows[0])[0]).toBe("对象标识");
    expect(rows[0]).toMatchObject({"对象标识":"O1","属性 · 对象标识":"internal","属性 · 采用来源":"via",
      "采用来源":"当前运行时","属性 · 操作":1,"可用余额 · balance（元）":0});
    expect(rows[1]).toMatchObject({"属性 · 属性 · 对象标识":false});
  });
  it("属性名只匹配对象自身数据",()=>{
    const props = JSON.parse('{"constructor":false,"__proto__":"value"}');
    const [row] = displayObjectRows([{id:"A",properties:props}]);
    expect(own(row,"__proto__")).toBe("value");
    expect(own(row,"constructor")).toBe(false);
    expect(own({},"constructor")).toBeUndefined();
    expect(own({},"toString")).toBeUndefined();
  });
});
