import { ArrowUp, Plus, X } from "@phosphor-icons/react";
import { Btn, ErrorNote, Field, Select, TextInput } from "../ui";
import type { ReadPath } from "./api";
import { asList, asString, labels } from "./logic";
import { useChoices, ValueInput } from "./Controls";

const key = (path: ReadPath) => path.kind === "runtime" ? "runtime" : path.app_id + "/" + path.alias;

export function ReadPaths({wid,name,value,change,error}:{
  wid:string; name:string; value:unknown; change:(v:ReadPath[])=>void; error?:string;
}) {
  const choices = useChoices(wid,"paths",name);
  const selected: ReadPath[] = asList<ReadPath>(value).length ? asList<ReadPath>(value) : [{kind:"runtime"}];
  const keys = selected.map(key);
  function add(id:string) {
    if (keys.includes(id)) return;
    if (id === "runtime") { change([...selected,{kind:"runtime"}]); return; }
    const c = choices.items.find(r => r.id === id);
    if (c?.alias && c.app_id && c.revision)
      change([...selected,{kind:"virtual",app_id:c.app_id,alias:c.alias,revision:c.revision,params:{}}]);
  }
  if (!choices.error && !choices.busy && !choices.items.length && keys.join() === "runtime")
    return <p className="small muted">读取当前运行时。此对象暂无已授权给智能体的虚拟查询。</p>;
  return <div className="tc-fields">
    <div className="tc-section-title"><strong>读取路径</strong><span className="muted small">按顺序合并同一对象，优先采用排在前面的值</span></div>
    {choices.error && <ErrorNote text={choices.error} onRetry={choices.refresh}/>}
    {selected.map((path,i) => {
      const c = choices.items.find(r => r.id === key(path));
      return <div key={key(path)} className="tc-readpath">
        <div className="tc-section-title"><strong>{i+1} · {path.kind === "runtime" ? "当前运行时" : c?.label || path.alias}</strong>
          <div className="btn-row">
            {i>0 && <Btn variant="subtle" size="sm" onClick={() => {
              const next = [...selected]; next.splice(i,1);next.splice(i-1,0,path); change(next);
            }}><ArrowUp/>上移</Btn>}
            {selected.length > 1 && <Btn size="sm" variant="subtle" onClick={() => change(selected.filter((_,j) => j!==i))}><X/>移除</Btn>}
          </div>
        </div>
        {path.kind === "virtual" && <>
          <span className="muted small">Zero-ETL · 版本 {path.revision}
            {c?.window_days ? " · 最多 " + c.window_days + " 天，结束日不计入" : ""}</span>
          {c && c.revision !== path.revision && <p role="alert">读取计划已变，请重新添加此路径。</p>}
          {c?.inputs?.map(input => {
            const label = input.name + " · " + input.property + " " + (labels[input.op] || input.op);
            const update = (v:unknown) => change(selected.map((s,j) => j!==i ? s :
              {...path,params:{...path.params,[input.name]:v}}));
            return <Field key={input.name} label={label}>
              {input.type === "date" ? <TextInput type="date" value={asString(path.params[input.name])}
                onChange={e=>update(e.target.value)}/> : <ValueInput label={label} prop={{type:input.type}}
                value={path.params[input.name]} set={update}/>}
            </Field>;
          })}
        </>}
      </div>;
    })}
    {selected.length < 8 && <div className="btn-row">
      <Select aria-label="添加读取路径" value="" disabled={choices.busy} onChange={e => add(e.target.value)}>
        <option value="">{choices.busy ? "正在读取可用路径" : "添加运行时或虚拟查询"}</option>
        {!keys.includes("runtime") && <option value="runtime">当前运行时</option>}
        {choices.items.filter(c => !keys.includes(c.id)).map(c=><option key={c.id} value={c.id}>{c.label}</option>)}
      </Select>
      {choices.more && <Btn variant="link" onClick={choices.more}><Plus/>更多路径</Btn>}
    </div>}
    {error && <ErrorNote text={error}/>}
  </div>;
}
