import { useState } from "react";
import { ArrowClockwise, ArrowRight, ShareNetwork } from "@phosphor-icons/react";
import { Btn, Card, Empty, ErrorNote, Field, Loading, TextInput, useLoad } from "../ui";
import { usePlatform } from "../store";
import { formatLocal } from "../lib/time";
import { taskApi, type Catalog, type Grant, type Review, type Run, type Template } from "./api";
import { EnumSelect, Picker, useChoices } from "./Controls";
import { Facts, Status } from "./Evidence";
import { canReset, errorMessage, isFinal, toggle } from "./logic";
import { TaskForm } from "./TaskForm";

export function ReviewInfo({ review }: { review: Review }) {
  return <div className="tc-fields">
    <div className="tc-section-title"><h3>{review.action}</h3><Status value={review.status}/></div>
    <Facts data={{"申请人":review.requester,"目标对象":review.target,"影响字段":review.affected_fields,
      "执行前":review.before,"参数":review.params,"有效期至":formatLocal(review.expires_at),
      "审批人":review.approver,"意见":review.comment || undefined}}/>
    {(review.restricted || review.stale && review.status === "pending") && <p role="alert" className="tc-impact">
      {review.restricted ? "当前权限不足以检查全部影响字段。" : "对象已经变化，请重新预览。"}</p>}
  </div>;
}

export function ReviewPanel({ wid, id, done }: { wid:string; id:string; done:()=>void }) {
  const {confirm, toast} = usePlatform();
  const review = useLoad(() => taskApi.review(wid,id),[wid,id]);
  const [comment,setComment] = useState("");
  const data = review.data;
  function decide(approved: boolean) {
    if (!data) return;
    confirm({title:approved ? "批准这项变更？" : "拒绝这项变更？",
      body:<><ReviewInfo review={data}/><p className="muted">{approved ?
        "批准后发起人仍需确认执行。目标状态变化时需要重新预览。" : "发起人将看到你的意见。"}</p></>,
      confirmText:approved ? "确认批准" : "确认拒绝", danger:!approved,
      run:async () => {
        await taskApi.decide(wid,id,approved,comment.trim());
        toast(approved ? "已批准，等待发起人确认执行" : "已拒绝", "ok"); done();
      }});
  }
  return <Card title="独立审批">
    {review.error ? <ErrorNote text={review.error} onRetry={review.reload}/> : !data || review.loading ?
      <Loading/> : <div className="tc-fields">
        <ReviewInfo review={data}/>
        {data.can_review && <Field label="审批意见"><TextInput value={comment}
          placeholder="可填写依据或需要修改的地方" onChange={e => setComment(e.target.value)}/></Field>}
        <div className="btn-row"><Btn variant="subtle" onClick={done}>返回待审批</Btn>
          {data.can_review && <><Btn variant="subtle" onClick={() => decide(false)}>拒绝</Btn>
            <Btn onClick={() => decide(true)}>批准</Btn></>}
        </div>
      </div>}
  </Card>;
}

export function GrantPanel({ wid, run, template, changed }: {
  wid: string; run: Run; template: Template; changed: () => void;
}) {
  const { toast } = usePlatform();
  const [show,setShow] = useState(false);
  const [user,setUser] = useState("");
  const [minutes,setMinutes] = useState("60");
  const [propose,setPropose] = useState(false);
  const [steps,setSteps] = useState<string[]>([]);
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const list = useLoad(() => taskApi.grants(wid,run.id),[wid,run.id]);
  const members = useChoices(wid,"members","",show);
  const allowed = template.steps.filter(s => s.delegable && run.steps.some(step =>
    step.id === s.id && step.status !== "succeeded"));
  const canPropose = canReset(run, template);
  const selected = steps.filter(id => allowed.some(s => s.id === id));
  async function update(grant?: Grant) {
    setBusy(true); setError("");
    try {
      if (grant) await taskApi.revoke(wid,grant.grant_ref);
      else await taskApi.grant(wid,run.id,user,Number(minutes),selected,canPropose && propose);
      setUser(""); setSteps([]); setPropose(false); setShow(false); list.reload(); changed();
      toast(grant ? "授权已撤销" : "授权已创建，协作者可从接力任务中打开", "ok");
    } catch(e) { setError(errorMessage(e)); } finally {setBusy(false);}
  }
  if (isFinal(run.status) && !list.data?.items.length) return null;
  return <Card title="授权接力" aside={!isFinal(run.status) && !run.plan_stale &&
    <Btn size="sm" variant="subtle" onClick={() => setShow(!show)}><ShareNetwork size={15}/>{show ? "收起" : "添加协作者"}</Btn>}>
    {list.error && <ErrorNote text={list.error} onRetry={list.reload}/>}
    {!show && !list.data?.items.length && <p className="muted small">把检查步骤交给成员或 AI 服务账号，变更仍由你确认。</p>}
    {show && <div className="tc-fields">
      <Picker title="协作者" data={members} value={user} onChange={v => setUser(String(v))}
        empty="暂无其他编辑者，请在权限页添加工作空间成员。"/>
      <Field label="有效期"><EnumSelect title="有效期" items={["15","60","240","1440"]} value={minutes}
        names={{15:"15 分钟",60:"1 小时",240:"4 小时",1440:"24 小时"}} set={setMinutes}/></Field>
      <p className="small muted">默认只共享任务进度和证据摘要。勾选以下步骤后，协作者可用自己的权限继续检查。</p>
      <div className="tc-checks">{allowed.map(s => <label key={s.id}><input type="checkbox"
        checked={selected.includes(s.id)} onChange={() => setSteps(toggle(selected,s.id))}/>{s.title}</label>)}
        {canPropose && <label><input type="checkbox" checked={propose}
          onChange={e => setPropose(e.target.checked)}/>允许建议输入</label>}</div>
      <div><Btn size="sm" disabled={!user} busy={busy} onClick={() => void update()}>确认授权</Btn></div>
    </div>}
    {list.data?.items.map(g => <div className="tc-grant" key={g.grant_ref}>
      <div><strong>{g.delegate_ref}</strong><small>{formatLocal(g.expires_at)} 到期</small>
        <p className="small">{g.constraints.steps?.map(id => template.steps.find(s => s.id === id)?.title).join("、") || "仅查看进度和证据"}
          {g.scope.includes("input.write") && " · 可建议输入"}</p>
        <details><summary>外部客户端接入</summary>
          <p className="muted small">客户端使用协作者自己的凭据，可按任务编号发现授权。</p>
          <Facts data={{"任务":run.id,"授权":g.grant_ref}}/></details></div>
      <Btn size="sm" variant="subtle" disabled={busy} onClick={() => void update(g)}>撤销</Btn>
    </div>)}
    {error && <ErrorNote text={error}/>}
  </Card>;
}

