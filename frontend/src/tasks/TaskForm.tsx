import { useRef, useState } from "react";
import { ArrowLeft, ArrowRight, Check, Plus } from "@phosphor-icons/react";
import { api } from "../api";
import { Btn, Card, ErrorNote, Field, TextInput } from "../ui";
import { usePlatform } from "../store";
import { taskApi, type Catalog, type Inputs, type Preview, type Run, type Template } from "./api";
import { allowedInputs, asList, asObject, asString, changeInputs, effects, encodeClauses, errorMessage,
  normalizeClauses, queryClauses, taskId, toggle, type Clause } from "./logic";
import { choiceLabel, EnumSelect, Picker, useChoices, ValueInput } from "./Controls";
import { blankObject, MappingFields, ModelFields } from "./ModelFields";
import { TimeComparison } from "./TimeComparison";
import { ReadPaths } from "./ReadPaths";
import { Conditions, emptyClause } from "./Conditions";
import { InputSummary, Risk } from "./Evidence";

function initialInputs(t: Template, initial: Inputs): Inputs {
  const data = allowedInputs(t, initial);
  if (t.id === "create_ontology" && !data.objects) data.objects = [blankObject()];
  if (t.id === "query_objects" && data.limit == null) data.limit = 50;
  if (t.id === "create_rule" && !data.severity) data.severity = "error";
  const target = asString(data.target || data.object_ref);
  if (target) data.object_type = target.split("/")[0];
  else if (t.id === "execute_action" || t.id === "diagnose_repair") data.object_type = asString(initial.object_type);
  return data;
}

