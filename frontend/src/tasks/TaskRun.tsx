import { PracticeCheck } from "./Practice";
import { useEffect, useRef, useState } from "react";
import { ArrowClockwise, ArrowRight, Check, WarningCircle, X } from "@phosphor-icons/react";
import { Btn, Card, ErrorNote, Loading, useLoad } from "../ui";
import { usePlatform } from "../store";
import { formatLocal } from "../lib/time";
import { taskApi, type Catalog, type Inputs, type Review, type Run, type Step, type Template } from "./api";
import { asList, asObject, asString, labels, canReset, checkStep, effects, errorMessage, isFinal, nextStep, statusText } from "./logic";
import { DataTable, Facts, InputSummary, Risk, Status, VerifiedResult } from "./Evidence";
import { GrantPanel, ReviewInfo } from "./Collaboration";
import { TaskForm } from "./TaskForm";

const eventNames: Record<string,string> = {
  "task.started":"创建任务", "step.claimed":"开始处理", "step.completed":"完成",
  "step.failed":"失败", "step.uncertain":"等待对账", "step.reconciled":"对账",
  "task.cancelled":"取消任务", "plan.invalidated":"计划失效", "task.replaced":"替换任务",
};
const reconciled: Record<string,string> = { confirmed:"已核对业务记录，可以继续复验", unknown:"结果仍未确定，请稍后再查",
  failed:"下游报告失败，请检查回执", not_dispatched:"未提交业务写入，已恢复待处理步骤" };

function approvalRef(run: Run) {
  return asString((run.results.explain_impact || run.results.propose_fix)?.approval_ref);
}

function Timeline({run,template}:{run:Run;template:Template}) {
  return <Card title="步骤与证据" aside={<span className="small muted">检查点 {run.checkpoint_version}</span>}>
    <ol className="tc-plan">{run.steps.map((s,i) => {
      const spec = template.steps.find(m => m.id === s.id);
      const current = ["waiting_approval","ready","manual_required","running","reconciliation_required"].includes(s.status);
      const done = s.status === "succeeded";
      return <li key={s.id} data-status={s.status} aria-current={current ? "step" : undefined}>
        <span>{done ? <Check weight="bold"/> : s.status === "failed" ? <X/> : i+1}</span>
        <div><strong>{s.title}</strong>
          <small>{spec && effects[spec.effect]} · {s.status === "pending" ? "未开始" : statusText[s.status] || s.status}
            {s.finished_at && " · " + formatLocal(s.finished_at)}</small>
          {s.result && <details><summary>查看记录</summary><Facts data={s.result}/></details>}
        </div>
      </li>;
    })}</ol>
  </Card>;
}

function Impact({run, review, step}: {run: Run; review?:Review; step:Step}) {
  if (review) return <ReviewInfo review={review}/>;
  const data = run.results;
  const evidence: Record<string, Inputs | undefined> = {
    confirm_ingest:data.preview_sample, save_mapping:data.review_mapping,
    approve_publish:data.explain_diff, publish_release:data.explain_diff,
    review_rule:data.test_rule, activate_rule:data.test_rule,
  };
  return evidence[step.id] ? <Facts data={evidence[step.id]!}/> : null;
}

type Props = { dashboard:(q:string,name:string)=>void; wid:string; catalog:Catalog; id:string; changed:()=>void; open:(id:string)=>void };

