import { useEffect, useRef, useState } from "react";
import { ArrowRight, Check, Lightbulb } from "@phosphor-icons/react";
import { Btn, ErrorNote, Field, Select, TextInput, useLoad } from "../ui";
import { usePlatform } from "../store";
import { taskApi, type Practice, type PracticeEvent } from "./api";
import { errorMessage } from "./logic";
import "./practice.css";

const isOpen = (s?:Practice | null) => s?.status === "choosing" || s?.status === "active";

function Timer({s}:{s:Practice}) {
  const [extra, setExtra] = useState(0);
  useEffect(() => {
    setExtra(0);
    if (!isOpen(s)) return;
    const start = performance.now();
    const id = window.setInterval(() => setExtra(performance.now()-start), 1000);
    return () => window.clearInterval(id);
  },[s]);
  const seconds = Math.floor((s.elapsed_ms + (isOpen(s) ? extra : 0)) / 1000);
  return <span className="practice-time" role="timer">{Math.floor(seconds/60)} 分 {seconds%60} 秒</span>;
}

function Score({s}:{s:Practice}) {
  return <div className="practice-score">
    <strong>{s.status === "completed" ? <><Check size={16}/> 已核对{ s.empty_result ? "空结果" : "查询结果" }</> :
      s.status === "stopped" ? "体验已结束，未核对" : s.attempt === 1 ? "第一次查询" : "查询练习 · 第 " + s.attempt + " 次"}</strong>
    <Timer s={s}/>
    <span>求助 {s.help_count} 次 · 核对未通过 {s.wrong_answers} 次</span>
    {s.within_15_minutes !== null && <span>{s.within_15_minutes ? "15 分钟内完成" : "超过 15 分钟"}</span>}
  </div>;
}

function usePracticeUpdate(refresh:()=>void) {
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const pending = useRef(false);
  const alive = useRef(true);
  useEffect(()=>{alive.current=true;return ()=>{alive.current=false;};},[]);
  async function update(send:()=>Promise<Practice>, done:(next:Practice)=>void) {
    if (pending.current || error) return;
    pending.current = true;
    setBusy(true);
    try {
      const next = await send();
      if (alive.current) done(next);
    } catch(e) {
      if (alive.current) setError(errorMessage(e));
    } finally { pending.current=false; if (alive.current) setBusy(false); }
  }
  return {busy:busy || !!error, update, notice:error && <ErrorNote text={error+" 请刷新体验记录后继续。"}
    onRetry={()=>{setError("");refresh();}}/>};
}

function Help({send,busy,assistant=false}:{send:(event:PracticeEvent)=>void;busy:boolean;assistant?:boolean}) {
  return <div className="btn-row">
    <Btn size="sm" variant="subtle" disabled={busy} onClick={()=>send("hint")}><Lightbulb size={15}/>查看提示</Btn>
    {assistant && <Btn variant="subtle" size="sm" disabled={busy} onClick={()=>send("assistant")}>交给助手</Btn>}
    <Btn size="sm" variant="link" disabled={busy} onClick={()=>send("human")}>记录一次人工帮助</Btn>
    <Btn size="sm" variant="link" disabled={busy} onClick={()=>send("stop")}>结束体验</Btn>
  </div>;
}

