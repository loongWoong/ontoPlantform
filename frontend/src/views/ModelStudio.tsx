import { useState } from "react";
import { ArrowRight, Cube, Graph, Key, Plus, Stack, TreeStructure } from "@phosphor-icons/react";
import { api,type Ontology,type PropertySpec } from "../api";
import { Btn, ErrorNote, Select, TableWrap, Tag, TextInput, useLoad } from "../ui";
import { usePlatform } from "../store";
import { connections } from "../lib/objectFlow";
import { transitionsOf } from "../lib/modelDraft";

const categories:Record<string,string>={object:"普通对象",value:"值对象",event:"事件"};
const multiplicity:Record<string,string>={"one-to-one":"1 : 1","one-to-many":"1 : N","many-to-one":"N : 1","many-to-many":"N : N"};

function facets(p:PropertySpec){
  return [p.required&&"必填",p.unique&&"唯一",p.minimum!=null&&"≥ "+p.minimum,p.maximum!=null&&"≤ "+p.maximum,
    p.precision!=null&&"精度 "+p.precision,p.temporal==="snapshot"&&"快照",p.temporal==="history"&&"历史",
    p.default!=null&&"默认 "+JSON.stringify(p.default),p.enum?.length && "枚举 "+p.enum.join(" / ")].filter(Boolean).join(" · ");
}

