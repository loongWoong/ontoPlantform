import { describe, it, expect } from "vitest";
import { connections, objectFlow, parameterValues } from "./objectFlow";
import type { Application, PlanSummary, QueryCatalog } from "../api";

const plan:PlanSummary={app_id:"a",alias:"trace",revision:"r",allowed:true,targets:["Split"],inputs:[
  {name:"plate",type:"string",property:"plate",op:"eq"},
  {name:"count",type:"integer",property:"n",op:"gt"},
  {name:"ready",type:"boolean",property:"ready",op:"eq"},
]};
const catalog:QueryCatalog={objects:{},relations:{
  split_of:{source:"Split",target:"Pass",name:"split_of",description:""},
  exits:{source:"Pass",target:"Gate",name:"exits",description:""},
},plans:[plan]};
const app={id:"a",queries:{trace:{alias:"trace",object_type:"Pass"}},views:{main:{query_alias:"trace"}}} as unknown as Application;
describe("对象工作台",()=>{
  it("按对象推导关系方向",()=>{
    expect(connections(catalog.relations,"Pass")).toEqual([
      {relation:"split_of",target:"Split",direction:"in"},
      {relation:"exits",target:"Gate",direction:"out"},
    ]);
  });
  it("外部查询关联两端，查询视图沿用根对象",()=>{
    expect(objectFlow("Split",catalog,[app],[],[]).external).toHaveLength(1);
    expect(objectFlow("Pass",catalog,[app],[],[]).views).toHaveLength(1);
    expect(objectFlow("Gate",catalog,[app],[],[]).queries).toHaveLength(0);
  });
  it("绑定按应用和权限隔离",()=>{
    const denied={...catalog,plans:[{...plan,allowed:false}]};
    expect(objectFlow("Pass",denied,[app],[],[]).external).toHaveLength(0);
    expect(objectFlow("Pass",catalog,[{...app,id:"b"}],[],[]).external).toHaveLength(0);
  });
  it("参数保留前导零且按契约转换",()=>{
    expect(parameterValues(plan,{plate:"001",count:"0",ready:"false",ignored:"x"})).toEqual({plate:"001",count:0,ready:false});
    expect(()=>parameterValues(plan,{plate:"001",count:"1.1",ready:"false"})).toThrow();
    expect(()=>parameterValues(plan,{})).toThrow();
  });
});
