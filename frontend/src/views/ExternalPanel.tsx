import { useState } from "react";
import { api, type ExternalView, type Obj, type PlanSummary, type QueryResult,
  type UnifiedObjectResult } from "../api";
import { parameterValues } from "../lib/objectFlow";
import { Btn, Card, Field, Select, TableWrap, Tag, TextInput } from "../ui";
import { usePlatform } from "../store";
import { ConsistencyNotice } from "../components/ConsistencyNotice";
import { QueryEmptyNote, QueryFailureNote } from "./QueryFeedback";
import "./objectFlow.css";

type Cursor = string | number | undefined;

export function ExternalPanel({ wid, plans, initial, onRefresh }: {
  wid: string; plans: PlanSummary[]; initial?: string; onRefresh?: () => void;
}) {
  const [revision, select] = useState(initial ?? plans.find(p => p.allowed)?.revision);
  const plan = plans.find(p => p.revision === revision) ?? plans[0];
  return <Card title="外部对象查询" sub="直接读取已授权的数据源，查询结果不写入投影。">
    <Field label="应用查询">
      <Select value={plan.revision} onChange={e => select(e.target.value)}>
        {plans.map(p => <option key={p.revision} value={p.revision}>
          {p.alias} · {p.app_id}{p.allowed ? "" : "（未授权）"}
        </option>)}
      </Select>
    </Field>
    {plan.allowed ? <QueryForm key={plan.revision} wid={wid} plan={plan} onRefresh={onRefresh}/> :
      <div className="banner warn" role="alert" data-query-error="access_denied">
        <b>当前账号无权读取这个查询</b>
        <div>你不在已发布绑定的读取名单中。管理员调整授权后，刷新查询目录即可按最新权限重试。</div>
        {onRefresh && <div className="btn-row"><Btn size="sm" variant="subtle" onClick={onRefresh}>刷新查询目录</Btn></div>}
      </div>}
  </Card>;
}

