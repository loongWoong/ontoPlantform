import { useState } from "react";
import { ArrowRight, ListChecks } from "@phosphor-icons/react";
import { usePlatform } from "../store";
import { Btn, ErrorNote, Loading, Select, useLoad } from "../ui";
import { formatLocalShort } from "../lib/time";
import { taskApi, type Progress } from "./api";
import { errorMessage, nextInstruction, statusText } from "./logic";

export function TaskCompanion({wid,taskId,compact=false}:{wid:string;taskId?:string;compact?:boolean}) {
  const { go, setAiOpen, refreshTask } = usePlatform();
  const [selected,setSelected] = useState(taskId ?? "");
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const list = useLoad(async () => taskId ? null : taskApi.tasks(wid,0,"open"),[wid,taskId]);
  const state = useLoad(async () => selected ? taskApi.progress(wid,selected) : null,[wid,selected]);
  const current = state.data;
  const open = (id?:string) => { setAiOpen(false); go("tasks",id ? {task:id} : {tab:"mine"}); };
  async function check(progress:Progress) {
    if (busy || !progress.can_run_checks || progress.task_id !== selected) return;
    setBusy(true); setError("");
    try {
      const result = await taskApi.checks(wid,selected,progress.checkpoint_version);
      if (result.error) setError(result.error);
    } catch(e) {
      setError(errorMessage(e) + " 已重新读取任务，请先核对进度。");
    } finally {
      state.reload(); refreshTask(); setBusy(false);
    }
  }
  if (list.error && !taskId) return <ErrorNote text={list.error} onRetry={list.reload}/>;
  if (!taskId && !list.data?.items.length) return null;
  return <section className={"task-companion" + (compact ? " compact" : "")} aria-label="助手接力">
    <div className="btn-row">
      <strong><ListChecks size={17}/>继续已有任务</strong>
      {!taskId && <Select aria-label="选择要继续的任务" value={selected} disabled={busy}
        onChange={e=>{setSelected(e.target.value);setError("");}}>
        <option value="">选择未完成的任务</option>
        {list.data?.items.map(t=><option key={t.id} value={t.id}>
          {t.title} · {t.subject || t.owner} · {current?.task_id === t.id ? current.steps_done : t.steps_done}/{t.steps_total} · {formatLocalShort(t.updated_at)}
        </option>)}
      </Select>}
      {!taskId && <Btn variant="link" size="sm" onClick={()=>open()}>全部任务<ArrowRight size={14}/></Btn>}
    </div>
    {selected && (state.error ? <ErrorNote text={state.error} onRetry={state.reload}/> :
      state.loading || !current || current.task_id !== selected ? <Loading/> : <>
        <p role="status"><b>{current.title}</b> · {current.steps_done} / {current.steps.length} 步已完成
          {current.step_title && " · " + current.step_title} · {statusText[current.status] || current.status}</p>
        <p className="muted small">{nextInstruction(current)}</p>
        <div className="btn-row">
          {current.can_run_checks && <Btn busy={busy} onClick={()=>void check(current)}>助手继续检查</Btn>}
          <Btn variant="subtle" disabled={busy} onClick={()=>open(selected)}>
            {current.status==="succeeded" ? "核对任务结果" : "查看任务详情"}</Btn>
          <Btn variant="link" disabled={busy} onClick={state.reload}>重新读取</Btn>
        </div>
      </>)}
    {error && <ErrorNote text={error}/>}
  </section>;
}
