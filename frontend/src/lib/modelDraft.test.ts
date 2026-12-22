import { describe,expect,it } from "vitest";
import { compileFields, compileMachine, fieldDraft, propertyPatch, transitionsOf } from "./modelDraft";
import { buildFilters } from "../ui";
const spec={name:"Order",description:"订单",identity:["id"],properties:{
  id:{name:"id",type:"string",required:true},
  amount:{name:"amount",type:"number",minimum:0,precision:2,unit:"元",default:0},
  status:{name:"status",type:"string",enum:["new","done"]},
},state_machine:{field:"status",transitions:{new:["done"]}}};
describe("本体设计与实例更正",()=>{
  const rows=Object.values(spec.properties).map(p=>fieldDraft(p,spec.identity));
  it("保留身份、精度、默认值、枚举与状态机",()=>{
    const result=compileFields(rows,"object");
    expect(result.identity).toEqual(["id"]);
    expect(result.properties[1]).toMatchObject(spec.properties.amount);
    expect(compileMachine("status",transitionsOf(spec),result.properties)).toEqual(spec.state_machine);
  });
  it("拒绝错误的身份与取值约束",()=>{
    expect(()=>compileFields(rows,"event")).toThrow();
    expect(()=>compileFields([...rows,rows[0]],"object")).toThrow();
    expect(()=>compileFields([{...rows[1],keyPart:true}],"object")).toThrow();
    expect(()=>compileFields([{...rows[1],required:true}],"object")).toThrow();
    expect(()=>compileFields([{...rows[1],maximum:-1}],"object")).toThrow();
    expect(()=>compileFields([{...rows[2],defaultText:"other"}],"object")).toThrow();
  });
  it("拒绝非法状态",()=>{
    expect(()=>compileMachine("status",[{from:"new",to:"bad"}],Object.values(spec.properties))).toThrow();
  });
  it("实例仅提交合法变更",()=>{
    expect(propertyPatch(spec,{amount:1,status:"new"},{amount:"1",status:"done"})).toEqual({status:"done"});
    expect(()=>propertyPatch(spec,{},{id:"1"})).toThrow();
    expect(()=>propertyPatch(spec,{},{amount:"-3"})).toThrow();
  });
  it("按属性类型解释数值样式的文本",()=>{
    expect(buildFilters([{prop:"id",value:"100",op:""},{prop:"amount",value:"100",op:"gt"}],spec.properties)).toEqual({id:"100",amount__gt:100});
  });
});
