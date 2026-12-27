import { useState } from "react";
import { CaretDown, CaretUp } from "@phosphor-icons/react";
import { Btn, ErrorNote, TableWrap, Tag, TextInput, useLoad } from "../ui";
import { ValueView } from "../components/ValueView";
import { usePlatform } from "../store";
import { formatLocal } from "../lib/time";
import { taskApi, type Inputs, type Run, type TableData, type Template } from "./api";
import { asString, desc, displayObjectRows, own, isObject, labels, riskText, statusText } from "./logic";

const words: Record<string, string> = {
  ...labels, ...statusText, runtime: "当前运行时", virtual: "虚拟查询", source: "源端复核", snapshot: "样本快照", validated: "已校验",
  review_hits: "检查命中记录", monitor: "继续观察", metadata_and_masked_sample: "表结构与脱敏样本",
  metadata_only: "表结构", is_null: "为空", not_null: "非空",
};

export function Status({ value }: { value: string }) {
  const kind = ["succeeded", "approved"].includes(value) ? "ok" :
    ["failed","rejected","expired"].includes(value) ? "err" :
      ["waiting_approval","pending","manual_required","reconciliation_required"].includes(value) ? "warn" : "plain";
  return <Tag kind={kind}>{own(statusText,value) || value}</Tag>;
}

export function Risk({ template: t }: { template: Template }) {
  return <Tag kind={t.risk === "R4" ? "err" : t.risk === "R3" ? "warn" : "plain"}>
    {t.risk === "R2" && t.id === "connect_data" ? "保存快照" : riskText[t.risk]}
  </Tag>;
}

function renderValue(value: unknown, key: string, names: Record<string, string>) {
  if (Array.isArray(value)) {
    if (!value.length) return "无";
    if (value.some(isObject)) return <div className="tc-items">{value.map((v, index) =>
      <div key={index}>{isObject(v) ? <Facts data={v} names={names}/> : <ValueView value={v}/>}</div>)}</div>;
    return value.map(v => own(names,String(v)) ?? String(v)).join("、");
  }
  if (isObject(value)) return <Facts data={value} names={names}/>;
  if (value == null) return "无";
  if (typeof value === "boolean") return value ? "是" : "否";
  if (typeof value === "string") {
    if (key.endsWith("_at")) return formatLocal(value);
    if (["op","type","status","lifecycle","mode","transform","next","cardinality","severity","null_policy"].includes(key))
      return own(words,value) || value || "未指定";
    if (Object.hasOwnProperty.call(names, value)) return names[value];
  }
  return <ValueView value={value} field={key}/>;
}

export function Facts({ data, names = {}, fields = {} }: { data: Inputs; names?: Record<string, string>;
  fields?: Record<string, string> }) {
  const rows = Object.entries(data).filter(([k, v]) => v !== undefined && !k.endsWith("_digest") && k !== "fingerprint");
  return rows.length ? <dl className="tc-facts">{rows.map(([k,v]) => {
    const [field, op] = k.split("__");
    return <div key={k}><dt>{own(fields,k) || own(desc,k) || (field && op ? field + " " + (own(labels,op) || op) : k)}</dt>
      <dd>{renderValue(v,k,names)}</dd></div>;
  })}</dl> : <span className="muted">无</span>;
}

export function InputSummary({ template: t, inputs, names }: { template: Template; inputs: Inputs;
  names?: Record<string, string> }) {
  return <Facts data={inputs} fields={Object.fromEntries(t.fields.map(f => [f.key,f.label]))} names={names}/>;
}