function QueryForm({ wid, plan, onRefresh }: { wid: string; plan: PlanSummary; onRefresh?: () => void }) {
  const { go } = usePlatform();
  const [values, setValues] = useState<Record<string, string>>({});
  const [data, setData] = useState<ExternalView>();
  const [pages, setPages] = useState<Cursor[]>([undefined]);
  const [failedHistory, setFailedHistory] = useState<Cursor[] | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<unknown>(null);
  const [unified, setUnified] = useState<UnifiedObjectResult>();
  const [unifiedBusy, setUnifiedBusy] = useState(false);
  const [unifiedError, setUnifiedError] = useState("");
  function change(key: string, value: string) {
    setValues({ ...values, [key]: value });
    setData(undefined);
    setUnified(undefined);
    setUnifiedError("");
    setError(null);
    setPages([undefined]);
    setFailedHistory(null);
  }
  async function load(history: Cursor[]) {
    setBusy(true);
    setError(null);
    setFailedHistory(null);
    setData(undefined);
    setUnified(undefined);
    setUnifiedError("");
    try {
      const result = await api.externalView(wid, plan, {
        params: parameterValues(plan, values), cursor: history[history.length - 1],
      });
      setData(result);
      setPages(history);
    } catch (e) {
      setError(e);
      setFailedHistory(history);
    } finally {
      setBusy(false);
    }
  }
  const meta = data?.query.meta;
  const aggregate = meta?.aggregate;
  const next = meta?.next_cursor;
  const unresolved = data?.query.expand.flatMap(edge => edge.unresolved || []) ?? [];
  async function mergeRuntime() {
    if (!plan.object_type) {
      setUnifiedError("该查询没有可识别的对象类型");
      return;
    }
    setUnifiedBusy(true);
    setUnifiedError("");
    try {
      setUnified(await api.unifiedObjects(wid, {
        object_type: plan.object_type,
        paths: [
          {kind: "runtime"},
          {kind: "virtual", app_id: plan.app_id, alias: plan.alias,
           params: parameterValues(plan, values)},
        ],
      }));
    } catch (e) {
      setUnifiedError(e instanceof Error ? e.message : String(e));
    } finally {
      setUnifiedBusy(false);
    }
  }
  return <>
    <div className="flow-grid">
      {plan.inputs.map(i => <Field key={i.name} label={i.name} hint={i.property + " · " + i.op}>
        {i.type === "boolean" ?
          <Select disabled={busy} value={values[i.name] ?? ""} onChange={e => change(i.name, e.target.value)}>
            <option value="">请选择</option><option value="true">是</option><option value="false">否</option>
          </Select> :
          <TextInput disabled={busy} value={values[i.name] ?? ""} onChange={e => change(i.name, e.target.value)}
            type={i.type === "date" ? "date" : ["number","integer"].includes(i.type) ? "number" : "text"}/>}
      </Field>)}
    </div>
    {plan.window_days && <p className="muted">日期区间最多 {plan.window_days} 天，不含结束当天。</p>}
    <div className="btn-row">
      <Btn busy={busy} onClick={() => void load(pages)}>{data ? "刷新当前页" : "查询并生成视图"}</Btn>
      {pages.length > 1 && <Btn disabled={busy} variant="subtle" onClick={() => void load(pages.slice(0,-1))}>上一页</Btn>}
      {next != null && <Btn variant="subtle" onClick={() => void load([...pages, next])}>下一页</Btn>}
    </div>
    {error !== null && <QueryFailureNote error={error}
      onRetry={() => void load(failedHistory ?? pages)}
      onRefresh={onRefresh}
      onEditBinding={() => go("application", { app: plan.app_id, tab: "queries", alias: plan.alias })}/>}
    {data && meta && <>
      {meta.consistency_detail && <ConsistencyNotice detail={meta.consistency_detail}
        digest={meta.result_digest}/>}
      <div className="flow-section">
        <div className="flow-heading">
          <b>第 {pages.length} 页 · {aggregate
            ? `${aggregate.rows.length} 个聚合分组`
            : `${data.query.objects.length} 条主记录`}</b>
          <Tag kind={meta.complete ? "ok" : "warn"}>{meta.complete ? "读取完整" : "结果已截断，统计仅限本页"}</Tag>
        </div>
        <details>
          <summary>读取来源与执行计划 · {meta.steps.length} 步</summary>
          {meta.plan && <p className="mono small" data-query-plan>计划 {meta.plan.mode}
            {meta.plan.expression ? ` · ${meta.plan.expression}` : ""}</p>}
          {meta.steps.map((s,i) => <div key={i}>
            <p>{s.kind} / {s.asset} → {s.object_type} · {s.operation} ·
              {s.path?.length ? s.path.join(" → ") + " · " : ""}
              {s.operators?.join(", ")} · 按 {s.order_by} {s.sort_direction === "desc" ? "降序" : "升序"} · 上限 {s.limit} · {s.truncated && "已截断 · "}
              {s.rows ?? 0} 行 · {s.elapsed_ms ?? 0} ms · {s.read_at ? (s.cache_hit ? "缓存 " : "源端 ") + s.read_at : "未扫描"}</p>
            {s.pushdown && <p className="muted small" data-query-pushdown>
              下推：{Object.entries(s.pushdown).map(([name, item]) =>
                `${name}=${item.location || "none"}${item.reason ? `(${item.reason})` : ""}`).join(" · ")}
            </p>}
          </div>)}
          <small>各源独立读取 · 版本 {meta.revision} · 追踪 {meta.trace_id}</small>
        </details>
        <div className="btn-row">
          <Btn size="sm" variant="subtle" busy={unifiedBusy}
               onClick={() => void mergeRuntime()}>按业务主键合并运行时</Btn>
        </div>
        {unifiedError && <div className="banner warn" data-unified-error>{unifiedError}</div>}
        {unified && <UnifiedResult result={unified}/>}
      </div>
      {!!unresolved.length && <div className="banner warn" data-unresolved-targets={unresolved.length}>
        <b>部分展开目标未找到</b>
        <div>{unresolved.length} 个来源对象没有匹配到下一跳目标，未纳入结果：
          {unresolved.slice(0, 6).join("、")}{unresolved.length > 6 ? " …" : ""}</div>
      </div>}
      {data.bundle && data.compiled ? <Result data={data}/> :
        aggregate && aggregate.rows.length > 0 ? <AggregateTable
          groupBy={aggregate.group_by} metrics={aggregate.metrics} rows={aggregate.rows}/> :
        (meta.outcome === "empty" || data.query.objects.length === 0) ?
        <QueryEmptyNote onClear={() => {
          setValues({});
          setData(undefined);
          setError(null);
          setPages([undefined]);
          setFailedHistory(null);
        }}/> : <p>查询没有生成可用视图，请刷新后重试。</p>}
    </>}
  </>;
}

function UnifiedResult({result}: {result: UnifiedObjectResult}) {
  const identity = result.identity.join(" + ");
  return <div className="flow-section" data-unified-result>
    <b>统一读取 · 原始 {result.raw_returned} → 去重 {result.total}</b>
    <p className="muted small">
      身份字段 {identity}（{result.identity_source}） · 重复组 {result.duplicate_groups} ·
      已合并 {result.merged_duplicates} · 冲突 {result.conflict_count}
      {result.identity_masked_fallback ? " · 身份被字段掩码，回退按对象 id" : ""}
    </p>
    <p className="muted small">
      读取路径：{result.read_paths.map(path =>
        `${path.kind === "runtime" ? "运行时" : path.label}（${path.returned}）`).join(" → ")}
      {" "}· 以调用方给出的路径顺序为准，首条路径胜出
    </p>
    <TableWrap auto>
      <table>
        <thead><tr><th>业务主键</th><th>对象</th><th>读取路径</th>
          <th>选择依据</th><th>冲突字段</th></tr></thead>
        <tbody>
          {result.records.map(record => <tr key={record.business_key}>
            <td className="mono">{record.business_key}</td>
            <td className="mono">{record.object.type}/{record.object.id}</td>
            <td>{record.paths.map(path => path.kind).join(" + ")}</td>
            <td className="mono small">{record.selection.reason}</td>
            <td>{record.conflicts.flatMap(item => item.fields).join("、") || "–"}</td>
          </tr>)}
        </tbody>
      </table>
    </TableWrap>
  </div>;
}

