import { useState } from "react";
import { api, type PlanSummary } from "../api";
import { useAction, usePlatform } from "../store";
import { Btn, ErrorNote, Field, Select, TextInput, useLoad } from "../ui";
import { newIdempotencyKey } from "../lib/idempotency";

// Sets are named application queries. No object rows are persisted in the browser.
export function ObjectSets({wid,type,plans,filters,ready,onOpen}: {
  wid:string; type:string; plans:PlanSummary[]; filters:Record<string,unknown>;
  ready:boolean; onOpen:(app:string,alias:string)=>void;
}) {
  const {go,toast} = usePlatform();
  const apps = useLoad(()=>api.applications(wid),[wid]);
  const drafts = apps.data?.filter(a=>a.lifecycle==="draft") ?? [];
  const [appId,setAppId] = useState("");
  const [name,setName] = useState("");
  const selected = drafts.find(a=>a.id===appId) ?? drafts[0];
  const sets = (apps.data ?? []).flatMap(app=>Object.values(app.queries ?? {})
    .filter(q=>q.object_type===type && q.alias.startsWith("set_") &&
      !plans.some(p=>p.app_id===app.id && p.alias===q.alias))
    .map(q=>({app,q})));
  const save = useAction(async()=>{
    if (!selected || !name.trim() || !ready) return;
    const alias = "set_" + newIdempotencyKey().replace(/-/g,"");
    await api.addQuery(wid,selected.id,{alias,title:name.trim(),object_type:type,filters,expand:[]});
    setName("");
    apps.reload();
    toast("已保存对象集合，打开时按当前权限重新查询","ok");
  },[selected,name,ready,wid,type,filters]);
  if (apps.error) return <ErrorNote text={apps.error} onRetry={apps.reload}/>;
  return <details className="flow-section">
    <summary>已保存的对象集合 · {sets.length}</summary>
    {sets.map(({app,q})=><div key={app.id+q.alias} className="flow-heading">
      <Btn size="sm" variant="link" onClick={()=>onOpen(app.id,q.alias)}>{q.title}</Btn>
      <small>{app.name} · {JSON.stringify(q.filters)}</small>
      <Btn size="sm" variant="subtle" onClick={()=>go("assistant",{set:`${app.id}|${q.alias}`})}>问 AI</Btn>
      <Btn size="sm" variant="subtle" onClick={()=>go("application",{app:app.id,alias:q.alias,tab:"queries"})}>管理</Btn>
    </div>)}
    {drafts.length ? <>
      <p className="muted">保存已执行的 {type} 查询条件。条件内容对应用读者可见，不保存实例数据。</p>
      <code>{JSON.stringify(filters)}</code>
      <div className="flow-grid">
        <Field label="保存至应用草稿"><Select value={selected.id} onChange={e=>setAppId(e.target.value)}>
          {drafts.map(a=><option key={a.id} value={a.id}>{a.name}</option>)}
        </Select></Field>
        <Field label="集合名称"><TextInput value={name} maxLength={80} onChange={e=>setName(e.target.value)}/></Field>
      </div>
      <Btn busy={save.running} disabled={!name.trim() || !ready} onClick={()=>void save.run()}>保存为对象集合</Btn>
    </> : !apps.loading && <Btn size="sm" variant="subtle" onClick={()=>go("application",{type})}>先创建应用草稿</Btn>}
  </details>;
}