export function DataTable({ table, type }: { table: TableData; type?: string }) {
  const { go } = usePlatform();
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState({ key:"", asc:true });
  const [offset, setOffset] = useState(0);
  const [pageSize] = useState(10);
  const columns = [...new Set(table.rows.flatMap(r => Object.keys(r)))];
  const filtered = table.rows.filter(r => !search || JSON.stringify(Object.values(r)).toLowerCase().includes(search.toLowerCase()));
  if (sort.key) filtered.sort((a,b) => {
    const left = own(a,sort.key), right = own(b,sort.key);
    const cmp = typeof left === "number" && typeof right === "number" ? left-right :
      String(left ?? "").localeCompare(String(right ?? ""), "zh-CN", {numeric:true});
    return sort.asc ? cmp : -cmp;
  });
  return <div className="tc-table">
    <div className="tc-section-title"><h3>{table.title || "查询结果"}{table.unit && " · " + table.unit}</h3>
      <span className="muted small">已读取 {table.rows.length} / {table.total} 条</span></div>
    {table.has_more && <p className="muted small">以下为本页数据。调整条件或返回上限可查看其他记录。</p>}
    {!!table.rows.length && <TextInput aria-label="在结果中搜索" type="search" value={search} placeholder="在本页结果中搜索"
      onChange={e => { setSearch(e.target.value); setOffset(0); }}/>}
    {!filtered.length ? <p className="tc-gap">{search ? "没有匹配的记录" : "本次查询没有命中记录"}</p> :
      <TableWrap><table><thead><tr>{columns.map(k => <th scope="col" key={k}
        aria-sort={sort.key === k ? sort.asc ? "ascending" : "descending" : "none"}>
        <button type="button" onClick={() => {setOffset(0); setSort({key:k,asc:sort.key !== k || !sort.asc});}}>
          {k}{sort.key === k && (sort.asc ? <CaretUp/> : <CaretDown/>)}</button></th>)}
        {type && <th scope="col">操作</th>}</tr></thead><tbody>
        {filtered.slice(offset,offset + pageSize).map((row,i) => <tr key={i}>{columns.map(k =>
          <td key={k} data-title={k}><ValueView value={own(row,k)} compact/></td>)}
          {type && <td data-title="操作"><Btn size="sm" variant="link" onClick={() => go("state", {ref:type + "/" + row["对象标识"]})}>打开对象</Btn></td>}
        </tr>)}</tbody></table></TableWrap>}
    {filtered.length > pageSize && <div className="btn-row">
      <Btn variant="subtle" size="sm" disabled={!offset} onClick={() => setOffset(offset-pageSize)}>上一页</Btn>
      <span>{offset+1} – {Math.min(offset+pageSize, filtered.length)} / {filtered.length}</span>
      <Btn variant="subtle" size="sm" disabled={offset+pageSize >= filtered.length} onClick={() => setOffset(offset+pageSize)}>下一页</Btn>
    </div>}
    {table.evidence_ref && <details><summary>查看证据编号</summary><code>{table.evidence_ref}</code></details>}
  </div>;
}

export function VerifiedResult({ wid, run, dashboard }: { wid: string; run: Run; dashboard:(q:string,name:string)=>void }) {
  const {confirm} = usePlatform();
  const result = useLoad(() => taskApi.result(wid,run.id),[wid,run.id,run.checkpoint_version]);
  const data = result.data;
  if (result.error) return <ErrorNote text={result.error} onRetry={result.reload}/>;
  if (!data || result.loading) return <p role="status">正在重新核对可见结果…</p>;
  if (data.kind === "objects") {
    const virtual = data.sources.some(s=>s.kind === "virtual");
    const name = asString(run.inputs.object_type);
    return <div className="tc-fields">
      {virtual && <div className="tc-readpath">
        <strong>来源与合并</strong>
        {data.sources.map((s,i)=><div key={i}>{i+1} · {s.alias || "当前运行时"} · {s.returned} 条
          {s.pages ? " · " + s.pages + " 页" : ""}{s.revision ? " · 版本 " + s.revision : ""}
          {s.read_at && <small>读取时间 {formatLocal(s.read_at)}</small>}</div>)}
        <p>合并 {data.merged_duplicates} 条重复记录 · {data.conflict_count} 个对象有冲突</p>
        {!!data.conflict_count && <p className="tc-impact">遇到冲突时优先采用前面的读取路径。各来源独立读取，时间可能不同。</p>}
        {data.differences.length > 0 && <details className="tc-disclosure">
          <summary>核对本页的 {data.differences.length} 处差异</summary>
          <DataTable table={{ title:"冲突属性", total:data.differences.length, rows:data.differences.map(row =>
            Object.fromEntries(Object.entries(row).map(([k,v])=>[k,k.endsWith("来源") && typeof v === "string"
              ? v === "runtime" ? "当前运行时" : v.split("/").pop() : v]))) }}/>
        </details>}
        {data.identity_masked && <p>主键不可见，已改用对象标识匹配。</p>}
      </div>}
      <DataTable type={virtual ? undefined : name} table={{total:data.total,has_more:data.has_more,
        rows:displayObjectRows(data.rows,data.columns,virtual ? data.lineage : undefined)}}/>
      <div className="btn-row"><Btn variant="subtle" onClick={() => confirm({
        title:"保存查询并创建看板？",confirmText:"保存查询",
        body:<p>保存 {name} 的原始条件、读取顺序和返回上限。看板将重新读取当前账号可见的数据。表内搜索和排序仅影响本页。</p>,
        run:async () => {const saved = await taskApi.saveVerifiedQuery(wid,run); dashboard(saved.query_ref,saved.object_type);},
      })}>用这次查询创建看板</Btn></div>
    </div>;
  }
  if (data.kind === "receipt") return <DataTable table={{title:"对象变更",total:data.changes.length,
    rows:data.changes.map(r => ({ "属性":r.field, "变更前":r.before, "变更后":r.after }))}}/>;
  return <>
    {data.kind === "dashboard" && <p className="muted">驾驶舱草稿 · 按当前权限重查数据，可搜索和排序。尚未对外发布。</p>}
    {data.tables.map((table,i) => <DataTable table={table} key={table.query_ref || i}/>)}
  </>;
}