function AggregateTable({groupBy, metrics, rows}: {
  groupBy: string[]; metrics: { as: string; op: string }[];
  rows: Record<string, unknown>[];
}) {
  const columns = [...groupBy, ...metrics.map(metric => metric.as)];
  return <section className="flow-section" data-query-aggregate>
    <b>源端聚合结果 · {rows.length} 组</b>
    <TableWrap auto>
      <table>
        <thead><tr>{columns.map(column => <th key={column}>{column}</th>)}</tr></thead>
        <tbody>
          {rows.map((row, index) => <tr key={index}>
            {columns.map(column => {
              const value = row[column];
              return <td key={column}>{value == null ? "—"
                : typeof value === "object" ? JSON.stringify(value) : String(value)}</td>;
            })}
          </tr>)}
        </tbody>
      </table>
    </TableWrap>
  </section>;
}

function Result({data}: {data: ExternalView}) {
  const {identity, statistics, rule} = data.bundle!;
  const roots = data.query.objects;
  const [id, choose] = useState(identity.passId);
  const root = roots.find(o => o.id === id) ?? roots[0];
  return <>
    <section className="flow-section">
      <b>{identity.headline}</b>
      <div className="object-props">{statistics.metrics.map((m,i) =>
        <span key={i}>{m.label} <b>{m.value}{m.unit}</b></span>)}</div>
      <small>统计范围为本页焦点组 · {identity.passId} · 编译版本 {data.compiled!.programHash.slice(7,19)}</small>
      <div>{rule.summary}</div>
      {rule.evaluations.map(item => <details key={item.ruleId}>
        <summary>{item.condition} · {item.status}</summary>
        <p>执行时间 {item.evaluatedAt}</p>
        <p>条件 <code>{JSON.stringify(item.predicate)}</code></p>
        <p>输入 <code>{JSON.stringify(item.inputs)}</code></p>
      </details>)}
    </section>
    <section className="object-space">
      <aside><b>{identity.objectLabel} · {roots.length}</b>
        <div className="object-list">{roots.map(o =>
          <button key={o.id} aria-pressed={o.id === root.id} onClick={() => choose(o.id)}>
            <span>{o.id}<small>{o.type}</small></span>
          </button>)}</div>
      </aside>
      <article key={root.id}>
        <header><h2>{root.id}</h2><Tag>只读</Tag></header>
        <div className="banner info" data-readonly-action="disabled">
          <b>外部只读对象不能执行业务动作</b>
          <div>当前查询没有合法写入能力，不会把只读结果交给写动作。需要写回时，请先配置受控的投影或授权写入能力。</div>
          <div className="btn-row">
            <Btn size="sm" variant="subtle" disabled
                 title="来源标记为 read_only，没有合法写入通道">业务动作不可用</Btn>
          </div>
        </div>
        <Properties obj={root}/>
        <Relations obj={root} query={data.query} path={[]}/>
      </article>
    </section>
  </>;
}

function Properties({obj}: {obj: Obj}) {
  return <div className="object-props">{Object.entries(obj.properties).map(([k,v]) =>
    <span key={k}>{k} <b>{v == null ? "—" : typeof v === "object" ? JSON.stringify(v) : String(v)}</b></span>)}</div>;
}

function Relations({obj, query, path}: {obj:Obj; query:QueryResult; path:string[]}) {
  const edges = query.expand.flatMap(e => {
    const route = e.path ?? [e.relation];
    if (route.length !== path.length+1 || path.some((name,i)=>route[i] !== name)) return [];
    return e.objects.filter(l => l.from === obj.type + "/" + obj.id)
      .map(l => ({relation:e.relation, object:l.object, route}));
  });
  if (path.length && !edges.length) return null;
  return <>
    <b>关联对象 · {edges.length}</b>
    {edges.map(({relation,object,route}) => <details className="flow-section" key={relation+":"+object.id}>
      <summary>{relation} · {object.type} / {object.id}</summary>
      <Properties obj={object}/>
      <Relations obj={object} query={query} path={route}/>
    </details>)}
  </>;
}
