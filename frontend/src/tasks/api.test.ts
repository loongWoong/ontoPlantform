import { beforeEach, expect, it, vi } from "vitest";
import { taskApi, type Run } from "./api";

const { get, post } = vi.hoisted(()=>({ get:vi.fn(), post:vi.fn() }));
vi.mock("../api",()=>({ workspaceApi:{get,post} }));
beforeEach(()=>{vi.clearAllMocks();});

it("预检和任务创建相互独立，默认不向模型发送意图",()=>{
  const inputs = {object_type:"X"};
  taskApi.recommend("w","查询 X");
  taskApi.validate("w","query_objects",inputs);
  expect(post.mock.calls.map(c=>c.slice(0,3))).toEqual([
    ["w","/task-guide/recommend",{intent:"查询 X",model:false}],
    ["w","/task-guide/validate",{template_id:"query_objects",inputs}],
  ]);
  taskApi.begin("w","new","query_objects",inputs,"proof",{id:"old",checkpoint_version:3} as Run);
  expect(post).toHaveBeenLastCalledWith("w","/task-guide/revise",{task_id:"old",replacement_id:"new",
    inputs,preview_digest:"proof",checkpoint_version:3});
});
it("协作范围只有选择的检查和建议权限，读取进度正确编码",()=>{
  taskApi.grant("w","t","helper",10,["inspect"],false);
  expect(post.mock.calls[0][2]).toMatchObject({task_id:"t",delegate_ref:"user:helper",
    scope:{operations:["task.read","evidence.read","task.resume"],steps:["inspect"]}});
  taskApi.progress("w","t/a","a&b");
  expect(get).toHaveBeenCalledWith("w","/task/t%2Fa/progress?grant_ref=a%26b");
});
it("检查、确认、保存和对账分别携带当前检查点，操作不隐式重试",()=>{
  const run={id:"t",checkpoint_version:7} as Run;
  taskApi.checks("w","t",7,"g");
  taskApi.resume("w","t",7,"publish");
  taskApi.saveVerifiedQuery("w",run);
  taskApi.reconcile("w",run);
  expect(post.mock.calls.map(c=>c.slice(1,3))).toEqual([
    ["/task/t/checks",{grant_ref:"g",checkpoint_version:7}],
    ["/task/t/resume",{patch:{approve_step:"publish"},checkpoint_version:7}],
    ["/task-guide/save-query",{task_id:"t",checkpoint_version:7}],
    ["/task-run/t/reconcile",{checkpoint_version:7}],
  ]);
});

