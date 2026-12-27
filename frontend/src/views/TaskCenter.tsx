import { useEffect, useRef, useState } from "react";
import { ArrowClockwise, ArrowLeft, ArrowRight, ChartBar, CheckSquare, Database, Graph,
  Lightning, LinkSimple, MagnifyingGlass, RocketLaunch, Sparkle, WarningCircle, Wrench } from "@phosphor-icons/react";
import { routeInputs } from "../tasks/logic";
import { usePlatform } from "../store";
import { Btn, Card, Empty, ErrorNote, Loading, PageHead, Select, TextInput, useLoad } from "../ui";
import { formatLocal } from "../lib/time";
import { taskApi, type Catalog, type Grant, type Inputs, type Page, type ReviewStub, type Selection,
  type Summary, type Template, type TemplateId } from "../tasks/api";
import { TaskForm } from "../tasks/TaskForm";
import { ReadOnlyTask, TaskRun } from "../tasks/TaskRun";
import { ReviewPanel, SharedRun } from "../tasks/Collaboration";
import { InputSummary, Risk, Status } from "../tasks/Evidence";
import { errorMessage, groups } from "../tasks/logic";
import "../tasks/tasks.css";

const icons = { connect_data: Database, create_ontology: Graph, configure_mapping: LinkSimple,
  publish_ontology: RocketLaunch, query_objects: MagnifyingGlass, analyze_anomaly: WarningCircle,
  build_dashboard: ChartBar, create_rule: CheckSquare, execute_action: Lightning, diagnose_repair: Wrench };
const tabs = { new:"发起任务", mine:"我的任务", reviews:"待我审批", shared:"接力任务" };
type Tab = keyof typeof tabs;
type Inbox = { tasks: Page<Summary>; reviews: Page<ReviewStub>; shared: Page<Grant> };
const blank = <T,>(): Page<T> => ({ items:[],total:0,offset:0,next_offset:null });

export default function TaskCenter() {
  const {wid,token} = usePlatform();
  return wid ? <WorkspaceTasks key={JSON.stringify([wid,token])} wid={wid}/> : null;
}

function WorkspaceTasks({wid}: {wid:string}) {
  const result = useLoad(() => taskApi.catalog(wid),[wid]);
  if (result.error) return <ErrorNote text={result.error} onRetry={result.reload}/>;
  if (!result.data || result.loading) return <Loading/>;
  return <Center key={wid + result.data.actor} wid={wid} catalog={result.data}/>;
}

