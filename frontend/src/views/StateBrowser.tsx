import { TaskEntry } from "../tasks/TaskEntry";
import { ObjectSets } from "./ObjectSets";
import { ExternalPanel } from "./ExternalPanel";
import { propertyPatch } from "../lib/modelDraft";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowClockwise, ArrowRight, MagnifyingGlass } from "@phosphor-icons/react";
import {
  api, type AuditEvent, type BusinessMetricDefinition, type Capability,
  type DataSource, type Obj, type ObjectTypeSpec, type Projection, type StateSnapshot,
} from "../api";
import { useAction, usePlatform } from "../store";
import {
  Btn, Card, Collapsible, Drawer, Empty, ErrorNote, Field, FilterRowEditor,
  Loading, ObjectTable, PageHead, Select, TableWrap, Tag, TextInput,
  buildFilters, useLoad, type FilterRow,
} from "../ui";

/** 关系浏览路径随 URL 保存，跨对象类型重新挂载后仍可一键返回。 */
function readTrail(raw: string | undefined): string[] {
  if (!raw) return [];
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!Array.isArray(parsed)) return [];
    return parsed
      .filter((item): item is string => typeof item === "string" && item.includes("/"))
      .slice(0, 40);
  } catch {
    return [];
  }
}

type StateQuery = {
  type: string; filters: Record<string, unknown>;
  saved?: {app: string; alias: string};
};

interface BrowseContext {
  type: string;
  filters: FilterRow[];
  query: StateQuery | null;
}

/** 对象详情跳转前把列表的筛选条件/已应用查询随 URL 带走，返回时恢复。 */
function readBrowseContext(raw: string | undefined): BrowseContext | null {
  if (!raw) return null;
  try {
    const parsed = JSON.parse(raw) as Partial<BrowseContext> | null;
    if (!parsed || typeof parsed.type !== "string" || !Array.isArray(parsed.filters)) return null;
    const filters = parsed.filters
      .filter((row): row is FilterRow => !!row && typeof row === "object"
        && typeof row.prop === "string" && typeof row.op === "string"
        && typeof row.value === "string")
      .slice(0, 30);
    const candidate = parsed.query as Partial<StateQuery> | null | undefined;
    let query: StateQuery | null = null;
    if (candidate && typeof candidate.type === "string"
        && candidate.filters && typeof candidate.filters === "object") {
      const saved = candidate.saved;
      query = {
        type: candidate.type,
        filters: candidate.filters as Record<string, unknown>,
        ...(saved && typeof saved.app === "string" && typeof saved.alias === "string"
          ? {saved: {app: saved.app, alias: saved.alias}} : {}),
      };
    }
    return {type: parsed.type, filters, query};
  } catch {
    return null;
  }
}

function encodeBrowseContext(type: string, filters: FilterRow[],
                              query: StateQuery | null): string | undefined {
  if (!type) return undefined;
  if (!filters.length && !query?.saved && !Object.keys(query?.filters || {}).length) return undefined;
  return JSON.stringify({type, filters, query: query ?? null});
}

import type { ChangeEvent } from "../api";
import { ValueView } from "../components/ValueView";
import { LineageDrawer } from "../components/LineageDrawer";
import { formatLocal, toUtcIso } from "../lib/time";
import { valuePreview } from "../lib/value";
import { auditActionLabel } from "../lib/auditLabels";