export function SharedRun({ wid, catalog, grant, close, changed }: {
  wid: string; catalog: Catalog; grant: Grant; close: () => void; changed: () => void;
}) {
  const { toast } = usePlatform();
  const [busy,setBusy] = useState(false);
  const [proposal,setProposal] = useState(false);
  const [error,setError] = useState("");
  const response = useLoad(async () => {
    const state = await taskApi.progress(wid,grant.task_id,grant.grant_ref);
    const report = grant.scope.includes("evidence.read") ? await taskApi.evidence(wid,grant) : null;
    return { state, report };
  },[wid,grant.grant_ref]);
  if (response.error) return <ErrorNote text={response.error} onRetry={response.reload}/>;
  if (response.loading || !response.data) return <Loading/>;
  const { state,report } = response.data;
  const template = catalog.templates.find(t => t.id === state.template_id);
  async function resume() {
    setBusy(true); setError("");
    try {
      const res = await taskApi.resume(wid,grant.task_id,state.checkpoint_version,undefined,grant.grant_ref);
      if (res.error) setError(res.error);
    } catch(e) {setError(errorMessage(e));}
    finally {response.reload(); changed(); setBusy(false);}
  }
  if (!template) return <Empty title="此任务版本暂不支持接力" action={<Btn onClick={close}>返回</Btn>}/>;
  if (proposal) return <TaskForm wid={wid} catalog={catalog} template={template}
    initial={{}} open={() => undefined} close={() => setProposal(false)} proposal={async inputs => {
      await taskApi.propose(wid,grant,inputs); toast("建议已发送，等待发起人确认", "ok"); setProposal(false);
    }}/>;
  return <Card title={state.title} sub={grant.delegator + " 委托 · " + formatLocal(grant.expires_at) + " 到期"}
    aside={<Status value={state.status}/>}>
    <div className="tc-fields">
      <p>已完成 {state.steps_done} / {state.steps.length} 步{state.step_title && " · " + state.step_title}</p>
      {state.next_action === "return_to_owner" && <p className="tc-impact">当前步骤由发起人处理。对方可直接从原任务继续。</p>}
      <div className="btn-row">
        {state.can_resume && <Btn busy={busy} onClick={() => void resume()}>继续检查 · {state.step_title}<ArrowRight/></Btn>}
        {!state.read_only && grant.scope.includes("input.write") && ["manual_required","active"].includes(state.status) && <Btn variant="subtle" onClick={() => setProposal(true)}>建议输入</Btn>}
        <Btn variant="subtle" disabled={busy} onClick={response.reload}><ArrowClockwise/>刷新进度</Btn>
      </div>
      {error && <ErrorNote text={error}/>}
      {report && <><h3>证据摘要</h3>
        {!report.evidence.length && <p className="muted">尚无已完成步骤。</p>}
        {report.evidence.map((r,i) => <div key={i}><strong>{r.title}</strong>
          <p className="muted small">{formatLocal(r.finished_at)}</p>
          {!!Object.keys(r.summary).length && <Facts data={r.summary}/>}</div>)}</>}
    </div>
  </Card>;
}

