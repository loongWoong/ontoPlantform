import { useState } from "react";
import { ArrowRight, Database, Graph, Lightning, Layout, CaretRight } from "@phosphor-icons/react";
import type { Application, Capability, Projection, QueryCatalog } from "../api";
import { usePlatform } from "../store";
import { Btn, Tag, TextInput } from "../ui";
import { objectFlow } from "../lib/objectFlow";
import "./objectFlow.css";

export function ObjectWorkspace({ catalog, apps, caps, projections }: {
  catalog: QueryCatalog; apps: Application[]; caps: Capability[]; projections: Projection[];
}) {
  const { go, params } = usePlatform();
  const [search, setSearch] = useState("");
  const entries = Object.entries(catalog.objects);
  const filtered = entries.filter(([name,o]) => [name,o.description,...Object.keys(o.properties)].join(" ").toLowerCase().includes(search.trim().toLowerCase()));
  const selected = filtered.find(([name]) => name === params.type) || filtered[0];
  if (!entries.length) return null;
  const type = selected?.[0] || "";
  const obj = selected?.[1];
  const flow = objectFlow(type, catalog, apps, caps, projections);
  const open = (name: string) => { setSearch(""); go("workbench", { type: name }); };
  const query = (app: Application, alias: string) => go("application", { app: app.id, tab: "queries", alias });
  return <section className="object-space" aria-label="对象工作台">
    <aside>
      <header><b>本体对象</b><span>{filtered.length} / {entries.length}</span></header>
      <TextInput aria-label="查找对象" placeholder="按名称、属性查找" value={search} onChange={e => setSearch(e.target.value)} />
      <div className="object-list">
        {filtered.map(([name,o]) => <button key={name} type="button" aria-pressed={type===name} onClick={() => open(name)}>
          <span>{o.description || name}<small>{name}</small></span><CaretRight size={14} />
        </button>)}
      </div>
    </aside>
    {!obj ? <article>没有匹配的对象。<Btn variant="link" onClick={() => setSearch("")}>清空筛选</Btn></article> :
    <article>
      <header><div><small>已发布本体 · v{catalog.version}</small><h2>{obj.description || type} <code>{type}</code></h2></div>
        <Btn variant="subtle" size="sm" onClick={() => go("ontology",{type})}>查看定义</Btn></header>
      <div className="object-props">{Object.entries(obj.properties).map(([name,p]) =>
        <span key={name} title={p.description}>{name}{p.required && "*"} <small>{p.type} {p.unit}</small></span>)}
        {!!obj.identity?.length && <Tag kind="ok">主键 {obj.identity.join(" + ")}</Tag>}</div>
      <div className="object-line"><b><Graph/>关系</b><div>
        {flow.edges.map(e => <button key={e.relation+e.direction} onClick={() => open(e.target)}>
          {e.relation} {e.direction === "out" ? "→" : "←"} {e.target}</button>)}
        {!flow.edges.length && <span>未定义入边或出边</span>}</div>
        <Btn size="sm" variant="link" onClick={() => go("ontology",{ type, panel:"relation" })}>关系建模</Btn></div>
      <div className="object-line"><b><Database/>数据</b><div>
        {flow.mappings.map(p => <button key={p.id} onClick={() => go("data",{type})}>投影 · {p.name}</button>)}
        {flow.external.map(({app,q}) => <button key={app.id+q.alias} onClick={() => query(app,q.alias)}>外部只读 · {q.title || q.alias}</button>)}
        {!flow.mappings.length && !flow.external.length && <span>未配置可用的读取路径</span>}</div>
        <Btn size="sm" variant="link" onClick={() => go("data",{type})}>接入数据</Btn></div>
      <div className="object-line"><b><Lightning/>能力</b><div>
        {flow.actions.map(c => <button key={c.id} onClick={() => go("capability",{type})}>{c.name} · {c.lifecycle==="published"?"已发布":"草稿"}</button>)}
        {!flow.actions.length && <span>暂无针对该对象的动作</span>}</div>
        <Btn size="sm" variant="link" onClick={() => go("capability",{type, create:"1"})}>创建能力</Btn></div>
      <div className="object-line"><b><Layout/>应用</b><div>
        {flow.queries.map(({app,q,plan}) => <button key={app.id+q.alias} onClick={() => query(app,q.alias)}>
          {app.name} / {q.title || q.alias}{plan && !plan.allowed && " · 未授权"}</button>)}
        {flow.views.map(({app,view}) => <button key={app.id+view.alias} onClick={() => go("application",{app:app.id,tab:"views"})}>视图 · {view.title || view.alias}</button>)}
        {!flow.queries.length && !flow.views.length && <span>还没有查询或视图</span>}</div>
        <Btn size="sm" variant="link" onClick={() => go("application",{type,tab:"queries"})}>编排查询</Btn></div>
      <footer><Btn variant="subtle" onClick={() => go("state",{type})}>查看本体实例</Btn>
        {flow.external.length ? <Btn onClick={() => query(flow.external[0].app,flow.external[0].q.alias)}>验证外部查询 <ArrowRight/></Btn> :
          <Btn onClick={() => go("application",{type,tab:"queries"})}>配置应用查询 <ArrowRight/></Btn>}</footer>
    </article>}
  </section>;
}
