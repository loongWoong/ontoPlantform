import { useState } from "react";
import { api, assetNames, type AppQuery, type DataSource, type ObjectTypeSpec, type QueryCatalog } from "../api";
import { useAction, usePlatform } from "../store";
import { Btn, Drawer, ErrorNote, Field, JsonField, Loading, Select, TextInput, useLoad } from "../ui";
import { connections } from "../lib/objectFlow";

type Mapping = {
  object_type: string; source_id: string; asset: string; id_field: string;
  fields: { property: string; source_field: string; unit?: string }[];
};
type Join = {local: string; remote: string; target: Mapping};
type Spec = {
  readers: string[]; root: Mapping; joins?: Record<string,Join>; params?: Record<string,string>;
  allow_agent?: boolean; timeout_ms?: number; max_related?: number; cache_seconds?: number; limit?: number;
  window?: { start: string; end: string; days: number };
};

function initial(type: string, obj: ObjectTypeSpec): Mapping {
  return {object_type:type, source_id:"", asset:"", id_field:obj.identity?.[0] || "id", fields:[]};
}

export function MappingFields({value, onChange, obj, sources, fixed}: {
  value: Mapping; onChange: (m: Mapping) => void; obj: ObjectTypeSpec; sources: DataSource[]; fixed?: boolean;
}) {
  const source = sources.find(s => s.id === value.source_id);
  const assets = source ? assetNames(source) : [];
  function update(prop:string, field:string|null) {
    const fields = value.fields.filter(f => f.property !== prop);
    const unit = obj.properties[prop].unit;
    if (field != null) fields.push({property:prop, source_field:field, ...(unit ? {unit} : {})});
    onChange({...value,fields});
  }
  return <section className="flow-section">
    <div className="flow-heading"><h3>{obj.description} · {value.object_type}</h3>
      <Btn size="sm" variant="subtle" onClick={() => onChange({...value,fields:Object.entries(obj.properties).map(([property,p]) =>
        value.fields.find(f=>f.property===property) || {property,source_field:property,...(p.unit ? {unit:p.unit} : {})})})}>补齐同名字段</Btn></div>
    {!fixed && <Field label="数据源"><Select value={value.source_id} onChange={e=>onChange({...value,source_id:e.target.value,asset:""})}>
      <option value="">选择数据源</option>{sources.map(s=><option key={s.id} value={s.id}>{s.name} · {s.kind}</option>)}</Select></Field>}
    <div className="flow-grid">
      <Field label="数据资产"><Select value={value.asset} onChange={e=>onChange({...value,asset:e.target.value})}>
        <option value="">选择表或接口</option>{assets.map(a=><option key={a}>{a}</option>)}</Select></Field>
      <Field label="源主键列"><TextInput value={value.id_field} onChange={e=>onChange({...value,id_field:e.target.value})}/></Field>
    </div>
    {Object.entries(obj.properties).map(([prop,p])=>{
      const f = value.fields.find(item=>item.property===prop);
      return <div key={prop} className="flow-grid">
        <label className="flow-label"><input type="checkbox" checked={!!f} onChange={()=>update(prop,f?null:prop)}/>
          {prop} <small>{p.type} {p.unit} {p.required && "必填"}</small></label>
        <TextInput disabled={!f} aria-label={prop+" 源字段"} placeholder="未映射" value={f?.source_field||""} onChange={e=>update(prop,e.target.value)}/>
      </div>;
    })}
  </section>;
}