export function StartPractice({wid,types}:{wid:string; types:string[]}) {
  const {go} = usePlatform();
  const state = useLoad(()=>taskApi.practice(wid),[wid]);
  const [expanded,setExpanded] = useState(false);
  const [local,setLocal] = useState<Practice>();
  const [type,setType] = useState("");
  const [hint,setHint] = useState(false);
  const {busy,update,notice} = usePracticeUpdate(()=>{setLocal(undefined);state.reload();});
  if (state.error) return <ErrorNote text="暂时无法读取查询体验记录。" onRetry={state.reload}/>;
  if (!state.data?.enabled || state.loading) return null;
  const s = local ?? state.data.latest;
  const active = s && isOpen(s);
  if (!types.length && !s) return null;
  const open = (task:string) => go("tasks",{task});
  const send = (event:PracticeEvent) => {
    if (!s) return;
    void update(()=>taskApi.recordPractice(wid,s,event,event==="select" ? type : undefined), next=>{
      setLocal(next);
      if (next.task_id && event === "select") open(next.task_id);
      if (event === "hint") setHint(true);
      if (event === "stop") { setType(""); setHint(false); }
    });
  };
  if (!expanded && !active) return <Btn size="sm" variant="link" onClick={()=>setExpanded(true)}>
    {s ? "查看查询练习" : "第一次查询 · 跟着做"}<ArrowRight size={14}/></Btn>;
  return <section className="practice" aria-label="查询体验">
    {s && <Score s={s}/>}
    {!active ? <>
      <p>选择对象、运行检查，再核对一条结果。只读当前可见的前 5 条对象，不改业务数据。</p>
      <p className="small muted">自愿参加。开始后计时，离开页面不暂停。记录提示、助手入口、手动登记的求助和核对次数，体验记录不保存答案。</p>
      <div className="btn-row">
        {types.length > 0 && <Btn disabled={busy} onClick={()=>void update(
          ()=>taskApi.startPractice(wid,s?.attempt ?? 0),setLocal)}>{s ? "再次体验" : "开始体验"}</Btn>}
        <Btn variant="link" disabled={busy} onClick={()=>setExpanded(false)}>收起</Btn>
      </div>
    </> : s.task_id ? <div className="btn-row">
      <Btn variant="subtle" onClick={()=>open(s.task_id!)}>继续核对 {s.object_type}<ArrowRight size={14}/></Btn>
      <Btn size="sm" variant="link" disabled={busy} onClick={()=>send("stop")}>结束体验</Btn>
    </div> : <>
      <Field label="选择要查询的对象" hint="保存查询任务后，在任务页点击「连续完成检查」。">
        <Select value={type} disabled={busy} onChange={e=>setType(e.target.value)}>
          <option value="">请选择对象类型</option>{types.map(t=><option key={t} value={t}>{t}</option>)}
        </Select>
      </Field>
      <div className="btn-row"><Btn disabled={busy || !types.includes(type)} onClick={()=>send("select")}>
        保存查询任务<ArrowRight size={14}/></Btn></div>
      {hint && <p role="status">对象类型是一组同类事物，例如车辆。选择熟悉的一类即可，不需要输入查询语句。</p>}
      <Help send={send} busy={busy}/>
    </>}
    {notice}
  </section>;
}

export function PracticeCheck({wid,initial,finished,refresh,locked,assistant}:{
  wid:string;initial:Practice;finished:boolean;refresh:()=>void;locked:boolean;assistant:boolean;
}) {
  const {setAiOpen} = usePlatform();
  const [s,setSession] = useState(initial);
  const [answer,setAnswer] = useState("");
  const [hint,setHint] = useState(false);
  const [wrong,setWrong] = useState(false);
  const {busy,update,notice} = usePracticeUpdate(refresh);
  function send(event:PracticeEvent) {
    void update(()=>taskApi.recordPractice(wid,s,event,event==="answer" ? answer.trim() : undefined), next=>{
      setSession(next);
      if (event === "hint") setHint(true);
      if (event === "assistant") setAiOpen(true);
      if (event === "answer") { setWrong(next.status !== "completed"); setAnswer(""); }
      if (!isOpen(next)) refresh();
    });
  }
  return <section className="practice" aria-label="查询体验">
    <Score s={s}/>
    {isOpen(s) && <>
      {finished ? <form onSubmit={e=>{e.preventDefault();if (answer.trim() && !locked) send("answer");}}>
        <Field label="核对一条结果" hint="在下方结果表找到任意一条对象标识。没有结果时填 0。"
          error={wrong ? "与本页结果不一致，请核对对象标识，注意大小写。" : undefined}>
          <TextInput value={answer} autoComplete="off" disabled={busy || locked} maxLength={1024}
            onChange={e=>{setAnswer(e.target.value);setWrong(false);}}/>
        </Field>
        <Btn type="submit" disabled={busy || locked || !answer.trim()}>核对答案</Btn>
      </form> : <p>点击下方「连续完成检查」，等结果出现后，核对其中一条对象标识。</p>}
      {hint && <p role="status">{finished ? "找标题为「对象标识」的一列，只填单元格内容，无需输入类型和斜杠。" :
        "系统会按当前账号的权限读取和复查对象。也可以逐步运行，随时在右侧或下方查看记录。"}</p>}
      <Help send={send} busy={busy || locked} assistant={assistant}/>
      <p className="small muted">结束体验会停止计时，已保存的查询任务仍可继续。</p>
      {notice}
    </>}
  </section>;
}
