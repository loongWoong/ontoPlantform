import type { ObjectTypeSpec, PropertySpec } from "../api";

export const kinds = ["string", "number", "integer", "boolean", "datetime", "object", "array"];
export type FieldDraft = PropertySpec & { keyPart?: boolean; enumText: string; defaultText: string };
export type Transition = {from: string; to: string};
export const fieldDraft = (p: PropertySpec = {name:"",type:"string"}, identity:string[]=[]):FieldDraft => ({
  ...p, keyPart:identity.includes(p.name),
  enumText:p.enum?.length ? JSON.stringify(p.enum) : "",
  defaultText:p.default == null ? "" : JSON.stringify(p.default),
});

function scalar(raw:string, type:string, label:string):unknown {
  let v:unknown;
  if ((type==="string" || type==="datetime") && !raw.startsWith('"')) v=raw;
  else {
    try { v=JSON.parse(raw); } catch { throw new Error(label+" 的值格式不正确"); }
  }
  const ok = type==="array" ? Array.isArray(v) :
    type==="object" ? !!v && typeof v==="object" && !Array.isArray(v) :
    type==="integer" ? Number.isSafeInteger(v) :
    type==="number" ? Number.isFinite(v) : typeof v===(type==="datetime"?"string":type);
  if(!ok) throw new Error(label+" 应为 "+type);
  return v;
}

export function compileFields(rows:FieldDraft[], category:string, previous:string[]=[]) {
  const names = new Set<string>();
  const keys:string[]=[];
  const properties = rows.map(({keyPart,enumText,defaultText,...p},i)=>{
    p.name=p.name.trim();
    if (!p.name || names.has(p.name)) throw new Error("第 "+(i+1)+" 项属性名为空或重复");
    names.add(p.name);
    if(keyPart) {
      if(category!=="object" || !["string","integer"].includes(p.type)) throw new Error(p.name+" 不能作为身份键，请检查类别和属性类型");
      p.required=true;
      keys.push(p.name);
    }
    if(p.minimum!=null && p.maximum!=null && p.minimum>p.maximum) throw new Error(p.name+" 的最小值超过最大值");
    if(p.precision!=null && (!Number.isInteger(p.precision)||p.precision<0)) throw new Error(p.name+" 精度必须是非负整数");
    p.derived=(p.derived||"").trim();
    if(p.derived){
      if(keyPart) throw new Error(p.name+" 派生属性不能作为身份键");
      if(p.required) throw new Error(p.name+" 派生属性不能设为必填");
      if(p.default!=null) throw new Error(p.name+" 派生属性不能指定默认值");
      if(p.unique) throw new Error(p.name+" 派生属性不能设为唯一");
    } else delete p.derived;
    let values:unknown[]=[];
    if(enumText.trim().startsWith("[")) {
      try {values=JSON.parse(enumText);} catch {throw new Error(p.name+" 枚举数组格式有误");}
      values=values.map(v=>scalar(JSON.stringify(v),p.type,p.name));
    } else if(enumText.trim()) {
      values=enumText.split(/[,，]/).map(v=>scalar(v.trim(),p.type,p.name));
    }
    p.enum=values;
    p.default=defaultText.trim()?scalar(defaultText.trim(),p.type,p.name):null;
    if(!kinds.includes(p.type)) throw new Error(p.name+" 的类型不受支持");
    if(p.required && p.default!=null) throw new Error(p.name+" 已设为必填，不能同时指定默认值");
    if(!["integer","number"].includes(p.type) && (p.unit||p.minimum!=null||p.maximum!=null)) throw new Error(p.name+" 只有数值属性可以设置单位和范围");
    if(p.unique&&["object","array"].includes(p.type)) throw new Error(p.name+" 不能设置唯一约束");
    if(p.default!=null && values.length && !values.some(v=>JSON.stringify(v)===JSON.stringify(p.default))) throw new Error(p.name+" 的默认值不在枚举范围内");
    if(typeof p.default==="number" && ((p.minimum!=null && p.default<p.minimum)||(p.maximum!=null && p.default>p.maximum))) throw new Error(p.name+" 的默认值超出范围");
    return p;
  });
  const identity=[...previous.filter(n=>keys.includes(n)),...keys.filter(n=>!previous.includes(n))];
  return {properties,identity};
}

export function transitionsOf(spec?:ObjectTypeSpec):Transition[] {
  const edges=spec?.state_machine?.transitions as Record<string,string[]>|undefined;
  return Object.entries(edges||{}).flatMap(([from,targets])=>targets.map(to=>({from,to})));
}

export function compileMachine(field:string, edges:Transition[], properties:PropertySpec[], old?:ObjectTypeSpec["state_machine"]) {
  if(!field) return null;
  const prop=properties.find(p=>p.name===field);
  if(!prop||!edges.length) throw new Error("请指定状态属性和至少一条状态转换");
  const map=new Map<string,string[]>();
  for(const edge of edges){
    const from=edge.from.trim(),to=edge.to.trim();
    if(!from || !to) throw new Error("请补全状态转换的起点和终点");
    if(prop.enum?.length && (!prop.enum.includes(from)||!prop.enum.includes(to))) throw new Error("状态转换必须使用属性已声明的枚举值");
    const targets=map.get(from)||[];
    if(targets.includes(to)) throw new Error("状态转换重复："+from+" → "+to);
    map.set(from,[...targets,to]);
  }
  return {...old,field,transitions:Object.fromEntries(map)};
}

export function propertyPatch(schema:ObjectTypeSpec, current:Record<string,unknown>, edits:Record<string,string>) {
  const changed:Record<string,unknown> = Object.create(null);
  for(const [key,text] of Object.entries(edits)) {
    const p=schema.properties[key];
    if(!p || schema.identity?.includes(key)) throw new Error("不能更正属性 "+key);
    const value=p.type==="string" ? text : scalar(text,p.type,key);
    if(p.required&&value==="") throw new Error(key+" 为必填项");
    if(p.enum?.length && !p.enum.some(v=>JSON.stringify(v)===JSON.stringify(value))) throw new Error(key+" 不在枚举范围内");
    if(typeof value==="number" && ((p.minimum!=null&&value<p.minimum)||(p.maximum!=null&&value>p.maximum))) throw new Error(key+" 超出取值范围");
    if(JSON.stringify(current[key])!==JSON.stringify(value)) changed[key]=value;
  }
  return changed;
}