function Center({wid,catalog}:{wid:string;catalog:Catalog}) {
  const { params, go, taskIntent, setTaskIntent, taskRevision } = usePlatform();
  const [grant,setGrant] = useState<Grant>();
  const [review,setReview] = useState<string>();
  const [prefill,setPrefill] = useState<{id:string;inputs:Inputs;clarifications?:Selection["clarifications"]}>();
  const [offset,setOffset] = useState(0);
  const [status,setStatus] = useState("");
  const [issued,setIssued] = useState(false);
  const active: Tab = Object.prototype.hasOwnProperty.call(tabs, params.tab) ? params.tab as Tab : "new";
  const tab = params.task ? "mine" : params.template ? "new" : active;
  const canUse = catalog.templates.some(t => t.enabled);
  const inbox = useLoad(async ():Promise<Inbox> => {
    const [tasks,reviews,shared] = await Promise.all([
      taskApi.tasks(wid,tab === "mine" ? offset : 0, tab === "mine" ? status : "open"),
      canUse ? taskApi.reviews(wid,tab === "reviews" ? offset : 0) : Promise.resolve(blank<ReviewStub>()),
      taskApi.grants(wid,"",tab === "shared" ? offset : 0, tab === "shared" && issued ? "issued" : "incoming"),
    ]);
    return {tasks,reviews,shared};
  },[wid,tab,offset,status,issued,canUse,taskRevision]);
  const detail = !!(params.task || params.template || grant || review);
  const template = catalog.templates.find(t => t.id === params.template);
  const show = (next:Tab) => {
    if (next === tab && !detail && !offset && !status) inbox.reload();
    setGrant(undefined); setReview(undefined); setPrefill(undefined); setOffset(0); setStatus("");
    if (next !== "shared" || tab !== "shared") setIssued(false);
    go("tasks",next === "new" ? undefined : {tab:next});
  };
  const open = (task:string) => {setGrant(undefined);setReview(undefined);setOffset(0);go("tasks",{task});};
  const choose = (t:Template, inputs:Inputs={},clarifications?:Selection["clarifications"]) => {
    setTaskIntent("");setPrefill({id:t.id,inputs,clarifications});go("tasks",{template:t.id});
  };
  const refresh = () => inbox.reload();
  useEffect(() => {
    if (detail) return;
    const onFocus = () => { if (document.visibilityState === "visible") inbox.reload(); };
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  }, [detail,inbox.reload]);
  const scroll = useRef<HTMLDivElement>(null);
  useEffect(() => {scroll.current?.scrollIntoView({block:"start",behavior:"instant"});},[params.task,params.template,grant,review,tab]);
  useEffect(() => { if (tab !== "shared") setGrant(undefined); if (tab !== "reviews") setReview(undefined); },[tab]);
  let body;
  if (params.task && !canUse) body = <ReadOnlyTask key={params.task} id={params.task} wid={wid}/>;
  else if (params.task) body = <TaskRun key={params.task} id={params.task} wid={wid} catalog={catalog}
    open={open} changed={refresh} dashboard={(ref,name) => {
      const board = catalog.templates.find(t => t.id === "build_dashboard" && t.enabled);
      if (board) choose(board, {query_refs:[ref],title:name + " · 对象看板"});
    }}/>;
  else if (params.template) body = !template || !template.enabled ? <Empty title="任务不可用"
    hint="请确认工作空间权限，或选择其他任务。" action={<Btn onClick={() => show("new")}>查看目录</Btn>}/> :
    <TaskForm key={JSON.stringify([template.id,params.type,params.ref])} wid={wid} catalog={catalog} template={template}
      clarifications={prefill?.id === template.id ? prefill.clarifications : undefined}
      initial={prefill?.id === template.id ? prefill.inputs : routeInputs(template.id,params)}
      open={r => {refresh();open(r.id);}} close={() => show("new")}/>;
  else if (grant) body = <SharedRun key={grant.grant_ref} wid={wid} catalog={catalog} grant={grant}
    close={() => show("shared")} changed={refresh}/>;
  else if (review) body = <ReviewPanel wid={wid} id={review} done={() => {show("reviews");refresh();}}/>;
  else if (tab === "new") body = <div className="tc-home-layout">
    <Library wid={wid} catalog={catalog} choose={choose} initial={taskIntent}/>
    <aside className="tc-side">
      <Card title="继续处理" aside={<Btn variant="link" size="sm" onClick={() => show("mine")}>全部任务<ArrowRight/></Btn>}>
        {inbox.loading ? <Loading/> : inbox.error ? <ErrorNote text={inbox.error} onRetry={refresh}/> :
          inbox.data?.tasks.items.length ? <TaskRows tasks={inbox.data.tasks.items.slice(0,5)} open={open} compact/> :
          <p className="tc-gap">没有未完成的任务。创建后可随时回到这里继续。</p>}
      </Card>
      <Card title="协作待办">
        <button className="tc-inline" onClick={() => show("reviews")}><span>待我审批</span>
          <strong>{inbox.data?.reviews.total ?? "–"}</strong><ArrowRight/></button>
        <button className="tc-inline" onClick={() => show("shared")}><span>收到的接力</span>
          <strong>{inbox.data?.shared.total ?? "–"}</strong><ArrowRight/></button>
      </Card>
    </aside>
  </div>;
  else {
    const data = inbox.data;
    const page = data && (tab === "mine" ? data.tasks : data[tab]);
    const select = tab === "shared" ? <Select aria-label="接力方向" value={issued ? "issued" : "incoming"}
      onChange={e=>{setIssued(e.target.value==="issued");setOffset(0);}}>
      <option value="incoming">我收到的</option><option value="issued">我发出的</option>
    </Select> : tab === "mine" && <Select aria-label="任务状态" value={status} onChange={e => {
      setStatus(e.target.value); setOffset(0);
    }}><option value="">全部状态</option><option value="open">未完成</option><option value="waiting_approval">待确认</option>
      <option value="reconciliation_required">待对账</option><option value="succeeded">已完成</option>
      <option value="failed">未通过</option><option value="cancelled">已取消</option></Select>;
    body = <Card title={tabs[tab]} aside={select}>
      {inbox.error ? <ErrorNote text={inbox.error} onRetry={refresh}/> : !data || inbox.loading ? <Loading/> :
        !page?.items.length ? <Empty title={tab === "reviews" ? "没有待审批的申请" : tab === "shared" ? "没有有效的接力授权" : "没有符合条件的任务"}
          hint={tab === "reviews" ? "其他成员提交业务变更后，你可以在这里核对影响并决定是否批准。" :
            tab === "shared" ? issued ? "在任务详情中可以添加协作者和指定检查步骤。" : "成员授权后，你可以在这里继续指定的检查步骤。" : "发起任务后，进度会自动保存在当前工作空间。"}
          action={tab === "mine" && <Btn variant="subtle" onClick={() => show("new")}>发起任务</Btn>}/> :
          tab === "mine" ? <TaskRows tasks={data.tasks.items} open={open}/> :
          tab === "reviews" ? data.reviews.items.map(r => <button className="tc-row" key={r.approval_ref}
            onClick={() => setReview(r.approval_ref)}>
            <span><strong>{r.action} · {r.target}</strong><small>{r.requester} 申请 · {formatLocal(r.expires_at)} 到期</small></span>
            <Status value="pending"/><ArrowRight/></button>) :
            data.shared.items.map(g => {
              const mine = g.delegator === catalog.actor;
              return <button key={g.grant_ref} className="tc-row" onClick={() => mine ? open(g.task_id) : setGrant(g)}>
                <span><strong>{g.task?.title || "任务授权"} · {mine ? "委托给 " + g.delegate_ref : "来自 " + g.delegator}</strong>
                  <small>{g.constraints.steps?.length || 0} 项可接力检查 · {formatLocal(g.expires_at)} 到期</small></span>
                {g.task && <Status value={g.task.status}/>}<ArrowRight/></button>;
            })}
      {page && (offset > 0 || page.next_offset !== null) && <div className="btn-row tc-footer">
        <Btn variant="subtle" disabled={!offset} onClick={() => setOffset(Math.max(0,offset-(tab==="mine"?12:50)))}>上一页</Btn>
        <span>共 {page.total} 项</span><Btn variant="subtle" disabled={page.next_offset===null}
          onClick={() => setOffset(page.next_offset || 0)}>下一页</Btn>
      </div>}
    </Card>;
  }

  return <div className="tc" ref={scroll}>
    <PageHead title="任务中心" desc={detail ? undefined : "从业务目标出发，检查输入、确认变更并核对结果。"}
      actions={detail ? <Btn variant="subtle" onClick={() => show(tab)}><ArrowLeft/>{tab === "new" ? "返回目录" : "返回" + tabs[tab]}</Btn> :
        <Btn variant="subtle" onClick={refresh} busy={inbox.loading}><ArrowClockwise/>刷新</Btn>}/>
    <nav aria-label="任务中心导航" className="tc-tabs">{(Object.keys(tabs) as Tab[]).map(k =>
      <button type="button" key={k} aria-current={k===tab?"page":undefined} onClick={() => show(k)}>
        {tabs[k]}{k === "reviews" && !!inbox.data?.reviews.total && <span>{inbox.data.reviews.total}</span>}
      </button>)}</nav>
    {body}
  </div>;
}