export function StateView() {
  const { wid, objectTypes, params, go } = usePlatform();
  const browseContext = readBrowseContext(params.ctx);
  const initialContext = browseContext?.type === (params.type || "") ? browseContext : null;
  const [type, setType] = useState(params.type || objectTypes[0] || "");
  const catalog=useLoad(()=>api.queryCatalog(wid!),[wid]);
  const [external, setExternal] = useState(false);
  const plans = catalog.data?.plans ?? [];
  const [filters, setFilters] = useState<FilterRow[]>(() => initialContext?.filters ?? []);
  const [query, setQuery] = useState<StateQuery | null>(() => initialContext?.query ?? null);
  const [trail, setTrail] = useState<string[]>(() => readTrail(params.trail));
  const [openRef, setOpenRef] = useState<string | null>(params.ref || null);
  const mountedWid = useRef(wid);

  useEffect(() => { if (!type && objectTypes[0]) setType(objectTypes[0]); }, [objectTypes, type]);
  useEffect(() => {
    if (mountedWid.current === wid) return;
    mountedWid.current = wid;
    setQuery(null); setOpenRef(null); setFilters([]); setTrail([]);
  }, [wid]);
  useEffect(() => { setOpenRef(params.ref || null); }, [params.ref]);
  useEffect(() => { setTrail(readTrail(params.trail)); }, [params.trail]);
  useEffect(() => {
    if (!objectTypes.length) return;
    const restore = (nextType: string) => {
      const saved = readBrowseContext(params.ctx);
      if (saved && saved.type === nextType) {
        setFilters(saved.filters);
        setQuery(saved.query ?? {type: nextType, filters: {}});
      } else {
        setFilters([]);
        setQuery({type: nextType, filters: {}});
      }
    };
    const refType = params.ref?.split("/")[0];
    if (refType && objectTypes.includes(refType)) {
      setType(refType);
      restore(refType);
      return;
    }
    if (params.type && objectTypes.includes(params.type)) {
      setType(params.type);
      restore(params.type);
      return;
    }
    if (!query && !params.ref) setQuery({ type: objectTypes[0], filters: {} });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [objectTypes, params.type]);

  const loaded = useLoad(
    async () => {
      if (!wid || !query || external) return {query, rows: [] as Obj[]};
      if (!query.saved) return {query, rows: await api.find(wid, query.type, stringify(query.filters))};
      const result = await api.runQuery(wid,query.saved.app,query.saved.alias);
      if (result.meta || result.objects.some(o=>o.type !== query.type)) {
        throw new Error("集合来源已变更，请刷新目录并核对绑定");
      }
      return {query, rows: result.objects};
    },
    [wid, query, external],
  );

  // A response belongs to one query, even in the render before useLoad starts the next request.
  const results = {
    ...loaded,
    data: loaded.data?.query === query ? loaded.data.rows : null,
    loading: loaded.loading || (!loaded.error && loaded.data?.query !== query),
  };

  const openObject = (ref: string) => {
    const [refType] = ref.split("/");
    setTrail([]);
    setOpenRef(ref);
    if (refType) setType(refType);
    const context = encodeBrowseContext(type, filters, query);
    go("state", {
      ...(refType ? {type: refType} : {}), ref,
      ...(context ? {ctx: context} : {}),
    });
  };

  const closeDrawer = () => {
    setTrail([]);
    setOpenRef(null);
    const context = params.ctx || encodeBrowseContext(type, filters, query);
    if (params.ref) go("state", {
      ...(type ? {type} : {}),
      ...(context ? {ctx: context} : {}),
    });
  };

  return (
    <>
      <PageHead
        kicker="Objects"
        title="对象实例"
        desc="查询已投影实例或外部只读对象。外部查询只展示授权范围内的结果，不写入运行时。"
        meta={<>
          <span>对象类型 <b>{objectTypes.length}</b></span>
          {!external && query && <span>当前 <b>{query.type}</b></span>}
          {!external && query && <span>结果 <b>{results.loading ? "…" : results.data?.length ?? 0}</b></span>}
        </>}
        actions={<>
          {!external && type && <TaskEntry choices={["query_objects","analyze_anomaly","create_rule"]} type={type}/>}
          {!!plans.length && <Btn variant="tint" onClick={() => setExternal(!external)}>
            {external ? "返回投影实例" : "查询外部对象"}
          </Btn>}
          <Btn variant="subtle" busy={external ? catalog.loading : results.loading}
               onClick={() => { if (external) catalog.reload(); else if (query) setQuery({ ...query }); else results.reload(); }}>
            <ArrowClockwise size={14} /> 刷新
          </Btn>
          <Btn variant="subtle" onClick={() => go("data",type?{type}:{})}>接入数据</Btn>
        </>}
      />

      {catalog.error && <ErrorNote text={catalog.error} onRetry={catalog.reload}/>}
      {external && wid ? (!catalog.loading && !catalog.error && (plans.length ?
        <ExternalPanel wid={wid} plans={plans}/> : <Empty title="没有可用的外部绑定"/>)) :
      <div className="layout main-stage">
        <div>
          <Card title="查询对象" sub="选类型、加条件，结果直接来自运行时。">
            {!objectTypes.length ? (
              <Empty title="运行时还没有对象类型" hint="先发布本体，再把数据同步进来。"
                     action={<Btn size="sm" onClick={() => go("ontology")}>去发布本体</Btn>} />
            ) : (
              <form className="searchbar" onSubmit={e => { e.preventDefault(); setQuery({ type, filters: buildFilters(filters,catalog.data?.objects[type]?.properties) }); }}>
                <Field label="对象类型">
                  <Select value={type} onChange={e => {setType(e.target.value);setFilters([]);setQuery({type:e.target.value,filters:{}});}}>
                    {objectTypes.map(t => <option key={t} value={t}>{t}</option>)}
                  </Select>
                </Field>
                <div className="searchbar-filters">
                  <Field label="过滤条件" hint="可以不加：属性 + 比较方式 + 值。">
                    <FilterRowEditor properties={catalog.data?.objects[type]?.properties} rows={filters.length ? filters : [{ prop: "", op: "", value: "" }]} onChange={setFilters} />
                  </Field>
                </div>
                <div className="searchbar-go">
                  <Btn type="submit" data-capability="objects_query"><MagnifyingGlass size={14} /> 查询</Btn>
                  <Btn type="button" variant="subtle" onClick={() => { setFilters([]); setQuery({ type, filters: {} }); }}>看全部</Btn>
                </div>
              </form>
            )}

            {wid && type && catalog.data && !catalog.loading && !catalog.error &&
              <ObjectSets wid={wid} key={type} type={type} plans={plans} filters={query?.filters ?? {}}
                ready={query?.type===type && !query.saved && !results.loading && !results.error}
                onOpen={(app,alias)=>{
                  setFilters([]);
                  setQuery({type,filters:{},saved:{app,alias}});
                }}/>}
            {query?.saved && <p>当前结果来自已保存集合。重新查询将使用上方筛选条件。</p>}
            {results.loading && <Loading />}
            {!results.loading && !query && objectTypes.length > 0 && (
              <Empty title="选一个对象类型开始查" hint="或先去「数据」页把数据同步进来。" />
            )}
            {!results.loading && !results.error && query && !results.data?.length && (
              <Empty title="这个条件下没有对象" hint="换一组条件，或先同步数据。" />
            )}
            {!results.loading && !results.error && query && !!results.data?.length && (
              <ObjectTable objects={results.data} onOpen={openObject} />
            )}
            {results.error && <ErrorNote text={results.error} onRetry={results.reload} />}
          </Card>

          <ChangesPanel onOpenObject={openObject} />
        </div>

        <div>
          <Card title="浏览提示" sub="运行时是唯一事实来源。">
            <ul className="doc-list">
              <li>点对象 id 打开详情：属性、关系、变更记录、历史回读。</li>
              <li>历史回读按变更序号或时间点，回放窗口内的运行时状态。</li>
              <li>关系导航会随本体里的关系定义变化，新增关系后重新发布生效。</li>
            </ul>
            <div className="btn-row">
              {objectTypes[0] && (
                <Btn size="sm" variant="subtle" onClick={() => go("state", { type: objectTypes[0] })}>
                  重新查询 {objectTypes[0]} <ArrowRight size={12} />
                </Btn>
              )}
            </div>
          </Card>
          <Card title="结果为空时" sub="按顺序排查，通常三步内能定位。">
            <ol className="doc-list">
              <li>确认本体已发布，且类型名一致。</li>
              <li>确认同步跑过，数据源映射没有过滤掉全部行。</li>
              <li>在「运行 · 校验与纠偏」里跑一次对账，看运行时是否缺实例。</li>
            </ol>
          </Card>
        </div>
      </div>}
      {openRef && (
        <ObjectDrawer
          key={openRef} ref_={openRef} schema={catalog.data?.objects[openRef.split("/")[0]]}
          onClose={closeDrawer} trail={trail}
          onFollow={next => {
            const path = [...trail,openRef];
            const previous = path.indexOf(next);
            const nextTrail = previous < 0 ? path : path.slice(0,previous);
            const context = params.ctx || encodeBrowseContext(type, filters, query);
            setTrail(nextTrail);
            setOpenRef(next);
            go("state", {
              type: next.split("/")[0], ref: next,
              ...(nextTrail.length ? {trail: JSON.stringify(nextTrail)} : {}),
              ...(context ? {ctx: context} : {}),
            });
          }}
          onMutated={() => results.reload()}
          onDeleted={() => { closeDrawer(); results.reload(); }}
        />
      )}
    </>
  );
}

const stringify = (f: Record<string, unknown>) =>
  Object.fromEntries(Object.entries(f).map(([k, v]) => [k, String(v)]));

function ObjectDrawer({ ref_, onClose, onMutated, onDeleted,schema,trail,onFollow }: {
  trail: string[]; onFollow: (ref:string)=>void;
  schema?:ObjectTypeSpec;
  ref_: string; onClose: () => void; onMutated: () => void; onDeleted: () => void;
}) {
  const { wid, go, toast, confirm } = usePlatform();
  const [tab, setTab] = useState<"overview" | "rules" | "props" | "related" | "changes" | "asof">("props");
  const [editing, setEditing] = useState(false);
  const [lineageProperty, setLineageProperty] = useState<string | null>(null);
  const [draft, setDraft] = useState<Record<string,string>>({});
  const detail = useLoad(async () => {
    if (!wid) return null;
    const [snapshot, rt] = await Promise.all([api.objectEvidence(wid, ref_), api.runtime(wid)]);
    const obj = snapshot?.object;
    if (!obj) return { obj: null as Obj | null, related: [] as { relation: string; direction: string; items: string[] }[], changes: [] as ChangeEvent[], evaluations: undefined, recommendations: undefined, conflicts: undefined, ruleOrder: undefined };
    const rels = (rt?.relations || []).flatMap(r => [
      ...(r.source === obj.type ? [{...r,direction:"out"}] : []),
      ...(r.target === obj.type ? [{...r,direction:"in"}] : []),
    ]);
    const related = await Promise.all(rels.map(async r => {
      const direction = r.direction;
      const items = await api.related(wid, ref_, r.name, direction);
      return { relation: r.name, direction, items };
    }));
    const history = await api.history(wid, ref_, 12).catch(() => null);
    const changes = (history?.changes || []).slice(-12);
    return { obj, related, changes, evaluations:snapshot?.evaluations,
      recommendations: snapshot?.recommendations, conflicts: snapshot?.conflicts,
      ruleOrder: snapshot?.rule_order };
  }, [wid, ref_]);

  const d = detail.data;
  const obj = d?.obj ?? null;
  const related = d?.related ?? [];
  const changes = d?.changes ?? [];
  const readOnly = obj?.read_only === true;

  const startEdit = () => {
    setTab("props");
    setDraft({});
    setEditing(true);
  };

  const save = useAction(async () => {
    if (!wid || !obj || !schema) return;
    const patch=propertyPatch(schema,obj.properties,draft);
    if(!Object.keys(patch).length) {toast("没有需要保存的变化","warn");return;}
    const res=await api.updateObject(wid,ref_,patch);
    toast(res.changed.length ? `已更正属性：${res.changed.join("、")}` : "提交完成，属性值没有变化", "ok");
    setEditing(false);
    detail.reload();
    onMutated();
  }, [wid, ref_, draft, obj,schema]);

  const askDelete = () => confirm({
    title: `删除对象 ${ref_}？`,
    body: (
      <>
        <p className="muted">对象本身会被删除，指向它的关系引用也会一并清掉，这一步不可撤销。</p>
        <p className="muted">要留证据的话，先在「相关记录」或「历史回读」里确认过变更再删。</p>
      </>
    ),
    confirmText: "永久删除",
    danger: true,
    run: async () => {
      if (!wid) return;
      const res = await api.deleteObject(wid, ref_);
      toast(res.deleted.length ? `已删除 ${ref_}` : `对象已不存在（${res.missing.length} 个引用没命中），列表已刷新`,
        res.deleted.length ? "ok" : "warn");
      onDeleted();
    },
  });

  return (
    <>
    <Drawer title={ref_} sub={obj ? `${obj.type} · 对象详情` : ""} onClose={onClose} wide
            footer={obj ? (
              <>
                {!editing && <Btn size="sm" disabled={readOnly}
                  title={readOnly ? "外部只读对象没有合法写入能力" : undefined}
                  onClick={()=>go("capability",{type:obj.type,ref:ref_})}>选择业务动作</Btn>}
                {!editing
                  ? <Btn size="sm" variant="subtle" disabled={!schema || readOnly}
                      title={readOnly ? "外部只读对象不可修改" : undefined}
                      onClick={startEdit}>编辑属性</Btn>
                  : <>
                      <Btn size="sm" variant="subtle" disabled={save.running} onClick={() => setEditing(false)}>取消编辑</Btn>
                      <Btn size="sm" busy={save.running} onClick={() => void save.run()}>保存更正</Btn>
                    </>}
                <Btn size="sm" variant="subtle"
                     onClick={() => go("assistant", {ref: ref_})}>问 AI 关于此对象</Btn>
                <Btn size="sm" variant="danger" disabled={readOnly}
                     title={readOnly ? "外部只读对象不可删除" : undefined}
                     onClick={askDelete}>删除对象</Btn>
              </>
            ) : undefined}>
      {trail.length > 0 && <div className="btn-row">
        {trail.map(item => <Btn key={item} size="sm" variant="link" disabled={editing}
          onClick={() => onFollow(item)}>{item} →</Btn>)}<b>{ref_}</b>
      </div>}
      {detail.error && <ErrorNote text={detail.error} onRetry={detail.reload}/>}
      {detail.loading && <Loading />}
      {!detail.loading && !detail.error && !obj && <Empty title="没找到这个对象" hint={`引用 ${ref_}`} />}
      {obj && (
        <>
          {readOnly && <div className="banner info" data-readonly-action="disabled">
            <b>外部只读对象，不能执行写操作</b>
            <div>该对象缺少合法写入能力：业务动作、编辑和删除已禁用。需要写回时，请先配置经过授权的投影或写入能力。</div>
          </div>}
          <div className="subtabs" role="tablist" tabIndex={0} aria-label="对象详情分区">
            {([["overview", "总览"], ["props", "属性"], ["rules", "业务规则"], ["related", `关系 ${related.length}`], ["changes", `相关记录 ${changes.length}`], ["asof", "历史回读"]] as const)
              .map(([k, l]) => (
                <button key={k} type="button" role="tab" disabled={editing} aria-selected={tab === k} onClick={() => setTab(k)}>{l}</button>
              ))}
          </div>

          {tab === "overview" && (
            <ObjectOverview
              wid={wid} obj={obj} ref_={ref_} schema={schema}
              related={related} changes={changes} evaluations={d?.evaluations ?? []}
            />
          )}

          {tab === "props" && !editing && (
            <dl className="kv">
              <div className="kv-pair"><dt>类型</dt><dd className="mono">{obj.type}</dd></div>
              {Object.entries(obj.properties || {}).map(([k, v]) => (
                <div key={k} className="kv-pair"><dt>{k}</dt><dd>
                  <ValueView value={v} field={k}/>{" "}
                  <Btn size="sm" variant="link" aria-label={`查看 ${k} 血缘`}
                       onClick={() => setLineageProperty(k)}>血缘</Btn>
                </dd></div>
              ))}
            </dl>
          )}

          {tab === "rules" && <>
            {!!d?.ruleOrder?.length && <p className="muted small" data-rule-order>
              推导顺序：{d.ruleOrder.map(id =>
                d.evaluations?.find(item => item.ruleId === id)?.condition || id).join(" → ")}
            </p>}
            {!!d?.conflicts?.length && <div className="banner warn" data-rule-conflicts>
              <b>规则冲突</b>
              {d.conflicts.map(pair => <div key={pair.rule_ids.join(":")}>
                {pair.names.join(" 与 ")} 同时命中，请人工裁定后再动作（{pair.rule_ids.join(" / ")}）。
              </div>)}
            </div>}
            {!d?.evaluations?.length && <Empty title="没有启用的已发布规则"/>}
            {d?.evaluations?.map(item => <section key={item.ruleId} className="flow-section">
              <div className="flow-heading"><b>{item.condition}</b>
                <Tag kind={item.hit ? "warn" : "plain"}>{item.status}</Tag></div>
              <small>{item.evaluatedAt}</small>
              <b>判定条件</b><ValueView value={item.predicate}/>
              <b>实际输入</b><ValueView value={item.inputs}/>
            </section>)}
            {d?.recommendations && d.recommendations.triggered_by.length > 0 && (
              <section className="flow-section" data-rule-recommendations>
                <h3 className="h4">推荐动作</h3>
                <p className="muted small">命中规则 {d.recommendations.triggered_by.length} 条；
                  仅展示对象类型相符、执行前提满足且当前身份可调用的已发布能力。</p>
                {!d.recommendations.permission.can_invoke &&
                  <div className="banner warn">当前身份没有执行权限（需要 editor）；以下动作不可执行。</div>}
                {d.recommendations.recommended_actions.map(action =>
                  <div key={action.capability_id} data-rule-recommendation={action.function}>
                    <b>{action.name}</b> <code>{action.function}</code>{" "}
                    <Tag kind={action.risk === "high" ? "warn" : "plain"}>{action.risk}</Tag>
                    <span className="muted small"> · 前提已满足</span>
                  </div>)}
                {d.recommendations.blocked_actions.map(action =>
                  <div key={action.capability_id} data-rule-blocked={action.function}
                       className="muted small">
                    <b>{action.name}</b> <code>{action.function}</code> ·
                    {action.reason === "permission_required" ? " 当前身份无权执行" : " 执行前提不满足"}
                  </div>)}
                {!d.recommendations.recommended_actions.length &&
                  !d.recommendations.blocked_actions.length &&
                  <p className="muted">没有可用于该对象类型的已发布能力。</p>}
              </section>
            )}
          </>}

          {tab === "related" && (
            <>
              {!related.length && <Empty title="这个对象类型没有定义关系" hint="到「本体」页补充关系。" />}
              {related.map(r => (
                <div key={r.relation+r.direction}>
                  <h3 className="h4">{r.relation} {r.direction === "out" ? "→" : "←"} · {r.items.length}</h3>
                  {r.items.length ? (
                    <div className="chips">
                      {r.items.map(i => (
                        <button key={i} type="button" className="chip on" onClick={() => onFollow(i)}>
                          {i}
                        </button>
                      ))}
                    </div>
                  ) : <p className="muted">暂无关联对象</p>}
                </div>
              ))}
            </>
          )}

          {tab === "changes" && (
            <>
              {!changes.length && <Empty title="没有与它相关的变更记录" />}
              {!!changes.length && (
                <TableWrap auto>
                  <table>
                    <thead><tr><th>序号</th><th>来源</th><th className="wrap">改动</th></tr></thead>
                    <tbody>
                      {changes.slice().reverse().map(e => (
                        <tr key={e.seq}>
                          <td className="nowrap mono">{e.seq}</td>
                          <td className="nowrap"><Tag kind="plain">{e.source}</Tag></td>
                          <td className="wrap" title={JSON.stringify(e.changes)}>{summarize(e)}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </TableWrap>
              )}
            </>
          )}
          {tab === "asof" && wid && <AsOfPanel wid={wid} ref_={ref_} />}

          {editing && schema && (
            <div className="designer">
              <p className="muted small">仅提交发生改变的字段。身份键不可修改，后续同步可能覆盖人工更正。</p>
              {Object.entries(schema.properties).map(([key,p])=>{
                const raw=obj.properties[key];
                const value=draft[key]??(raw==null?"":typeof raw==="object"?JSON.stringify(raw):String(raw));
                const choices=p.enum?.length?p.enum:p.type==="boolean"?[true,false]:[];
                const change=(v:string)=>setDraft({...draft,[key]:v});
                return <Field key={key} label={key} hint={[p.description,p.type,p.unit,p.required&&"必填",schema.identity?.includes(key)&&"身份键"].filter(Boolean).join(" · ")}>
                  {schema.identity?.includes(key)?<TextInput value={value} disabled/>:
                    choices.length?<Select value={value} onChange={e=>change(e.target.value)}><option value="">请选择</option>
                      {choices.map(v=><option key={String(v)}>{String(v)}</option>)}</Select>:
                      <TextInput type={["integer","number"].includes(p.type)?"number":"text"} step={p.type==="integer"?1:"any"} min={p.minimum??undefined} max={p.maximum??undefined} value={value} onChange={e=>change(e.target.value)}/>}
                </Field>;
              })}
            </div>
          )}
        </>
      )}
    </Drawer>
    {lineageProperty && wid && obj && (
      <LineageDrawer wid={wid}
        target={{kind:"property", objectType: obj.type, property: lineageProperty}}
        onClose={() => setLineageProperty(null)}/>
    )}
    </>
  );
}

function AsOfPanel({ wid, ref_ }: { wid: string; ref_: string }) {
  const history = useLoad(
    () => api.history(wid, ref_, 1).catch(() => null),
    [wid, ref_],
  );
  const head = history.data?.head_seq ?? 0;
  const oldest = history.data?.oldest_seq ?? 0;
  const [seq, setSeq] = useState("");
  const [at, setAt] = useState("");
  const [snap, setSnap] = useState<StateSnapshot | null>(null);
  const [fetchedAt, setFetchedAt] = useState<string | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  useEffect(() => { setSnap(null); setFetchedAt(null); setError(""); setSeq(""); setAt(""); }, [wid, ref_]);

  const load = async (value: string) => {
    const parsed = Number(value);
    if (!Number.isInteger(parsed) || parsed <= 0) {
      setError("请输入一个正整数变更序号");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const next = await api.asOf(wid, ref_, parsed);
      setSnap(next);
      setFetchedAt(new Date().toISOString());
      if (next === null) setError("该对象不在当前账号的可见范围内，无法回读历史");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  const loadAt = async (value: string) => {
    if (!value) { setError("请选择一个时间点"); return; }
    let iso: string;
    try {
      iso = toUtcIso(value);
    } catch (e) {
      setError(e instanceof Error ? e.message : "时间格式无法识别，请重新选择");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const next = await api.asOfAt(wid, ref_, iso);
      setSnap(next);
      setFetchedAt(new Date().toISOString());
      if (next === null) setError("该对象不在当前账号的可见范围内，无法回读历史");
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div>
      <p className="muted">把运行时状态倒放到某个变更序号，或某个时间点之前的样子；只保留窗口内的历史。查询的是该时刻的快照，不是实时值；下面显示读取瞬间的时间。</p>
      <form className="searchbar" onSubmit={e => { e.preventDefault(); void load(seq || String(head)); }}>
        <Field label="变更序号" hint={head ? `可回读范围 ${oldest} – ${head}（当前）` : "暂无变更记录"}>
          <TextInput value={seq} onChange={e => setSeq(e.target.value)} placeholder={head ? String(head) : ""} inputMode="numeric" />
        </Field>
        <div className="searchbar-go">
          <Btn type="submit" busy={busy}>回读</Btn>
          <Btn type="button" variant="subtle" disabled={!head} onClick={() => { setSeq(String(head)); void load(String(head)); }}>回到最新</Btn>
        </div>
      </form>
      <form className="searchbar" onSubmit={e => { e.preventDefault(); void loadAt(at); }}>
        <Field label="按时间回读" hint="输入的是浏览器本地时间；提交前会转成 UTC，只查窗口内历史。">
          <TextInput type="datetime-local" value={at} onChange={e => setAt(e.target.value)} />
        </Field>
        <div className="searchbar-go">
          <Btn type="submit" variant="tint" busy={busy}>按时间回读</Btn>
        </div>
      </form>
      {error && <p className="error">{error}</p>}
      {snap && !snap.exists && <Empty title={`seq ${snap.as_of_seq} 时该对象还不存在`} hint={`当前 head 为 ${snap.head_seq}`} />}
      {snap && snap.exists && (
        <>
          <p className="muted">
            as-of seq {snap.as_of_seq} · 回放 {snap.changes_replayed} 条变更 · head {snap.head_seq}
            {fetchedAt && ` · 读取于 ${formatLocal(fetchedAt)}`}
          </p>
          <dl className="kv">
            {Object.entries(snap.properties || {}).map(([k, v]) => (
              <div key={k} className="kv-pair"><dt>{k}</dt><dd><ValueView value={v} field={k} /></dd></div>
            ))}
          </dl>
        </>
      )}
    </div>
  );
}

function summarize(e: ChangeEvent): string {
  return (e.changes || []).map(c => {
    if (c.kind === "set_property") return `${c.object}.${c.property}: ${valuePreview(c.old, 30)} → ${valuePreview(c.new, 30)}`;
    if (c.kind === "link") return `${c.source} –${c.relation}→ ${c.target}`;
    if (c.kind === "create_object") return `新增 ${c.object}`;
    return valuePreview(c, 60);
  }).join("；");
}

function ChangeItems({ changes, onOpenObject }: {
  changes: ChangeEvent["changes"];
  onOpenObject: (ref: string) => void;
}) {
  const [expanded, setExpanded] = useState(false);
  const limit = 12;
  const shown = expanded ? changes : changes.slice(0, limit);
  const hidden = changes.length - limit;
  return <>
    {shown.map((c, i) => {
      const obj = String(c.object || "");
      let item;
      if (c.kind === "set_property") {
        item = <>{obj}.{String(c.property)}: <ValueView value={c.old} compact /> → <b><ValueView value={c.new} compact /></b></>;
      } else if (c.kind === "link") {
        item = <>{String(c.source)} –{String(c.relation)}→ {String(c.target)}</>;
      } else if (c.kind === "create_object") {
        item = <button type="button" className="link" onClick={() => onOpenObject(obj)}>新增 {obj}</button>;
      } else {
        item = <ValueView value={c} compact />;
      }
      return <span key={i}>{item}{"　"}</span>;
    })}
    {hidden > 0 && <button type="button" className="link" aria-expanded={expanded}
      onClick={() => setExpanded(value => !value)}>
      {expanded ? "收起变更" : `展开其余 ${hidden} 项变更`}
    </button>}
  </>;
}

function ChangesPanel({ onOpenObject }: { onOpenObject: (ref: string) => void }) {
  const { wid } = usePlatform();
  const [live, setLive] = useState(false);
  const [events, setEvents] = useState<ChangeEvent[]>([]);
  const seq = useRef(0);
  const pending = useRef(false);

  const { run: pull, running: pulling } = useAction(async () => {
    if (!wid) return;
    if (pending.current) return;
    pending.current = true;
    try {
      const batch = await api.changes(wid, seq.current, 200);
      if (batch.length) {
        seq.current = batch[batch.length - 1].seq;
        setEvents(prev => [...prev, ...batch].slice(-200));
      }
    } finally { pending.current = false; }
  }, [wid]);

  useEffect(() => { seq.current = 0; setEvents([]); void pull(); }, [wid]);   // eslint-disable-line react-hooks/exhaustive-deps
  useEffect(() => {
    if (!live) return;
    const t = setInterval(() => void pull(), 5000);
    return () => clearInterval(t);
  }, [live, pull]);

  const objects = useMemo(() => new Set(events.flatMap(e => (e.changes || []).map(c => String(c.object || "")))), [events]);

  return (
    <Card title="变更流水" sub="变更记录按序号追加；界面只做轮询，不是实时推送。"
          aside={<>
            <label className="check-line">
              <input type="checkbox" checked={live} onChange={e => setLive(e.target.checked)} />
              自动刷新（5 秒）
            </label>
            <Btn size="sm" variant="subtle" busy={pulling} onClick={() => void pull()}>刷新</Btn>
          </>}>
      {!events.length && <Empty title="暂无变更" hint="同步数据或执行能力后，这里会出现记录。" />}
      {!!events.length && (
        <Collapsible label={`共 ${events.length} 条记录 · 涉及 ${objects.size} 个对象`} defaultOpen>
          <TableWrap>
            <table>
              <thead><tr><th>序号</th><th>来源</th><th className="wrap">改动</th></tr></thead>
              <tbody>
                {events.slice().reverse().map(e => (
                  <tr key={e.seq}>
                    <td className="nowrap mono">{e.seq}</td>
                    <td className="nowrap"><Tag kind={e.source === "invoke" ? "ok" : "plain"}>{e.source}{e.function ? ` · ${e.function}` : ""}</Tag></td>
                    <td className="wrap" title={summarize(e)}>
                      <ChangeItems changes={e.changes || []} onOpenObject={onOpenObject}/>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
        </Collapsible>
      )}
    </Card>
  );
}

function ObjectOverview({ wid, obj, ref_, schema, related, changes, evaluations }: {
  wid: string | null; obj: Obj; ref_: string; schema?: ObjectTypeSpec;
  related: { relation: string; direction: string; items: string[] }[];
  changes: ChangeEvent[];
  evaluations: { hit?: boolean; status?: string }[];
}) {
  const { go } = usePlatform();
  const extra = useLoad(async () => {
    if (!wid) return null;
    const errors: string[] = [];
    const safe = async <T,>(label: string, task: Promise<T>, fallback: T): Promise<T> => {
      try { return await task; }
      catch (error) { errors.push(`${label}：${(error as Error).message || String(error)}`); return fallback; }
    };
    const [metrics, caps, projections, sources, audit] = await Promise.all([
      safe("业务指标", api.businessMetrics(wid), [] as BusinessMetricDefinition[]),
      safe("业务动作", api.capabilities(wid), [] as Capability[]),
      safe("映射", api.projections(wid), [] as Projection[]),
      safe("数据源", api.datasources(wid), [] as DataSource[]),
      safe("审计", api.audit(wid, 100), [] as AuditEvent[]),
    ]);
    return { metrics, caps, projections, sources, audit, errors };
  }, [wid, obj.type, obj.id]);
  if (extra.loading && !extra.data) return <Loading/>;
  if (extra.error && !extra.data) return <ErrorNote text={`对象总览加载失败：${extra.error}`} onRetry={extra.reload}/>;
  const data = extra.data;
  const metrics = (data?.metrics || []).filter(item => item.object_type === obj.type);
  const caps = (data?.caps || []).filter(item => item.target_type === obj.type);
  const sources = data?.sources || [];
  const sourceLinks = (data?.projections || []).flatMap(projection => (
    (projection.object_mappings || [])
      .filter(mapping => mapping.object_type === obj.type)
      .map(mapping => ({
        projection, mapping,
        source: sources.find(source => source.id === projection.datasource_id),
      }))
  ));
  const auditRows = (data?.audit || []).filter(event => (
    event.target === ref_ || JSON.stringify(event.detail || {}).includes(ref_)
  )).slice(0, 5);
  const hitCount = evaluations.filter(item => item.hit).length;
  const relationItems = related.reduce((total, group) => total + group.items.length, 0);
  return (
    <>
      {!!data?.errors.length && (
        <div className="banner warn">
          部分总览数据读取失败：{data.errors.join("；")}
        </div>
      )}
      <section className="flow-section">
        <h3 className="h4">基本信息与实时状态</h3>
        <dl className="kv">
          <div className="kv-pair"><dt>对象引用</dt><dd className="mono">{ref_}</dd></div>
          <div className="kv-pair"><dt>对象类型</dt><dd>{schema?.description || obj.type} <span className="mono muted">({obj.type})</span></dd></div>
          <div className="kv-pair"><dt>实时属性</dt><dd>{Object.keys(obj.properties || {}).length} 个，详见「属性」页签</dd></div>
          <div className="kv-pair"><dt>关联对象</dt><dd>{related.length} 组关系 · {relationItems} 个引用，详见「关系」页签</dd></div>
          <div className="kv-pair"><dt>规则</dt><dd>{evaluations.length ? `${hitCount} / ${evaluations.length} 条命中` : "没有启用的已发布规则"}</dd></div>
          <div className="kv-pair"><dt>变更事件</dt><dd>{changes.length} 条，详见「相关记录」与「历史回读」</dd></div>
        </dl>
      </section>
      <section className="flow-section">
        <h3 className="h4">指标</h3>
        {!metrics.length ? (
          <p className="muted">这个对象类型还没有业务指标定义，无法显示指标值。
            <Btn size="sm" variant="link" onClick={() => go("metrics")}>去定义指标</Btn>
          </p>
        ) : metrics.map(metric => (
          <div key={metric.key} className="flow-section">
            <b>{metric.name}</b> <Tag kind="plain">v{metric.version}</Tag>{" "}
            <span className="mono small">{metric.aggregation}({metric.field || "全部对象"})</span>
            {metric.dimensions.length > 0 && <span className="muted small"> · 维度 {metric.dimensions.join("、")}</span>}
            {metric.unit && <span className="muted small"> · {metric.unit}</span>}
          </div>
        ))}
      </section>
      <section className="flow-section">
        <h3 className="h4">业务动作</h3>
        {obj.read_only && <p className="muted">外部只读对象不能执行业务动作。</p>}
        {!caps.length ? (
          <p className="muted">这个对象类型没有定义能力（动作），因此详情里没有可执行动作。</p>
        ) : caps.map(cap => (
          <div key={cap.id} className="flow-section">
            <b>{cap.name}</b> <Tag kind="plain">{cap.key}</Tag>{" "}
            <span className="muted small">{cap.description || "没有动作说明"}</span>
          </div>
        ))}
        {!obj.read_only && !!caps.length && (
          <Btn size="sm" variant="subtle" onClick={() => go("capability", {type: obj.type, ref: ref_})}>
            选择业务动作
          </Btn>
        )}
      </section>
      <section className="flow-section">
        <h3 className="h4">数据来源</h3>
        {!sourceLinks.length ? (
          <p className="muted">
            没有找到指向这个对象类型的投影映射。对象可能由手工写入、外部查询或业务动作产生；
            需要核对时去「数据」页检查数据源与映射。
          </p>
        ) : sourceLinks.map(item => (
          <div key={`${item.projection.id}:${item.mapping.asset}`}>
            <b>{item.projection.name}</b>{" "}
            <span className="muted">← {item.source?.name || item.projection.datasource_id}
              {item.source ? ` (${item.source.kind})` : "（数据源不可用）"}</span>
            <div className="mono small">
              表 {item.mapping.asset} · 主键字段 {item.mapping.id_field} · 属性{" "}
              {(item.mapping.fields || []).map(field => `${field.source_field}→${field.property}`).join("、") || "无"}
            </div>
          </div>
        ))}
      </section>
      <section className="flow-section">
        <h3 className="h4">最近变更时间线</h3>
        {!changes.length ? <p className="muted">没有与这个对象相关的已记录变更事件。</p> : (
          <ol className="doc-list">
            {changes.slice(-5).reverse().map(event => (
              <li key={event.seq}>
                <span className="mono small">#{event.seq} · {event.source}{event.function ? ` · ${event.function}` : ""}</span>{" "}
                {summarize(event)}
              </li>
            ))}
          </ol>
        )}
      </section>
      <section className="flow-section">
        <h3 className="h4">审计</h3>
        {!auditRows.length ? (
          <p className="muted">最近 100 条审计记录中，没有以该引用为 target 或包含该引用的记录。</p>
        ) : (
          <TableWrap auto>
            <table>
              <thead><tr><th>时间</th><th>操作者</th><th>动作</th><th>详情</th></tr></thead>
              <tbody>
                {auditRows.map((event, index) => (
                  <tr key={`${event.ts}:${event.action}:${index}`}>
                    <td className="nowrap mono">{formatLocal(event.ts)}</td>
                    <td className="nowrap">{event.actor}</td>
                    <td className="nowrap">
                      <span title={event.action}>{auditActionLabel(event.action)}</span>
                    </td>
                    <td className="wrap">{JSON.stringify(event.detail || {}).slice(0, 180)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </TableWrap>
        )}
      </section>
    </>
  );
}
