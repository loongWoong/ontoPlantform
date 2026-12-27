import { Btn, ErrorNote, Field, TextInput } from "../ui";
import { browserTimeZone, formatLocal, toUtcIso } from "../lib/time";
import { useChoices } from "./Controls";
import { asObject, asString, isObject } from "./logic";

function asLocal(value:unknown) {
  const d = new Date(asString(value));
  if (!Number.isFinite(d.getTime())) return "";
  return new Date(d.getTime() - d.getTimezoneOffset()*60000).toISOString().slice(0,19);
}

export function TimeComparison({wid,value,change,error}:{
  wid:string; value:unknown; change:(v?:{start:string;end:string})=>void; error?:string;
}) {
  const active = isObject(value);
  const history = useChoices(wid,"history","",active);
  const bounds = history.items[0];
  const period = {start:asString(asObject(value).start),end:asString(asObject(value).end)};
  return <div className="tc-readpath">
    <label className="tc-model"><input type="checkbox" checked={active}
      onChange={e=>change(e.target.checked ? {start:"",end:""} : undefined)}/>对比两个历史时点</label>
    {active && <>
      <p className="muted small">以选中的规则版本分别检查开始和结束时的对象。仅比较这两个时点。时区 {browserTimeZone()}。</p>
      {history.error && <ErrorNote text={history.error} onRetry={history.refresh}/>}
      {bounds?.start && bounds.end ? <div className="btn-row">
        <span className="muted small">最早可查 {formatLocal(bounds.start)}</span>
        <Btn size="sm" variant="link" onClick={()=>change({start:bounds.start!,end:bounds.end!})}>使用可用起止时间</Btn>
      </div> : !history.busy && !history.error && <p role="alert">当前没有可回读的对象变更历史。</p>}
      {(["start","end"] as const).map(k => <Field label={k==="start" ? "开始时间" : "结束时间"} key={k}>
        <TextInput type="datetime-local" required step="1" value={asLocal(period[k])} min={asLocal(bounds?.start)}
          onChange={e => change({...period,[k]:e.target.value ? toUtcIso(e.target.value) : ""})}/>
      </Field>)}
      {error && <ErrorNote text={error}/>}
    </>}
  </div>;
}