export function ModelStudio({ont,selected,onSelect,edit,relation,term,create}:{
  ont:Ontology;selected:string;onSelect:(type:string)=>void;edit:(name:string)=>void;
  relation:(name:string)=>void;term:(name:string)=>void;create:(kind:"relation"|"term",name:string)=>void;
}){
  const {wid,go}=usePlatform();
  const [search,setSearch]=useState("");
  const [filter,setFilter]=useState("");
  const [tab,setTab]=useState("属性");
  const frozen=ont.lifecycle==="published";
  const usage=useLoad(async()=>{
    const [apps,caps,projections,contract]=await Promise.all([
      api.applications(wid!),api.capabilities(wid!),api.projections(wid!),api.queryCatalog(wid!)
    ]);
    return {apps,caps,projections,contract};
  },[wid,ont.version]);
  const items=Object.entries(ont.objects).filter(([name,obj])=>
    (!filter||filter===(obj.category||"object"))&&
    [name,obj.description,...Object.keys(obj.properties)].join(" ").toLowerCase().includes(search.trim().toLowerCase()));
  const current=items.find(([key])=>key===selected)||items[0];
  const type=current?.[0]||"";
  const obj=current?.[1];
  const edges=connections(ont.relations,type);
  const terms=Object.entries(ont.vocabulary).filter(([,t])=>t.concept===type || t.concept.startsWith(type+".") || edges.some(e=>e.relation===t.concept));
  const fields=Object.entries(obj?.properties||{});
  const links:{label:string;name:string;to:()=>void}[]=[];
  const data=usage.data;
  for(const p of data?.projections||[]) {
    for(const m of p.object_mappings.filter(m=>m.object_type===type))
      links.push({label:"投影",name:p.name+" / "+m.asset,to:()=>go("data",{type})});
  }
  for(const cap of data?.caps||[]) if(cap.target_type===type)
    links.push({label:"业务能力",name:cap.name,to:()=>go("capability",{type})});
  for(const app of data?.apps||[]) {
    for(const q of Object.values(app.queries||{})){
      const plan=data?.contract.plans.find(p=>p.app_id===app.id&&p.alias===q.alias);
      if(q.object_type===type||plan?.targets.includes(type)) links.push({label:plan?"外部查询":"本体查询",name:app.name+" / "+q.alias,to:()=>go("application",{app:app.id,tab:"queries",alias:q.alias})});
    }
    for(const v of Object.values(app.views||{})) if((v.query_alias?app.queries[v.query_alias]?.object_type:v.object_type)===type)
      links.push({label:"应用视图",name:app.name+" / "+v.alias,to:()=>go("application",{app:app.id,tab:"views"})});
  }
  const tabs: [string,number][]=[["属性",fields.length],["关系",edges.length],["业务术语",terms.length],["状态转换",transitionsOf(obj).length],["引用",links.length]];
  const select=(t:string)=>{setSearch("");setFilter("");onSelect(t);};
  return <section className="model-studio">
    <aside>
      <div className="flow-heading"><strong>对象目录</strong><Tag kind="plain">{items.length}</Tag></div>
      <TextInput aria-label="搜索对象与属性" value={search} onChange={e=>setSearch(e.target.value)} placeholder="搜索对象与属性"/>
      <Select aria-label="按类别筛选" value={filter} onChange={e=>setFilter(e.target.value)}>
        <option value="">全部类别</option>{Object.entries(categories).map(([k,v])=><option value={k} key={k}>{v}</option>)}
      </Select>
      <div className="model-tree">{items.map(([name,o])=>
        <button key={name} aria-pressed={name===type} onClick={()=>onSelect(name)}>
          <Cube size={17}/><span>{o.description||name}<small>{o.description?name:categories[o.category||"object"]}</small></span>
          <small>{Object.keys(o.properties).length}</small>
        </button>)}</div>
      {!frozen&&<Btn variant="subtle" onClick={()=>edit("")}><Plus/>新建对象</Btn>}
    </aside>
    {!obj?<article><h2>{search||filter?"没有匹配的对象":"从第一个业务对象开始"}</h2>
      {search||filter?<Btn variant="link" onClick={()=>select("")}>清除筛选</Btn>:<p>新建对象，定义身份键与属性，再建立业务关系。</p>}</article>:
    <article>
      <div className="flow-heading">
        <div className="model-title"><span><Cube size={24}/></span><div><h2>{obj.description||type}</h2><code>{type}</code></div></div>
        {frozen?<Btn onClick={()=>go("workbench",{type})}>对象工作台 <ArrowRight/></Btn>:<Btn onClick={()=>edit(type)}>编辑对象</Btn>}
      </div>
      <div className="model-facts">
        <span><Stack/>{categories[obj.category||"object"]}</span>
        <span><Key/>{obj.identity?.length?"身份键 "+obj.identity.join(" + "):"未声明身份键"}</span>
        <span><Graph/>{edges.filter(e=>e.direction==="in").length} 入边 / {edges.filter(e=>e.direction==="out").length} 出边</span>
        {obj.state_machine&&<span><TreeStructure/>状态字段 {String(obj.state_machine.field)}</span>}
      </div>
      <div className="subtabs" role="tablist" aria-label="对象详情">{tabs.map(([key,n])=>
        <button role="tab" key={key} aria-selected={tab===key} onClick={()=>setTab(key)}>{key} <small>{key==="引用"&&!data?"–":n}</small></button>)}</div>
      {tab==="属性"&&<TableWrap><table><thead><tr><th>属性标识</th><th>类型</th><th>单位</th><th>约束与默认值</th></tr></thead>
        <tbody>{fields.map(([name,p])=><tr key={name}><td className="wrap model-prop-name"><b>{name}</b> {obj.identity?.includes(name)&&<Key aria-label="身份键"/>}
          {p.description&&<div className="muted small">{p.description}</div>}</td>
          <td><code>{p.type}</code></td><td>{p.unit||"—"}</td><td className="wrap">{facets(p)||"—"}</td></tr>)}</tbody></table></TableWrap>}
      {tab==="关系"&&edges.map(e=>{
        const r=ont.relations[e.relation];
        return <div className="model-link" key={e.relation+e.direction}>
          <div><b>{r.description||e.relation}</b><small>{e.relation} · {e.direction==="out"?"出边":"入边"} {r.inverse&&" · 反向 "+r.inverse}</small></div>
          <span>{r.source} → {r.target} · {multiplicity[r.cardinality||""]||"未限定"}</span>
          <Btn variant="link" onClick={()=>select(e.target)}>查看 {e.target}</Btn>
          {!frozen&&<Btn variant="subtle" size="sm" onClick={()=>relation(e.relation)}>编辑</Btn>}
        </div>;
      })}
      {tab==="业务术语"&&terms.map(([name,t])=><div className="model-link" key={name}><b>{name}</b>
        <code>{t.concept}</code><span>{t.aliases?.join("、")}</span>
        {!frozen&&<Btn variant="link" onClick={()=>term(name)}>编辑</Btn>}</div>)}
      {tab==="状态转换"&&transitionsOf(obj).map(({from,to},i)=><div className="model-link" key={i}>
        <code>{String(obj.state_machine?.field)}</code><Tag kind="plain">{from}</Tag><ArrowRight/><Tag kind="ok">{to}</Tag>
      </div>)}
      {tab==="引用"&&<>
        {usage.error&&<ErrorNote text={usage.error} onRetry={usage.reload}/>}
        <p className="muted small">当前工作空间内可见的投影、能力、查询和视图。修订前请核对引用方。</p>
        {links.map((link,i)=><div key={i} className="model-link"><Tag kind="plain">{link.label}</Tag><strong>{link.name}</strong>
          <Btn size="sm" variant="link" onClick={link.to}>查看引用 <ArrowRight/></Btn></div>)}
      </>}
      {tabs.find(([key])=>key===tab)?.[1]===0 && (tab!=="引用"||data)&&<p className="model-empty">该对象暂无{tab}</p>}
      <footer>
        {!frozen && tab==="关系"&&<Btn variant="subtle" onClick={()=>create("relation",type)}>新建关系</Btn>}
        {!frozen && tab==="业务术语"&&<Btn variant="subtle" onClick={()=>create("term",type)}>关联术语</Btn>}
        {frozen&&<><Btn variant="subtle" onClick={()=>go("data",{type})}>接入数据</Btn><Btn variant="subtle" onClick={()=>go("state",{type})}>查看实例</Btn>
          <Btn variant="subtle" onClick={()=>go("application",{type,tab:"queries"})}>配置查询</Btn></>}
      </footer>
    </article>}
  </section>;
}