export function TaskRun({wid,catalog,id,changed,open,dashboard}:Props) {
  const {go, confirm, toast, refreshRuntime, setAiOpen, taskRevision} = usePlatform();
  const [busy,setBusy] = useState(false);
  const [error,setError] = useState("");
  const [revise,setRevise] = useState<Inputs>();
  const [stale,setStale] = useState(false);
  const alive = useRef(true);
  const inFlight = useRef(false);
  useEffect(() => { alive.current = true; return () => {alive.current = false;}; },[]);
  const load = useLoad(async () => {
    const run = await taskApi.get(wid,id);
    const approval = approvalRef(run);
    const [review, progress] = await Promise.all([
      approval && !isFinal(run.status) ? taskApi.review(wid,approval).catch(() => null) : undefined,
      !isFinal(run.status) && !run.plan_stale ? taskApi.progress(wid,id).catch(() => null) : undefined,
    ]);
    return {run,review,progress};
  },[wid,id,taskRevision]);
  if (load.error) return <ErrorNote text={load.error} onRetry={load.reload}/>;
  if (!load.data || load.loading) return <Loading/>;
  const {run,review,progress} = load.data;
  const t = catalog.templates.find(t => t.id === run.template_id);
  if (!t) return <ErrorNote text="此任务没有可用的标准模板。"/>;
  const step = nextStep(run);
  const spec = t.steps.find(s => s.id === step?.id);
  const done = run.steps.filter(s => s.status === "succeeded").length;
  const final = isFinal(run.status);
  const mustReview = !!approvalRef(run) && !run.results.apply_fix && !run.results.invoke_action;
  const permitted = !mustReview || (review?.status === "approved" && !review.stale && !review.restricted);
  const canAct = !stale && !busy && t.enabled && !run.plan_stale && !final;
  const canContinue = canAct && (run.status === "active" || run.status === "waiting_approval") && permitted;
  const canRevise = t.enabled && canReset(run,t);
  const needsReconcile = ["running","reconciliation_required"].includes(run.status);
  const pending = progress?.pending_inputs || {};
  const refresh = () => {setStale(false);setError("");load.reload();changed();};

  async function update(fn:()=>Promise<void>) {
    if (inFlight.current || !alive.current) return;
    inFlight.current = true;
    setBusy(true); setError("");
    try {
      await fn();
      if (alive.current) {load.reload(); changed(); void refreshRuntime();}
    } catch(e) {
      // A failed HTTP acknowledgement is not proof that nothing happened.
      if (alive.current) {setError(errorMessage(e));setStale(true);}
    } finally { inFlight.current = false; if (alive.current) setBusy(false); }
  }
  async function proceed(auto:boolean,approval?:string) {
    await update(async () => {
      if (auto) await taskApi.checks(wid,id,run.checkpoint_version);
      else await taskApi.resume(wid,id,run.checkpoint_version,approval);
    });
  }
  function submit() {
    if (!step || !spec || !t || !canContinue) return;
    const approval = run.status === "waiting_approval" ? step.id : undefined;
    if (spec.effect === "check" && !approval) { void proceed(false);return; }
    confirm({ title:step.title + "？", confirmText:step.title,
      body:<div className="tc-fields"><p>{t.impact}</p><p className="muted small">当前账号 {catalog.actor}</p>
        <Impact run={run} step={step} review={review ?? undefined}/>
        <InputSummary template={t} inputs={run.inputs}/></div>,
      danger:spec.effect === "execute" && t.risk === "R4",
      run:async () => proceed(false,approval) });
  }
  function cancel() {
    confirm({title:"取消剩余步骤？",confirmText:"取消任务",danger:true,
      body:<p>已保存的草稿、已执行的动作和已生效的变更将保留。此任务不能再继续。</p>,
      run:async () => update(async () => {await taskApi.cancel(wid,run);})});
  }
  async function reconcile() {
    await update(async () => {
      const out = await taskApi.reconcile(wid,run);
      const state = out.reconciliation || "unknown";
      toast(reconciled[state] || "已核对进度",["confirmed","not_dispatched"].includes(state) ? "ok":"warn");
    });
  }
  if (revise) return <TaskForm wid={wid} catalog={catalog} template={t} original={run} initial={revise}
    open={newRun => {changed();open(newRun.id);}} close={() => setRevise(undefined)}/>;
  return <div className="tc-form-layout">
    <div className="tc-main">
      <Card title={t.title} sub={run.owner + " 发起 · " + formatLocal(run.created_at)}
        aside={<div className="btn-row"><Risk template={t}/><Status value={run.status}/></div>}>
        <div className="tc-fields">
          {run.practice && <PracticeCheck wid={wid} initial={run.practice} finished={run.status === "succeeded"}
            refresh={refresh} locked={busy || stale} assistant={!!progress}/>}
          <progress value={done} max={run.steps.length} aria-label="任务进度"/>
          <div className="tc-section-title"><strong aria-live="polite">{done} / {run.steps.length} 步已完成</strong>
            <div className="btn-row">
              {progress && run.practice?.status !== "active" && <Btn variant="subtle" size="sm" disabled={busy} onClick={()=>setAiOpen(true)}>交给助手</Btn>}
              <Btn variant="link" size="sm" disabled={busy} onClick={refresh}><ArrowClockwise/>刷新进度</Btn>
            </div></div>
          {run.replaces && <Btn variant="link" onClick={() => open(run.replaces!)}>查看原任务记录</Btn>}
          {run.plan_stale && <div className="tc-impact">计划已变更，旧授权和确认不再有效。
            {run.replaced_by && <Btn variant="link" size="sm" onClick={() => open(run.replaced_by!)}>打开新任务</Btn>}</div>}
          {!final && !run.plan_stale && step && <><div className="tc-current">
            <h3>{step.title}</h3><p>{t.impact}</p>
            {mustReview && !review && <p role="alert">无法读取审批详情，请刷新后再确认。</p>}
            {(run.status === "waiting_approval" || spec?.effect === "execute") &&
              <Impact run={run} review={review ?? undefined} step={step}/>}
            {mustReview && review?.status === "pending" && !review.stale && <p>等待另一位编辑者独立审批。审批完成后请刷新进度。</p>}
            {run.revision_mode === "request_again" &&
              <p>原审批无法使用。请核对输入，预览最新影响后重新申请。原有授权不会沿用。</p>}
            {needsReconcile && <p>请先查询业务回执。对账不会再次提交动作。</p>}
          </div>
            <div className="btn-row">
              {needsReconcile ? <Btn busy={busy} disabled={!canAct} onClick={() => void reconcile()}>核对执行结果</Btn> :
                canContinue && <>
                  {checkStep(spec) && progress?.can_run_checks && <Btn busy={busy} onClick={() => void proceed(true)}>连续完成检查</Btn>}
                  <Btn variant={checkStep(spec) ? "subtle" : "primary"} onClick={submit}>
                    {checkStep(spec) && "单步 · "}{step.title}<ArrowRight size={14}/></Btn>
                </>}
              {canRevise && <Btn variant="subtle" disabled={!canAct} onClick={() => setRevise(run.inputs)}>
                {run.revision_mode === "request_again" ? "核对后重新申请" : "修改输入"}</Btn>}
              {!needsReconcile && <Btn variant="link" disabled={!canAct} onClick={cancel}>取消任务</Btn>}
              {busy && <span className="muted" role="status">正在读取执行结果…</span>}
            </div>
            {canRevise && Object.keys(pending).length > 0 && <div className="tc-impact">
              <h3>{progress?.proposal_by} 建议修改</h3>
              <InputSummary template={t} inputs={pending}/>
              <Btn size="sm" variant="subtle" onClick={() => setRevise({...run.inputs,...pending})}>采用建议并重新检查</Btn>
            </div>}
          </>}
          {error && <ErrorNote text={error + " 请先刷新进度，核对这一步是否已执行。"} onRetry={refresh}/>}
          {run.status === "failed" && <>
            <div className="tc-impact" role="alert"><strong><WarningCircle/> {step?.title || "任务"}未通过</strong>
              <p>{step?.error || "请核对步骤记录和权限。"}</p>
            </div>
            {step?.result?.code === "mapping_blocked" ? <MappingReport report={step.result}/> :
              step?.result && <Facts data={step.result}/>}
            <div className="btn-row">{canRevise && <Btn onClick={() => setRevise(run.inputs)}>
              {run.revision_mode === "repair_mapping" ? "修正映射并重新检查" : "修正输入"}</Btn>}
              <Btn variant="subtle" onClick={() => go(t.route)}>到相关页面检查</Btn></div>
          </>}
          {run.status === "succeeded" && !run.plan_stale && <>
            <VerifiedResult wid={wid} run={run} dashboard={dashboard}/>
            <div className="btn-row">
              <Btn variant="subtle" onClick={() => go(t.route)}>查看相关业务页面<ArrowRight size={14}/></Btn>
              <Btn variant="link" onClick={() => go("tasks",{template:t.id})}>新建同类任务</Btn></div>
          </>}
          <details className="tc-disclosure"><summary>查看任务输入</summary><InputSummary template={t} inputs={run.inputs}/></details>
          <details className="tc-disclosure"><summary>任务编号与操作记录</summary>
            <Facts data={{"任务编号":run.id,"计划编号":run.plan_ref}}/>
            <ol>{run.history.map((h,i) => <li className="tc-audit" key={i}>
              <time>{formatLocal(h.at)}</time><span>{h.actor} · {eventNames[h.event] || h.event}
                {h.step_id && " · " + run.steps.find(s => s.id === h.step_id)?.title}
                {h.outcome && " · " + reconciled[h.outcome]}</span></li>)}</ol>
          </details>
        </div>
      </Card>
      {t.enabled && <GrantPanel wid={wid} run={run} template={t} changed={changed}/>}
    </div>
    <aside className="tc-side"><Timeline run={run} template={t}/></aside>
  </div>;
}