function TaskRows({tasks,open,compact=false}:{tasks:Summary[];open:(id:string)=>void;compact?:boolean}) {
  return <>{tasks.map(row => <button type="button" className="tc-row" key={row.id} onClick={() => open(row.id)}>
    <span><strong>{row.title}{row.subject && " · " + row.subject}</strong>
      <small>{row.steps_done} / {row.steps_total} 步 {row.current?.title}{!compact && " · " + formatLocal(row.updated_at)}</small>
    </span><Status value={row.status}/>{!compact && <ArrowRight size={15}/>}
  </button>)}</>;
}

function Library({wid,catalog,initial,choose}:{wid:string;catalog:Catalog;initial:string;choose:(t:Template,inputs?:Inputs,clarifications?:Selection["clarifications"])=>void}) {
  const [text,setText] = useState(initial);
  const [selection,setSelection] = useState<Selection>();
  const [error,setError] = useState("");
  const [model,setModel] = useState(false);
  const [busy,setBusy] = useState(false);
  const request = useRef(0);
  const {setTaskIntent} = usePlatform();
  async function recommend(intent:string,withModel:boolean) {
    const seq = ++request.current;
    setBusy(true);setError("");setSelection(undefined);
    try {
      const result = await taskApi.recommend(wid,intent,withModel);
      if (seq === request.current) setSelection(result);
    } catch(e) {if (seq === request.current) setError(errorMessage(e));}
    finally {if (seq === request.current) setBusy(false);}
  }
  useEffect(() => {
    if (initial) { setText(initial); void recommend(initial,false); setTaskIntent(""); }
  },[initial]);
  const list = catalog.templates;
  const candidates = selection?.candidates.map(id => list.find(t => t.id === id)).filter(Boolean) as Template[] | undefined;
  function row(id:TemplateId, suggested=false) {
    const Icon = icons[id];
    const template = list.find(t => t.id === id);
    if (!template) return null;
    const disabled = !template.enabled || (id === "create_ontology" && catalog.has_ontology);
    return <button key={id} type="button" className="tc-template" disabled={disabled} data-template={id}
      onClick={() => choose(template,suggested ? selection?.suggested_inputs : {},suggested ? selection?.clarifications : undefined)}>
      <Icon size={21}/><span><strong>{template.title}</strong><small>{!template.enabled ? "当前账号无操作权限" :
        disabled ? "此空间已有本体，可前往本体页修订" : template.impact}</small></span>
      <Risk template={template}/><ArrowRight size={15}/>
    </button>;
  }
  return <div className="tc-main">
    <form className="tc-intent" onSubmit={e => {e.preventDefault();void recommend(text.trim(),model);}}>
      <label htmlFor="task-goal"><Sparkle size={20}/>今天要完成什么？</label>
      <div className="btn-row">
        <TextInput id="task-goal" value={text} maxLength={2000} placeholder="例如，查询余额大于 10 的车辆，最多返回 20 条"
          onChange={e => {setText(e.target.value);request.current++;setSelection(undefined);setError("");setBusy(false);}}/>
        <Btn type="submit" disabled={!text.trim()} busy={busy}>匹配任务<ArrowRight size={15}/></Btn>
      </div>
      {catalog.model_available && <label className="tc-model"><input type="checkbox" checked={model}
        onChange={e => setModel(e.target.checked)}/>用工作空间模型辅助识别 · 仅发送描述和任务目录，请勿输入敏感信息</label>}
      {error && <ErrorNote text={error}/>}
      {selection && <div className="tc-matches" role="status"><p>{!candidates?.length ?
        "暂时无法确定目标，请从下方选择任务。" : selection.source === "model" ?
          "请确认下面的建议是否符合目标。" : selection.needs_choice ?
          "有多种可能，请先选择要办理的任务和对象。" : "建议从这项任务开始，请核对后继续。"}</p>
        {selection.notice && <p className="muted small">{selection.notice}</p>}
        {candidates?.length === 1 && Object.keys(selection.suggested_inputs).length > 0 &&
          <InputSummary template={candidates[0]} inputs={selection.suggested_inputs}/>}
        {selection.question && <p>{selection.question}</p>}
        {candidates?.map(t => row(t.id,true))}</div>}
    </form>
    {groups.map(group => <section key={group.name} className="tc-group">
      <h2>{group.name}</h2>{group.ids.map(id => row(id))}
    </section>)}
  </div>;
}