export function ReadBinding({appId, query, catalog, onClose, onSaved}: {
  appId:string; query:AppQuery; catalog:QueryCatalog; onClose:()=>void; onSaved:()=>void;
}) {
  const {wid,params} = usePlatform();
  const load = useLoad(async()=>{
    const [row,sources] = await Promise.all([api.readPlan(wid!,appId,query.alias), api.datasources(wid!)]);
    const obj = catalog.objects[query.object_type];
    if (!obj) throw new Error("请先发布查询对应的对象类型");
    const existing = row.spec as Spec|null;
    const changedType = existing && existing.root.object_type !== query.object_type;
    const root = existing && !changedType ? existing.root : initial(query.object_type,obj);
    if (!existing && sources.some(s=>s.id===params.source)) root.source_id=params.source;
    const joins: Record<string,Join> = {};
    const edges = connections(catalog.relations,query.object_type);
    for(const e of query.expand){
      const edge=edges.find(item=>item.relation===e.relation && item.direction===e.direction);
      if (!edge) throw new Error("请检查已发布关系的方向："+e.relation);
      const old = changedType ? undefined : existing?.joins?.[e.relation];
      joins[e.relation] = old?.target.object_type === edge.target ? old :
        {local:"$id",remote:"$id",target:initial(edge.target,catalog.objects[edge.target])};
    }
    return {sources,bound:!!existing,spec:{readers:[],...(changedType ? null : existing),root,joins}};
  },[wid,appId,query.alias]);
  if (!load.data) return <Drawer title="读取绑定" onClose={onClose}>{load.error ? <ErrorNote text={load.error} onRetry={load.reload}/> : <Loading/>}</Drawer>;
  return <BindingForm {...load.data} appId={appId} query={query} catalog={catalog} onClose={onClose} onSaved={onSaved}/>;
}