export function TaskForm({ wid, catalog, template: t, initial, original, close, open, proposal, clarifications = [] }: {
  wid: string; catalog: Catalog; template: Template; initial: Inputs; original?: Run;
  clarifications?: {field:string;message:string}[];
  close: () => void; open: (run: Run) => void; proposal?: (input: Inputs) => Promise<void>;
}) {
  const { go, toast } = usePlatform();
  const id = t.id;
  const has = (key: string) => t.fields.some(f => f.key === key);
  const missingLimit = clarifications.some(c => c.field === "limit");
  const [values,setValues] = useState<Inputs>(() => {
    const data = initialInputs(t, initial);
    if (missingLimit) delete data.limit;
    return data;
  });
  const [actionFields, setActionFields] = useState<string[]>([]);
  const [capability, setCapability] = useState("");
  const [clauses,setClauses] = useState<Clause[]>(() => {
    if (clarifications.some(c=>c.field === "filters")) return [emptyClause()];
    if (id !== "create_rule") return queryClauses(initial.filters);
    const condition = asObject(initial.condition);
    return condition.all ? asList<Clause>(condition.all) : [condition.field ? condition as Clause : emptyClause()];
  });
  const [saving, setSaving] = useState("");
  const [notice, setNotice] = useState("");
  const [review, setReview] = useState<{ report: Preview; inputs: Inputs; taskId: string }>();
  const [preview, setPreview] = useState<Preview>();
  const inFlight = useRef(false);
  const head = useRef<HTMLDivElement>(null);
  const actionTask = has("action_ref") || has("capability_id");
  const wantsObjects = has("object_type") || actionTask || has("query_refs");
  const name = asString(values.object_type);
  const draft = asString(values.draft_ref);
  const source = asString(values.source);
  const sources = useChoices(wid,"sources","",has("source"));
  const assets = useChoices(wid,"assets",source,!!source);
  const drafts = useChoices(wid,"drafts","",has("draft_ref"));
  const objects = useChoices(wid,"objects",draft,wantsObjects && (!has("draft_ref") || !!draft));
  const instances = useChoices(wid,"instances",name,!!name && (has("object_refs") || actionTask));
  const releases = useChoices(wid,"releases","",has("version"));
  const rules = useChoices(wid,"rules",name,!!name && has("rule_version"));
  const actions = useChoices(wid,"actions",name,!!name && actionTask);
  const caps = useChoices(wid,"capabilities",name,!!name && actionTask);
  const queries = useChoices(wid,"queries","",has("query_refs"));
  const props = objects.items.find(o => o.id === name)?.properties || [];
  const columns = assets.items.find(a => a.id === values.asset)?.columns || [];
  const actionKey = has("action_ref") ? "action_ref" : "capability_id";
  const action = actions.items.find(a => a.id === values[actionKey]);
  const params = Object.entries(action?.params_schema || {});
  const cap = caps.items.find(c => c.id === capability);
  const args = asObject(values.args);
  const names = Object.fromEntries([sources,assets,drafts,objects,instances,releases,rules,actions,queries]
    .flatMap(data => data.items.map(c => [c.id, choiceLabel(c)])));
  const issue = (key: string) => preview?.issues.find(p => p.field === key)?.message;
  function merge(patch: Inputs) {
    setNotice(""); setPreview(undefined); setValues(v => ({...v,...patch}));
  }
  function change(key: string, value: unknown) {
    setNotice(""); setPreview(undefined);
    if (key === "object_type" || key === "draft_ref") {
      setClauses(id === "create_rule" ? [emptyClause()] : []);
      setCapability(""); setActionFields([]); instances.setSearch("");
    }
    if (key === "source") assets.setSearch("");
    setValues(v => changeInputs(v, key, value));
  }
  async function work(which: string, fn: () => Promise<void>) {
    if (inFlight.current) return;
    inFlight.current = true;
    setSaving(which); setNotice("");
    try { await fn(); } catch (e) { setNotice(errorMessage(e)); }
    finally { inFlight.current = false; setSaving(""); }
  }
  const focus = () => requestAnimationFrame(() => head.current?.focus());
  async function check() {
    const inputs = allowedInputs(t, values);
    if (id === "create_rule" || id === "query_objects") {
      const rows = normalizeClauses(clauses, props);
      if (id === "create_rule") inputs.condition = rows.length === 1 ? rows[0] : { all: rows };
      else if (rows.length) inputs.filters = encodeClauses(rows);
      else delete inputs.filters;
    }
    if (proposal) {
      if (!Object.keys(inputs).length) throw new Error("请先补充建议内容。");
      await proposal(inputs); return;
    }
    const report = await taskApi.validate(wid, id, inputs);
    setPreview(report);
    if (report.valid && report.preview_digest) setReview({report,inputs,taskId:taskId()});
    focus();
  }
  const text = (key:string,label:string,placeholder?:string) => <Field label={label} error={issue(key)}>
    <TextInput value={asString(values[key])} placeholder={placeholder} onChange={e => change(key, e.target.value)}/>
  </Field>;
  const link = (where: string, title: string) => <Btn size="sm" variant="link" onClick={() => go(where)}>{title}<ArrowRight/></Btn>;
  const makeQuery = async () => {
    const data = await taskApi.saveQuery(wid,name);
    change("query_refs", [...asList<string>(values.query_refs), data.query_ref]);
    queries.refresh(); toast("已保存查询并选中", "ok");
  };
  return <div className="tc-form-layout">
    <div className="tc-main" ref={head} tabIndex={-1}>
      <Card title={review ? "核对计划" : proposal ? "补充输入建议" : t.title} aside={<Risk template={t}/>}
        sub={review ? t.title + " · 执行账号 " + catalog.actor : t.impact}>
        {review ? <div className="tc-fields">
          <InputSummary template={t} inputs={review.inputs} names={names}/>
          <div className="tc-impact"><strong>影响范围</strong><p>{review.report.impact}</p>
            <p>{original?.revision_mode === "repair_mapping" ?
              "原任务保留失败记录和校验报告。新任务会重新检查映射，已有授权不继承。" :
              original ? "建立新计划后，原任务将取消，已有授权和审批失效。" :
              "创建后可逐步执行。需要确认的操作将在对应步骤暂停。"}</p>
          </div>
          {notice && <ErrorNote text={notice}/>}
          <div className="btn-row">
            <Btn variant="subtle" disabled={!!saving} onClick={() => { setReview(undefined); setNotice(""); focus(); }}>
              <ArrowLeft size={15}/>修改输入</Btn>
            <Btn busy={!!saving} onClick={() => void work("create", async () => {
              const created = await taskApi.begin(wid,review.taskId,id,review.inputs,review.report.preview_digest!,original);
              open(created);
            })}>{original ? "替换原任务" : "创建任务"}<ArrowRight size={15}/></Btn>
          </div>
        </div> : <form onSubmit={e => {e.preventDefault(); void work("preview",check);}}>
          <fieldset disabled={!!saving} className="tc-fields">
            {clarifications.length > 0 && <div className="tc-impact" role="note">
              {clarifications.map(c=><p key={c.field}>{c.message}</p>)}
              {clarifications.some(c=>c.field==="filters") && <p>如需查询全部可见对象，请删除空的筛选条件。</p>}
            </div>}
            {preview && !preview.valid && <div className="tc-impact" role="alert"><strong>需要补充或修正</strong>
              <ul>{preview.issues.map((problem,i) => <li key={i}>{problem.message}</li>)}</ul></div>}
            {proposal && <p className="muted">只将有值的字段发送给发起人。发起人检查后才能生成新计划。</p>}
            {has("name") && text("name",id === "create_rule" ? "规则名称" : "本体名称")}
            {has("description") && text("description","业务说明（选填）")}
            {has("objects") && <ModelFields catalog={catalog} values={values} set={merge}/>}
            {has("symptom") && text("symptom","故障现象","描述已观察到的问题")}
            {has("source") && <><Picker title="数据源" data={sources} value={values.source} error={issue("source")}
              onChange={v => change("source",v)} empty={link("data","先配置数据源")}/>
              <Picker title="数据表" data={assets} value={values.asset || values.dataset} error={issue("asset") || issue("dataset")}
                placeholder={source ? undefined : "请先选择数据源"} onChange={v => change(has("asset") ? "asset" : "dataset",v)}
                empty={link("data","检查数据源和表权限")}/></>}
            {has("draft_ref") && <div>
              <Picker title="建模草稿" data={drafts} value={draft} onChange={v => change("draft_ref",v)}
                empty={catalog.has_ontology ? "请从当前本体创建草稿" : link("ontology","先创建本体")}/>
              {catalog.has_ontology && !proposal && <Btn variant="link" size="sm" busy={saving === "draft"}
                onClick={() => void work("draft",async () => {
                  const result = await taskApi.draft(wid); change("draft_ref",result.draft_ref); drafts.refresh();
                })}><Plus/>从当前本体创建草稿</Btn>}
            </div>}
            {has("version") && <><Picker title="发布快照" data={releases} value={values.version} error={issue("version")}
              onChange={v => change("version",v)} empty={link("ontology","先发布本体")}
              hint="将此快照部署到当前环境，发布前需再次确认。"/>
              {text("notes","发布说明（选填）")}
              {!proposal && catalog.has_published && <div><Btn variant="subtle" size="sm" busy={saving === "cut"}
                onClick={() => void work("cut",async () => {
                  const result = await api.cutRelease(wid,asString(values.notes));
                  change("version",result.id); releases.refresh();
                })}><Plus/>从当前版本创建快照</Btn></div>}</>}
            {has("title") && text("title","驾驶舱标题")}
            {has("audience") && text("audience","使用人群（选填）")}
            {has("query_refs") && <Picker title="已保存的查询" data={queries} value={values.query_refs}
              error={issue("query_refs")} onChange={v => change("query_refs",v)} multiple empty="尚无保存查询，可以在下面创建。"/>}
            {wantsObjects && <Picker title={has("query_refs") ? "用对象类型创建查询" : "对象类型"} data={objects}
              placeholder={has("draft_ref") && !draft ? "请先选择建模草稿" : "请选择对象类型"}
              value={name} error={issue("object_type")} onChange={v => change("object_type",v)}
              empty={link("ontology", "检查本体发布状态")}/>}
            {has("query_refs") && !proposal && <div className="btn-row">
              <Btn variant="subtle" size="sm" disabled={!name} busy={saving === "query"}
                onClick={() => void work("query",makeQuery)}><Plus/>查询并保存前 50 条</Btn>
              <span className="muted small">只保存当前账号可见的记录</span></div>}
            {has("mappings") && !!name && <MappingFields columns={columns} properties={props}
              values={values} set={merge} catalog={catalog}/>}
            {has("paths") && !!name && <ReadPaths key={name} wid={wid} name={name} value={values.paths}
              change={v => change("paths",v)} error={issue("paths")}/>}
            {has("filters") && <>
              {!!name && <Conditions clauses={clauses} set={setClauses} properties={props}/>}
              <Field label="最多返回条数" error={issue("limit")}>
                <TextInput type="number" required={missingLimit} min="1" max="500" step="1" value={values.limit as number ?? ""}
                  onChange={e => change("limit",e.target.value ? e.target.valueAsNumber : undefined)}/>
              </Field>
            </>}
            {has("condition") && !!name && <>
              <Conditions clauses={clauses} set={setClauses} properties={props} rule/>
              <Field label="严重程度"><EnumSelect title="严重程度" value={values.severity} items={catalog.severities}
                set={v => change("severity",v)}/></Field>
            </>}
            {has("rule_version") && <Picker title="已发布规则" data={rules} value={values.rule_version} error={issue("rule_version")}
              placeholder={name ? undefined : "请先选择对象类型"} onChange={v => change("rule_version",v)}
              empty={<Btn variant="link" size="sm" onClick={() => go("tasks",{template:"create_rule", type:name})}>创建规则</Btn>}/>}
            {has("time_range") && <TimeComparison wid={wid} value={values.time_range}
              change={v => change("time_range",v)} error={issue("time_range")}/>}
            {has("object_refs") && <Picker title="检查对象" multiple data={instances} value={values.object_refs}
              placeholder="请先选择对象类型" onChange={v => change("object_refs",v)} error={issue("object_refs")}
              empty={link("state","检查对象实例")} hint={values.time_range ? "仅比较所选时点的对象状态，每次最多 500 个。" : "使用当前可见的对象状态试算，每次最多 500 个。"}/>}
            {actionTask && <>
              <Picker title={has("object_ref") ? "故障对象" : "目标对象"} data={instances}
                value={values.object_ref || values.target} placeholder={name ? undefined : "请先选择对象类型"}
                onChange={v => change(has("object_ref") ? "object_ref" : "target",v)}
                empty={link("state","检查对象实例")}/>
              <Picker title={actionKey === "action_ref" ? "修复动作" : "业务动作"} data={actions}
                value={values[actionKey]} error={issue(actionKey)} onChange={v => change(actionKey,v)}
                placeholder={name ? undefined : "请先选择对象类型"}
                empty="尚无已登记的动作，请先绑定已发布能力。"/>
              {!!name && !proposal && <details className="tc-disclosure">
                <summary>将已发布能力登记为业务动作</summary>
                <Picker title="已发布能力" data={caps} value={capability} onChange={v => setCapability(String(v))}
                  empty={link("capability","先创建并发布能力")}/>
                {cap && <>
                  <p className="small muted">声明可能影响的字段。执行人和审批人都应能够查看这些字段。</p>
                  <div className="tc-checks">{props.map(prop => <label key={prop.name}>
                    <input type="checkbox" checked={actionFields.includes(prop.name)}
                      onChange={() => setActionFields(toggle(actionFields,prop.name))}/>{prop.name}</label>)}</div>
                  <Btn size="sm" disabled={!actionFields.length} busy={saving === "bind"}
                    onClick={() => void work("bind",async () => {
                      const a = await taskApi.bindAction(wid,cap,actionFields);
                      change(actionKey,a.action_ref); actions.refresh(); setCapability(""); setActionFields([]);
                    })}>登记动作并要求独立审批</Btn></>}
              </details>}
              {action && <div className="tc-impact">
                <strong>预计影响字段</strong><p>{action.affected_fields?.join("、") || "目标对象全部属性"}</p>
                {action.description && <p>{action.description}</p>}
              </div>}
              {params.map(([k,prop]) => <Field key={k} label={k + (prop.required ? "" : "（选填）")} hint={prop.description}>
                <ValueInput prop={prop} label={"动作参数 " + k} value={args[k]} set={value =>
                  change("args", {...args, [k]:value})}/></Field>)}
            </>}
            {notice && <ErrorNote text={notice}/>}
            <div className="btn-row tc-footer">
              <Btn variant="subtle" onClick={close}>返回</Btn>
              <Btn type="submit" busy={saving === "preview"}>{proposal ? "发送建议" : "检查并预览计划"}<ArrowRight size={14}/></Btn>
            </div>
          </fieldset>
        </form>}
      </Card>
    </div>
    <aside className="tc-side"><Card title="执行步骤" sub={t.steps.length + " 步 · 需要确认时自动暂停"}>
      <ol className="tc-plan">{t.steps.map((s,i) => <li key={s.id}><span>{i+1}</span>
        <div><strong>{s.title}</strong><small>{effects[s.effect]}{s.delegable && " · 可交给协作者"}</small></div>
      </li>)}</ol>
      {review && <p className="tc-pass"><Check/> 输入检查通过，尚未执行</p>}
    </Card></aside>
  </div>;
}

