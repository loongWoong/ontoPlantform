import { useState } from "react";
import { CaretDown, Plus, Trash } from "@phosphor-icons/react";
import { api,type ObjectTypeSpec,type PropertySpec } from "../api";
import { Btn,Drawer,ErrorNote,Field,JsonField,Select,TextInput } from "../ui";
import { usePlatform,useAction } from "../store";
import { compileFields,compileMachine,fieldDraft,kinds,transitionsOf,type FieldDraft } from "../lib/modelDraft";

export function TypeDesigner({wid,name="",spec,names,onSaved,onClose}:{
  wid:string;name?:string;spec?:ObjectTypeSpec;names:string[];onSaved:(name:string)=>void;onClose:()=>void;
}){
  const {toast}=usePlatform();
  const [code,setCode]=useState(name);
  const [desc,setDesc]=useState(spec?.description||"");
  const [category,setCategory]=useState(spec?.category||"object");
  const [rows,setRows]=useState(()=>spec?Object.values(spec.properties).map(p=>fieldDraft(p,spec.identity)):[fieldDraft()]);
  const [expanded,setExpanded]=useState(spec?-1:0);
  const [error,setError]=useState("");
  const [machine,setMachine]=useState(String(spec?.state_machine?.field||""));
  const [edges,setEdges]=useState(()=>transitionsOf(spec));
  const [raw,setRaw]=useState<string|null>(null);
  const removed=Object.keys(spec?.properties||{}).filter(n=>!rows.some(r=>r.name.trim()===n));
  const update=(i:number,patch:Partial<FieldDraft>)=>setRows(rows.map((r,j)=>j===i?{...r,...patch}:r));
  function fields() {
    if(raw===null) return compileFields(rows,category,spec?.identity);
    const parsed=JSON.parse(raw);
    if(!Array.isArray(parsed.properties)||!Array.isArray(parsed.identity)) throw new Error("属性和身份键必须为数组");
    const data=compileFields(parsed.properties.map((p:PropertySpec)=>fieldDraft(p,parsed.identity)),category,parsed.identity);
    if(data.identity.length!==parsed.identity.length) throw new Error("身份键包含未声明的属性");
    return data;
  }
  function toggleRaw(){
    try{
      const data=fields();
      if(raw===null) setRaw(JSON.stringify(data,null,2));
      else {setRows(data.properties.map(p=>fieldDraft(p,data.identity)));setRaw(null);}
      setError("");
    }catch(e){setError((e as Error).message);}
  }
  const {run,running}=useAction(async()=>{
    try{
      const id=code.trim();
      if(!id||(!spec&&names.includes(id))) throw new Error("请填写不重复的对象标识");
      const data=fields();
      const state_machine=compileMachine(machine,edges,data.properties,spec?.state_machine);
      await api.addObject(wid,{name:id,description:desc.trim(),category,...data,state_machine});
      toast(id+" 已保存至草稿","ok");onSaved(id);
    }catch(e){setError((e as Error).message);}
  },[wid,code,desc,category,rows,machine,edges,raw,spec,names,onSaved]);
  return <Drawer wide title={spec?"编辑对象 · "+name:"新建对象"} sub="保存至草稿，发布后生效" onClose={onClose}
    footer={<>{error&&<ErrorNote text={error}/>}<Btn busy={running} data-capability="ontologies.upsert_object" onClick={()=>void run()}>保存对象</Btn><Btn variant="subtle" onClick={onClose}>取消</Btn></>}>
    <div className="designer">
      <div className="flow-grid">
        <Field label="对象标识"><TextInput disabled={!!spec} placeholder="Vehicle" value={code} onChange={e=>setCode(e.target.value)}/></Field>
        <Field label="对象类别"><Select value={category} onChange={e=>setCategory(e.target.value)}>
          <option value="object">普通对象</option><option value="event">事件</option><option value="value">值对象</option></Select></Field>
      </div>
      <Field label="业务含义"><TextInput value={desc} onChange={e=>setDesc(e.target.value)} placeholder="例如 车辆"/></Field>
      <div className="flow-heading"><h3>属性与约束 · {rows.length}</h3><Btn variant="link" size="sm" onClick={toggleRaw}>{raw===null?"高级 JSON":"应用并返回表单"}</Btn></div>
      {raw!==null?<JsonField label="属性与身份键" value={raw} onChange={setRaw} rows={16}/>:
        <>
        {rows.map((r,i)=>{
          const numeric=["number","integer"].includes(r.type);
          return <div className="property-row" key={i}>
            <div className="property-main">
              <TextInput aria-label={"属性标识 "+(i+1)} placeholder="属性标识" value={r.name} onChange={e=>{
                if(machine && machine===r.name) setMachine(e.target.value);
                update(i,{name:e.target.value});
              }}/>
              <Select aria-label={"属性类型 "+(i+1)} value={r.type} onChange={e=>update(i,{type:e.target.value})}>
                {kinds.map(k=><option key={k}>{k}</option>)}</Select>
              <label><input type="checkbox" checked={!!r.required} disabled={r.keyPart} onChange={e=>update(i,{required:e.target.checked})}/>必填</label>
              <label><input type="checkbox" checked={!!r.keyPart} disabled={!r.keyPart&&(category!=="object"||!["string","integer"].includes(r.type))}
                onChange={e=>update(i,{keyPart:e.target.checked,required:e.target.checked||r.required})}/>身份键</label>
              <Btn size="sm" variant="subtle" aria-expanded={expanded===i} onClick={()=>setExpanded(expanded===i?-1:i)}>约束 <CaretDown/></Btn>
              <Btn variant="link" aria-label={"移除属性 "+(i+1)} onClick={()=>{setRows(rows.filter((_,j)=>j!==i));setExpanded(-1);}}><Trash/></Btn>
            </div>
            {expanded===i&&<div className="flow-grid">
              <Field label="属性说明"><TextInput value={r.description||""} onChange={e=>update(i,{description:e.target.value})}/></Field>
              <Field label="派生表达式" hint="只读，例如 amount * 0.8；可引用同对象其他非派生属性">
                <TextInput placeholder="amount * 0.8" value={r.derived||""} onChange={e=>update(i,{derived:e.target.value})}/>
              </Field>
              <Field label="计量单位"><TextInput value={r.unit||""} onChange={e=>update(i,{unit:e.target.value})}/></Field>
              <Field label="枚举值"><TextInput placeholder="逗号分隔或 JSON 数组" value={r.enumText} onChange={e=>update(i,{enumText:e.target.value})}/></Field>
              <Field label="默认值"><TextInput value={r.defaultText} onChange={e=>update(i,{defaultText:e.target.value})}/></Field>
              {(numeric||r.minimum!=null||r.maximum!=null||r.precision!=null)&&(["minimum","maximum","precision"] as const).map((key,j)=>
                <Field label={["最小值","最大值","小数精度"][j]} key={key}><TextInput type="number" value={r[key]??""} onChange={e=>update(i,{[key]:e.target.value===""?null:Number(e.target.value)})}/></Field>)}
              <Field label="时间模式"><Select value={r.temporal||""} onChange={e=>update(i,{temporal:e.target.value})}>
                <option value="">未指定</option><option value="snapshot">快照</option><option value="history">历史</option></Select></Field>
              <label><input type="checkbox" checked={!!r.unique} onChange={e=>update(i,{unique:e.target.checked})}/>值唯一</label>
            </div>}
          </div>;
        })}
        <Btn size="sm" variant="subtle" onClick={()=>{setRows([...rows,fieldDraft()]);setExpanded(rows.length);}}><Plus/>添加属性</Btn>
        {removed.length>0&&<div className="banner warn">将移除或重命名属性 {removed.join("、")}</div>}
        <h3>状态机</h3>
        <Field label="状态属性"><Select value={machine} onChange={e=>setMachine(e.target.value)}>
          <option value="">不启用状态机</option>
          {rows.filter(r=>r.name).map((r,i)=><option key={i} value={r.name}>{r.name}</option>)}
          {machine&&!rows.some(r=>r.name===machine)&&<option value={machine}>{machine}（属性已移除）</option>}
        </Select></Field>
        {!machine&&spec?.state_machine&&<div className="banner warn">保存后会移除原有状态机</div>}
        {machine&&<>
          {edges.map((edge,i)=><div className="transition-row" key={i}>
            {(["from","to"] as const).map(side=><TextInput key={side} aria-label={side==="from"?"起始状态":"目标状态"} placeholder={side==="from"?"起始状态":"目标状态"}
              value={edge[side]} onChange={e=>setEdges(edges.map((item,j)=>i===j?{...item,[side]:e.target.value}:item))}/>)}
            <Btn size="sm" variant="link" onClick={()=>setEdges(edges.filter((_,j)=>j!==i))}>移除</Btn>
          </div>)}
          <Btn variant="subtle" size="sm" onClick={()=>setEdges([...edges,{from:"",to:""}])}><Plus/>添加状态转换</Btn>
        </>}
        </>}
    </div>
  </Drawer>;
}