function BindingForm({appId,query,catalog,onClose,onSaved,sources,bound,spec}:{
  appId:string; query:AppQuery; catalog:QueryCatalog; onClose:()=>void; onSaved:()=>void;
  sources: DataSource[]; bound:boolean; spec:Spec;
}) {
  const {wid,toast,confirm} = usePlatform();
  const [draft,setDraft] = useState(spec);
  const [raw,setRaw] = useState<string|null>(null);
  const [readers,setReaders] = useState(spec.readers.join(", "));
  const [inputs,setInputs] = useState(Object.entries(spec.params || {}));
  const [error,setError] = useState("");
  const patch = (changes:Partial<Spec>) => setDraft({...draft,...changes});
  const keys = (m:Mapping)=>["$id",...m.fields.map(f=>f.property)];
  const value = {...draft,readers:readers.split(/[,，\s]+/).filter(Boolean),params:Object.fromEntries(inputs)};
  const {run,running} = useAction(async()=>{
    try {
      if (raw===null && (inputs.some(([name])=>!name.trim()) || new Set(inputs.map(([name])=>name)).size!==inputs.length))
        throw new Error("参数名需要填写且不能重复");
      const plan = raw===null ? value : JSON.parse(raw);
      if (!plan || !plan.readers?.length) throw new Error("请指定至少一位读取账号");
      await api.readPlan(wid!,appId,query.alias,plan);
      toast("绑定已发布，可运行查询验证","ok");
      onSaved();
    } catch(e){setError((e as Error).message);}
  },[raw,value,wid,appId,query.alias,onSaved]);
  return <Drawer wide title={"配置外部读取 · "+query.alias} sub="仅勾选需要读取的属性。发布时校验已发布本体和源字段。" onClose={onClose}
    footer={<>
      {error && <ErrorNote text={error}/>}
      <Btn busy={running} onClick={()=>void run()}>校验并发布</Btn>
      <Btn variant="subtle" onClick={()=>setRaw(raw===null ? JSON.stringify(value,null,2):null)}>{raw===null?"高级 JSON":"放弃 JSON 修改"}</Btn>
      {bound && <Btn variant="subtle" onClick={()=>confirm({title:"解除外部绑定",body:"该查询将恢复读取本体实例。",danger:true,run:async()=>{
        await api.readPlan(wid!,appId,query.alias,null);onSaved();
      }})}>解除绑定</Btn>}
    </>}>
    {raw!==null ? <JsonField label="完整配置" value={raw} onChange={setRaw} rows={26}/> : <>
      {!sources.length && <ErrorNote text="请先在数据页连接数据源。"/>}
      <MappingFields obj={catalog.objects[query.object_type]} sources={sources} value={draft.root} onChange={root=>patch({root})}/>
      {Object.entries(draft.joins||{}).map(([relation,j])=>{
        const change = (v:Partial<Join>)=>patch({joins:{...draft.joins,[relation]:{...j,...v}}});
        return <section key={relation} className="flow-section">
          <h3>展开关系 · {relation} · {query.expand.find(e=>e.relation===relation)?.direction==="in"?"反向":"正向"}</h3>
          <MappingFields obj={catalog.objects[j.target.object_type]} sources={sources} value={j.target} onChange={target=>change({target})}/>
          <div className="flow-grid">{(["local","remote"] as const).map(side=>{
            const m=side==="local"?draft.root:j.target;
            return <Field key={side} label={m.object_type+" 关联键"}><Select value={j[side]} onChange={e=>change({[side]:e.target.value})}>
              {keys(m).map(k=><option key={k} value={k}>{k==="$id"?"对象主键":k}</option>)}</Select></Field>;
          })}</div>
        </section>;
      })}
      <section className="flow-section">
        <div className="flow-heading"><h3>运行参数</h3><Btn size="sm" variant="subtle" onClick={()=>setInputs([...inputs,["","$id"]])}>添加参数</Btn></div>
        {inputs.map(([name,expr],i)=><div className="flow-grid" key={i}>
          <TextInput aria-label="参数名称" placeholder="参数名称" value={name} onChange={e=>setInputs(inputs.map((pair,n)=>n===i?[e.target.value,expr]:pair))}/>
          <div className="flow-label"><Select aria-label="参数条件" value={expr} onChange={e=>setInputs(inputs.map((pair,n)=>n===i?[name,e.target.value]:pair))}>
            {keys(draft.root).flatMap(k=>["","__gt","__gte","__lt","__lte"].map((op,n)=><option key={k+op} value={k+op}>{k} {["=",">","≥","<","≤"][n]}</option>))}
          </Select><Btn size="sm" variant="link" onClick={()=>setInputs(inputs.filter((_,n)=>n!==i))}>删除</Btn></div>
        </div>)}
        <label className="flow-label"><input type="checkbox" checked={!!draft.window} onChange={e=>patch({window:e.target.checked ? {start:inputs.find(p=>p[1].endsWith("__gte"))?.[0]||"",end:inputs.find(p=>p[1].endsWith("__lt"))?.[0]||"",days:31}:undefined})}/>限制日期区间（同一属性 ≥ 起始且 &lt; 结束）</label>
        {draft.window && <div className="flow-grid">{(["start","end"] as const).map(side=><Field key={side} label={side==="start"?"起始参数":"结束参数"}>
          <Select value={draft.window![side]} onChange={e=>patch({window:{...draft.window!,[side]:e.target.value}})}>
            <option value="">选择参数</option>{inputs.map(([n])=><option key={n}>{n}</option>)}</Select></Field>)}
          <Field label="最多天数"><TextInput type="number" value={draft.window.days} onChange={e=>patch({window:{...draft.window!,days:Number(e.target.value)}})}/></Field>
        </div>}
      </section>
      <section className="flow-section">
        <h3>访问与资源限制</h3>
        <Field label="读取账号" hint="用逗号分隔，需已有工作空间读取权限"><TextInput value={readers} onChange={e=>setReaders(e.target.value)}/></Field>
        <label className="flow-label"><input type="checkbox" checked={!!draft.allow_agent} onChange={e=>patch({allow_agent:e.target.checked})}/>允许智能体读取并向模型发送查询结果</label>
        <div className="flow-grid">{([["limit","每页对象",50],["max_related","每条关系上限",500],["timeout_ms","超时（毫秒）",3000],["cache_seconds","缓存（秒）",0]] as const).map(([key,label,fallback])=>
          <Field key={key} label={label}><TextInput type="number" value={draft[key]??fallback} onChange={e=>patch({[key]:Number(e.target.value)})}/></Field>)}</div>
      </section>
    </>}
  </Drawer>;
}