function MappingReport({report}:{report:Inputs}) {
  const checks = asList<Inputs>(report.field_checks);
  const blockers = asList<Inputs>(report.blockers);
  return <div className="tc-fields">
    <Facts data={{coverage:report.coverage,report_ref:report.report_ref,mapping_version:report.mapping_version}}/>
    <ul>{blockers.map((item,i)=><li key={i}>
      {item.field ? <b>{String(item.field)} · </b> : null}
      {asString(item.message)}
      {typeof item.count==="number" && " 共 " + item.count + " 条。"}
      {typeof item.index==="number" && " 首次出现在第 " + (item.index+1) + " 行。"}
      {item.code === "duplicate_key" && "请检查重复数据，或选择能共同确定唯一记录的字段。"}
    </li>)}</ul>
    {!!checks.length && <details className="tc-disclosure"><summary>查看字段校验报告</summary>
      <DataTable table={{title:"映射字段检查",total:checks.length,rows:checks.map(c=>{
        const first=asObject(c.first_error);
        return {"数据列":c.source_field,"目标属性":c.target_property,
          "转换":labels[asString(c.transform) || "raw"] || c.transform,
          "错误数":c.errors,"首次出错行":typeof first.index==="number" ? first.index+1 : "—"};
      })}}/></details>}
  </div>;
}

export function ReadOnlyTask({wid,id}:{wid:string;id:string}) {
  const state = useLoad(()=>taskApi.progress(wid,id),[wid,id]);
  if (state.error) return <ErrorNote text={state.error} onRetry={state.reload}/>;
  if (state.loading || !state.data) return <Loading/>;
  const data = state.data;
  return <Card title={data.title} aside={<Status value={data.status}/>}>
    <p>当前账号仅可查看进度。核对输入、查看原始记录或继续办理需要编辑权限。</p>
    <p>{data.steps_done} / {data.steps.length} 步已完成{data.step_title && " · " + data.step_title}</p>
    <Btn variant="subtle" onClick={state.reload}>刷新进度</Btn>
  </Card>;
}
