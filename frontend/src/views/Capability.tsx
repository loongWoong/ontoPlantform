import { TaskEntry } from "../tasks/TaskEntry";
import { useEffect, useMemo, useRef, useState } from "react";
import { ArrowRight, Copy, Lightning, PencilSimple, Play, Trash } from "@phosphor-icons/react";
import {
  api, ApiError, type AuditEvent, type Capability, type CapabilityInput,
  type InvokeResult, type ObjectEvidence, type Obj, type Ontology,
} from "../api";
import { useAction, usePlatform } from "../store";
import {
  Area, Btn, Card, Collapsible, Drawer, Empty, ErrorNote, Field, JsonField, KIND_LABEL,
  labelOf, LIFECYCLE_LABEL, Loading, PageHead, Select, TableWrap, Tag,
  TextInput, useLoad,
} from "../ui";
import { StatusBadge } from "../components/StatusBadge";
import { ValueView } from "../components/ValueView";
import { executionStatus, isSuccess, isUnknown } from "../lib/status";
import { contractExampleFor, parseContract } from "../lib/contract";
import { newIdempotencyKey } from "../lib/idempotency";
import { formatLocal } from "../lib/time";
import { valuePreview } from "../lib/value";
import { auditActionLabel } from "../lib/auditLabels";
import {
  buildArgumentPayload, emptyInputDraft, INPUT_TYPE_LABEL, INPUT_TYPES,
  inputToDraft, parseInputDrafts, type InputDraft,
} from "../lib/capabilityInputs";

const HINTS: Record<string, string> = {
  python: "写一段 Python，必须定义 def execute(ctx)。ctx 提供：object() 目标对象、args 参数、get(ref)、find(类型, **过滤)、related(ref, 关系, 方向)、set(引用, 属性, 值)、link/unlink。return 的内容就是执行结果。",
  workflow: "写步骤数组。每步形如 {\"kind\":\"find|related|get|count|set|set_property|invoke\", \"as\":\"别名\", …}：find 要 object_type+filter；related 要 ref+relation+direction；get 要 ref；count 要 list；set_property 要 ref+properties；invoke 要 function+target+args。用 {{target}}、{{args.参数名}}、{{steps.别名}} 引用。别名叫 output 的步骤即最终结果。",
  agent: "写一句业务目标。平台会用「观察 → 行动 → 结论」循环去实现，{target} 与 {args} 会被替换成实际对象与参数。需要先在设置里配好模型（或用演示模式）。",
};

function capabilityTemplates(target: string,
                               onto: Ontology | null | undefined): Record<string, string> {
  const spec = onto?.objects?.[target];
  const fields = Object.entries(spec?.properties || {});
  const numeric = fields.find(([, property]) =>
    property.type === "number" || property.type === "integer");
  const text = fields.find(([, property]) => property.type === "string");
  const relation = Object.entries(onto?.relations || {})
    .find(([, item]) => item.source === target);
  let python;
  if (target && spec && numeric) {
    python = `def execute(ctx):
    obj = ctx.object()
    field = "${numeric[0]}"
    current = obj.get(field) or 0
    ctx.set(obj.ref, field, current + ctx.args.get("amount", 0))
    return {field: current + ctx.args.get("amount", 0)}`;
  } else if (target && spec && text) {
    python = `def execute(ctx):
    obj = ctx.object()
    field = "${text[0]}"
    return {"ref": obj.ref, field: obj.get(field)}`;
  } else {
    python = `def execute(ctx):
    obj = ctx.object()
    return {"ref": obj.ref}`;
  }
  const workflow = relation
    ? `[
  {"kind": "related", "ref": "{{target}}", "relation": "${relation[0]}", "direction": "out", "as": "related"},
  {"kind": "count", "list": "{{steps.related}}", "as": "total"},
  {"kind": "set", "name": "report", "value": "共 {{steps.total}} 条关联记录", "as": "output"}
]`
    : `[
  {"kind": "get", "ref": "{{target}}", "as": "target"},
  {"kind": "set", "name": "report", "value": "已读取目标对象", "as": "output"}
]`;
  return {
    python,
    workflow,
    agent: "检查目标对象当前状态，发现问题给出处置建议。",
  };
}

function capabilityContractField(target: string,
                                 onto: Ontology | null | undefined) {
  const fields = Object.entries(onto?.objects?.[target]?.properties || {});
  const numeric = fields.find(([, property]) =>
    property.type === "number" || property.type === "integer");
  if (numeric) return { property: numeric[0], numeric: true };
  const text = fields.find(([, property]) => property.type === "string");
  return text ? { property: text[0], numeric: false } : null;
}

/** 参数契约：名称/类型之外，还能配置必填、枚举、范围与对象引用类型。 */
function CapabilityInputEditor({ value, onChange, objectTypes }: {
  value: InputDraft[]; onChange: (rows: InputDraft[]) => void; objectTypes: string[];
}) {
  const patch = (index: number, changes: Partial<InputDraft>) =>
    onChange(value.map((row, i) => i === index ? { ...row, ...changes } : row));
  const changeType = (index: number, type: string) => patch(index, {
    type, enumText: "", minimum: "", maximum: "",
    objectType: type === "object_ref" ? value[index].objectType : "",
  });
  return <div className="input-defs">
    {value.map((row, index) => <div className="input-def" key={index}>
      <div className="input-def-row">
        <TextInput aria-label={`参数名 ${index + 1}`} value={row.name}
                   placeholder="参数名，如 amount"
                   onChange={e => patch(index, { name: e.target.value })} />
        <Select aria-label={`参数类型 ${index + 1}`} value={row.type}
                onChange={e => changeType(index, e.target.value)}>
          {INPUT_TYPES.map(type => <option key={type} value={type}>
            {INPUT_TYPE_LABEL[type]}（{type}）
          </option>)}
        </Select>
        <label className="flow-label">
          <input type="checkbox" aria-label={`参数 ${index + 1} 必填`}
                 checked={row.required}
                 onChange={e => patch(index, { required: e.target.checked })} />
          必填
        </label>
        <Btn size="sm" variant="subtle" type="button"
             aria-label={`移除参数 ${index + 1}`}
             onClick={() => onChange(value.filter((_, i) => i !== index))}>
          移除
        </Btn>
      </div>
      <TextInput aria-label={`参数说明 ${index + 1}`} value={row.description}
                 placeholder="业务说明（可选）"
                 onChange={e => patch(index, { description: e.target.value })} />
      <div className="input-def-constraints">
        {row.type === "object_ref" && <Field label="引用对象类型"
          hint="留空表示必须引用当前作用对象类型">
          <Select aria-label={`参数 ${index + 1} 引用对象类型`}
                  value={row.objectType}
                  onChange={e => patch(index, { objectType: e.target.value })}>
            <option value="">跟随当前作用对象</option>
            {objectTypes.map(type => <option key={type} value={type}>{type}</option>)}
          </Select>
        </Field>}
        {row.type !== "boolean" && <Field label="枚举值（可选）"
          hint='JSON 数组，例如 ["free","congested"]；留空不限制'>
          <TextInput aria-label={`参数 ${index + 1} 枚举值`} value={row.enumText}
                     placeholder='["free","congested"]'
                     onChange={e => patch(index, { enumText: e.target.value })} />
        </Field>}
        {(row.type === "number" || row.type === "integer" || row.type === "date")
          && <Field label="最小值（可选）">
            <TextInput aria-label={`参数 ${index + 1} 最小值`} value={row.minimum}
                       type={row.type === "date" ? "date" : "number"}
                       step={row.type === "integer" ? 1 : undefined}
                       onChange={e => patch(index, { minimum: e.target.value })} />
          </Field>}
        {(row.type === "number" || row.type === "integer" || row.type === "date")
          && <Field label="最大值（可选）">
            <TextInput aria-label={`参数 ${index + 1} 最大值`} value={row.maximum}
                       type={row.type === "date" ? "date" : "number"}
                       step={row.type === "integer" ? 1 : undefined}
                       onChange={e => patch(index, { maximum: e.target.value })} />
          </Field>}
      </div>
    </div>)}
    <Btn size="sm" variant="subtle" type="button"
         onClick={() => onChange([...value, emptyInputDraft()])}>添加参数</Btn>
  </div>;
}

export function CapabilityView() {
  const { wid, toast, confirm, go, params, refreshRuntime } = usePlatform();
  const [runTarget, setRunTarget] = useState<Capability | null>(null);
  const [editing, setEditing] = useState<Capability | null>(null);
  const [cloning, setCloning] = useState<Capability | null>(null);
  const [filter, setFilter] = useState<"all" | "published" | "draft">("all");
  const load = useLoad(() => (wid ? api.capabilities(wid) : Promise.resolve([] as Capability[])), [wid]);
  const caps = load.data || [];
  const shown = useMemo(
    () => caps.filter(c => (!params.type || c.target_type === params.type) && (filter === "all" || c.lifecycle === filter)),
    [caps, filter, params.type],
  );

  const { run: publish, running: publishing } = useAction(async (c: Capability) => {
    if (!wid) return;
    await api.publishCapability(wid, c.id);
    toast(`能力「${c.name}」已发布，业务人员现在可以执行它了`, "ok");
    load.reload();
    void refreshRuntime();
  }, [wid, refreshRuntime]);

  const { run: remove, running: removing } = useAction(async (c: Capability) => {
    if (!wid) return;
    const result = await api.deleteCapability(wid, c.id);
    const detached = result.detached_from?.length
      ? `，并从 ${result.detached_from.join("、")} 应用中移除` : "";
    toast(`能力「${c.name}」已删除${detached}`, "ok");
    load.reload();
    void refreshRuntime();
  }, [wid, refreshRuntime]);

  return (
    <>
      <PageHead
        kicker="Capabilities"
        title="能力"
        desc="能力是业务动作的唯一入口：发布后成为可执行动作，每次执行都留痕，并且只能通过它改变世界。"
        meta={<>
          <span>能力 <b>{caps.length}</b></span>
          <span>已发布 <b>{caps.filter(c => c.lifecycle === "published").length}</b></span>
          <span>对象类型 <b>{new Set(caps.map(c => c.target_type)).size}</b></span>
        </>}
        actions={<>
          <TaskEntry choices={["execute_action","diagnose_repair"]} type={params.type} objectRef={params.ref}/>
          <Btn variant="subtle" onClick={load.reload} busy={load.loading}>刷新</Btn>
          <Btn variant="subtle" onClick={() => go("state", params.ref?{ref:params.ref}:params.type?{type:params.type}:{})}>看对象实例 <ArrowRight size={14} /></Btn>
        </>}
      />

      {params.ref && <p className="flow-context">当前操作对象 <strong>{params.ref}</strong> 选择已发布能力后核对输入，再确认执行。</p>}
      {load.loading && <Loading />}

      <div className="layout main-panel">
        <div>
          <Card title="能力清单" sub="按作用对象执行；未发布的能力不会出现在运行时。"
                aside={
                  <div className="subtabs compact" role="tablist" tabIndex={0} aria-label="按状态筛选">
                    {([["all", "全部"], ["published", "已发布"], ["draft", "草稿"]] as [typeof filter, string][]).map(([k, l]) => (
                      <button key={k} type="button" role="tab" aria-selected={filter === k}
                              onClick={() => setFilter(k)}>{l}</button>
                    ))}
                  </div>
                }>
            {!caps.length && (
              <Empty title="还没有能力" hint="在右侧描述它该做什么；先选择作用对象，再声明输入契约和执行方式。"
                     action={<Btn size="sm" variant="subtle" onClick={() => go("ontology")}>先确认对象类型</Btn>} />
            )}
            {!!caps.length && !shown.length && <Empty title="这个状态下没有能力" hint="切换筛选，或新建一个。" />}
            {!!shown.length && (
              <TableWrap>
                <table>
                  <thead><tr><th>能力</th><th>作用对象</th><th>实现</th><th>状态</th><th>操作</th></tr></thead>
                  <tbody>
                    {shown.map(c => (
                      <tr key={c.id}>
                        <td className="wrap">
                          <b>{c.name}</b>
                          <div className="muted mono small capability-key">{c.target_type}.{c.key}</div>
                          {c.description && <div className="muted small">{c.description}</div>}
                        </td>
                        <td className="nowrap">{c.target_type}</td>
                        <td className="nowrap"><Tag kind="plain">{labelOf(KIND_LABEL, String(c.implementation?.kind || ""))}</Tag></td>
                        <td className="nowrap">
                          <Tag kind={c.lifecycle === "published" ? "ok" : "warn"}>{LIFECYCLE_LABEL[c.lifecycle]}</Tag>
                          {c.risk === "high" && <Tag kind="warn">高风险</Tag>}
                        </td>
                        <td className="nowrap">
                          <div className="pill-row">
                            {c.lifecycle !== "published" && (
                              <Btn size="sm" busy={publishing}
                                   onClick={() => confirm({
                                     title: `发布能力「${c.name}」？`,
                                     confirmText: "发布",
                                     body: <p className="muted">发布后它会挂到「{c.target_type}」上，业务人员和 AI 都能立即执行；执行会真实改变业务状态。</p>,
                                     run: async () => { await publish(c); },
                                   })}>发布</Btn>
                            )}
                            {c.lifecycle !== "published" && (
                              <Btn size="sm" variant="subtle"
                                   aria-label={`编辑能力 ${c.name}`}
                                   title="只有草稿能改；已发布请用「克隆为草稿」演进"
                                   onClick={() => setEditing(c)}>
                                <PencilSimple size={12} /> 编辑
                              </Btn>
                            )}
                            {c.lifecycle === "published" && (
                              <Btn size="sm" variant="tint" onClick={() => setRunTarget(c)}>
                                <Play size={12} weight="fill" /> 执行
                              </Btn>
                            )}
                            {c.lifecycle==="published" && <Btn size="sm" variant="subtle"
                              onClick={()=>go("application",{tab:"caps",type:c.target_type,cap:c.id})}>挂载到应用</Btn>}
                            <Btn size="sm" variant="subtle"
                                 aria-label={`克隆为草稿：${c.name}`}
                                 title="复制一份定义成新草稿，原能力保持不变"
                                 onClick={() => setCloning(c)}>
                              <Copy size={12} /> 克隆为草稿
                            </Btn>
                            <Btn size="sm" variant="subtle" disabled={removing}
                                 aria-label={`删除能力 ${c.name}`}
                                 onClick={() => confirm({
                                   title: `删除能力「${c.name}」？`,
                                   danger: true,
                                   confirmText: "确认删除",
                                   body: (
                                     <p className="muted">
                                       {c.lifecycle === "published"
                                         ? "该能力已发布：删除会把它从运行时契约中移除、从所有应用中解绑，并切出一个新的发布版本。历史执行记录与审计会保留。"
                                         : "草稿能力将直接从设计态删除；历史执行记录与审计会保留。"}
                                     </p>
                                   ),
                                   run: async () => { await remove(c); },
                                 })}>
                              <Trash size={12} /> 删除
                            </Btn>
                          </div>
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </TableWrap>
            )}
          </Card>

          <Card title="怎么用好能力" sub="先定义、再发布、再执行；执行结果里能看到到底改了什么。">
            <ul className="doc-list">
              <li><b>脚本</b>：一段 Python，适合精确计算与多属性联动。</li>
              <li><b>编排</b>：把「查一遍 → 算一下 → 改一处」串成步骤，不用写代码。</li>
              <li><b>智能目标</b>：只写一句业务目标，交给模型规划（需要模型服务或演示模式）。</li>
            </ul>
            <Collapsible label="编排步骤的字段说明">
              <p className="muted">{HINTS.workflow}</p>
            </Collapsible>
            <Collapsible label="为什么能力是唯一入口">
              <p>直接改对象会绕过校验、权限与事件记录。能力把「一次业务动作」封装成可审计、可回放的单元，平台才能回答「谁在什么时候改变了什么」。</p>
            </Collapsible>
          </Card>
        </div>

        <CreateCapability onDone={load.reload} />
      </div>

      {runTarget && <RunDrawer cap={runTarget} onClose={() => setRunTarget(null)} />}
      {editing && wid && (
        <EditCapability cap={editing} onClose={() => setEditing(null)}
                        onSaved={() => { setEditing(null); load.reload(); }} />
      )}
      {cloning && wid && (
        <CloneCapability cap={cloning} onClose={() => setCloning(null)}
                         onSaved={() => { setCloning(null); load.reload(); }} />
      )}
    </>
  );
}

/** 从能力里取出某一种实现方式的编辑文本（切换实现方式时不会串内容）。 */
function implText(impl: Capability["implementation"] | undefined, kind: string): string {
  const i: Capability["implementation"] = impl || { kind: "python" };
  if (kind === "workflow") return JSON.stringify(i.steps ?? [], null, 2);
  if (kind === "agent") return String(i.goal ?? "");
  return String(i.source ?? "");
}

/** 草稿能力编辑：只改定义，不发布、不碰运行时。 */
function EditCapability({ cap, onClose, onSaved }: {
  cap: Capability; onClose: () => void; onSaved: () => void;
}) {
  const { wid, toast, objectTypes } = usePlatform();
  const onto = useLoad(
    () => wid ? api.ontology(wid) : Promise.resolve(null as Ontology | null),
    [wid]);
  const implKind = String(cap.implementation?.kind || "python");
  const [name, setName] = useState(cap.name);
  const [key, setKey] = useState(cap.key);
  const [target, setTarget] = useState(cap.target_type);
  const templates = useMemo(() => capabilityTemplates(target, onto.data),
    [target, onto.data]);
  const contractExample = useMemo(() => {
    const example = capabilityContractField(target, onto.data);
    return contractExampleFor(example?.property, example?.numeric);
  }, [target, onto.data]);
  const [desc, setDesc] = useState(cap.description || "");
  const [inputs, setInputs] = useState<InputDraft[]>(() =>
    (cap.inputs || []).map(inputToDraft));
  const [risk, setRisk] = useState<"normal" | "high">(
    cap.risk === "high" ? "high" : "normal");
  const [kind, setKind] = useState(implKind);
  // 三种实现方式各留一份编辑文本：切换实现方式再切回来，刚才写的还在。
  const [texts, setTexts] = useState<Record<string, string>>(() => ({
    python: implText(cap.implementation, "python"),
    workflow: implText(cap.implementation, "workflow"),
    agent: implText(cap.implementation, "agent"),
  }));
  const [contract, setContract] = useState(() =>
    cap.contract && Object.keys(cap.contract).length ? JSON.stringify(cap.contract, null, 2) : "");
  const [error, setError] = useState<string | null>(null);
  const impl = texts[kind] ?? "";
  const setImpl = (v: string) => setTexts(t => ({ ...t, [kind]: v }));

  const nextKey = key.trim();
  const functionChanged = nextKey !== cap.key || target !== cap.target_type;

  const { run, running } = useAction(async () => {
    if (!wid) return;
    setError(null);
    if (!name.trim() || !nextKey || !target) { setError("业务名称、标识、作用对象都要填"); return; }
    if (!/^[A-Za-z0-9_]+$/.test(nextKey)) { setError("标识只能是字母、数字、下划线"); return; }
    const parsedInputs = parseInputDrafts(inputs);
    if (parsedInputs.error) { setError(parsedInputs.error); return; }
    let implementation: Record<string, unknown>;
    if (kind === "workflow") {
      let steps: unknown;
      try { steps = JSON.parse(impl || "[]"); }
      catch (e) { setError(`编排步骤不是合法 JSON：${(e as Error).message}`); return; }
      if (!Array.isArray(steps)) { setError("编排步骤要是一个数组"); return; }
      implementation = { kind, steps };
    } else if (kind === "agent") {
      if (!impl.trim()) { setError("智能目标不能为空：补一句它要完成什么"); return; }
      implementation = { kind, goal: impl.trim() };
    } else {
      if (!impl.trim()) { setError("脚本实现不能为空"); return; }
      implementation = { kind, source: impl };
    }
    const parsed = parseContract(contract);
    if (parsed.error) { setError(parsed.error); return; }
    try {
      await api.updateCapability(wid, cap.id, {
        key: nextKey,
        name: name.trim(),
        target_type: target,
        description: desc.trim(),
        inputs: parsedInputs.inputs || [],
        implementation,
        contract: parsed.value || {},
        risk,
      });
      toast(`能力「${name.trim()}」已更新；它还是草稿，发布后才会生效`, "ok");
      onSaved();
    } catch (e) {
      // 后端拒绝（标识冲突 / 契约不合法 / 目标对象不存在等）要看得到、能改完再存
      setError((e as ApiError).message);
      throw e;
    }
  }, [wid, cap.id, nextKey, name, target, desc, inputs, risk, kind, impl, contract]);

  return (
    <Drawer title={`编辑能力 · ${cap.name}`} sub="只改草稿定义：保存后仍是草稿，发布才会进入运行时。"
            onClose={onClose} wide
            footer={<div className="btn-row flat">
              <Btn busy={running} onClick={() => void run()}>保存更正</Btn>
              <Btn variant="subtle" disabled={running} onClick={onClose}>取消</Btn>
            </div>}>
      {error && <ErrorNote text={`保存被拒绝：${error}`} />}
      <Field label="业务名称" hint="业务人员看到的名字。">
        <TextInput value={name} onChange={e => setName(e.target.value)} disabled={running} />
      </Field>
      <Field label="标识" hint="内部引用用的英文短词；函数名是「作用对象.标识」。">
        <TextInput value={key} onChange={e => setKey(e.target.value)} disabled={running} />
      </Field>
      <Field label="作用对象" hint="可执行能力挂在对象类型上；换对象等于换一个函数名。">
        <Select value={target} onChange={e => setTarget(e.target.value)} disabled={running}>
          {!objectTypes.includes(target) && <option value={target}>{target}（当前值）</option>}
          {objectTypes.map(t => <option key={t} value={t}>{t}</option>)}
        </Select>
      </Field>
      {functionChanged && (
        <p className="muted small">
          函数名会从「{cap.target_type}.{cap.key}」变成「{target}.{nextKey || "…"}」；
          发布后调用方与运行时动作面板都按新名字来，旧的函数名不再存在（旧版本发布记录仍保留）。
        </p>
      )}
      <Field label="一句话说明">
        <TextInput value={desc} placeholder="说明动作的结果和影响" onChange={e => setDesc(e.target.value)} disabled={running} />
      </Field>
      <Field label="参数" top hint="执行时会按这里生成输入表单；必填项未填写时不能提交。">
        <CapabilityInputEditor value={inputs} onChange={setInputs} objectTypes={objectTypes}/>
      </Field>
      <Field label="风险级别" hint="高风险动作需要在确认执行对象、参数和影响后，再确认一次。">
        <Select aria-label="风险级别" value={risk} onChange={e => setRisk(e.target.value as "normal" | "high")}>
          <option value="normal">普通</option>
          <option value="high">高风险（二次确认）</option>
        </Select>
      </Field>
      <Field label="怎么实现">
        <Select value={kind} onChange={e => setKind(e.target.value)} disabled={running}>
          <option value="python">脚本（Python）</option>
          <option value="workflow">编排（步骤）</option>
          <option value="agent">智能目标</option>
        </Select>
      </Field>
      {kind === "workflow" ? (
        <JsonField label="编排步骤" value={impl} onChange={setImpl} rows={12} required hint={HINTS.workflow} />
      ) : (
        <Field label={kind === "agent" ? "智能目标" : "脚本实现"} top hint={HINTS[kind]}>
          <Area className="code" rows={kind === "agent" ? 3 : 12} value={impl}
                aria-label={kind === "agent" ? "智能目标" : "脚本实现"}
                onChange={e => setImpl(e.target.value)} disabled={running} />
        </Field>
      )}
      <JsonField label="执行契约（可选）" value={contract} onChange={setContract} rows={6}
                 hint='描述执行前后的世界状态，不是参数 JSON Schema。顶层键：preconditions / postconditions / effects / idempotent / compensate；留空表示不声明。' />
      <div className="btn-row">
        <Btn size="sm" variant="subtle" type="button" onClick={() => setImpl(templates[kind] || "")}>填入示例</Btn>
        <Btn size="sm" variant="subtle" type="button" onClick={() => setContract(contractExample)}>填入契约示例</Btn>
      </div>
    </Drawer>
  );
}

/** 克隆为草稿：复制定义，不复制发布状态；旧能力保持发布，不受影响。 */
function CloneCapability({ cap, onClose, onSaved }: {
  cap: Capability; onClose: () => void; onSaved: () => void;
}) {
  const { wid, toast } = usePlatform();
  const [key, setKey] = useState(`${cap.key}_v2`);
  const [name, setName] = useState(`${cap.name} 副本`);
  const [error, setError] = useState<string | null>(null);
  const { run, running } = useAction(async () => {
    if (!wid) return;
    setError(null);
    const nextKey = key.trim();
    if (!nextKey) { setError("新标识不能为空"); return; }
    if (!/^[A-Za-z0-9_]+$/.test(nextKey)) { setError("标识只能是字母、数字、下划线"); return; }
    try {
      const created = await api.cloneCapability(wid, cap.id, { key: nextKey, name: name.trim() || `${cap.name} 副本` });
      toast(`已克隆为草稿「${created.name}」（${created.target_type}.${created.key}）：它还没发布，发布后旧能力仍然保留`, "ok");
      onSaved();
    } catch (e) {
      setError((e as ApiError).message);
      throw e;
    }
  }, [wid, cap, key, name]);

  return (
    <Drawer title={`克隆为草稿 · ${cap.name}`} sub="复制一份定义成新草稿；原能力与运行时都不受影响。"
            onClose={onClose}
            footer={<div className="btn-row flat">
              <Btn busy={running} onClick={() => void run()}>克隆为草稿</Btn>
              <Btn variant="subtle" disabled={running} onClick={onClose}>取消</Btn>
            </div>}>
      {error && <ErrorNote text={`克隆没成功：${error}`} />}
      <Field label="新标识" hint="函数名是「作用对象.标识」；默认在原标识后加 _v2。">
        <TextInput value={key} onChange={e => setKey(e.target.value)} disabled={running} />
      </Field>
      <Field label="新名称" hint="业务人员看到的名字；默认加「副本」。">
        <TextInput value={name} onChange={e => setName(e.target.value)} disabled={running} />
      </Field>
      <p className="muted small">
        克隆会复制作用对象、参数、实现与执行契约，但不会复制发布状态：新能力是草稿，
        发布后才会进入运行时；旧能力继续保持已发布，两者可以并存。
      </p>
    </Drawer>
  );
}

function CreateCapability({ onDone }: { onDone: () => void }) {
  const { wid, toast, refreshRuntime, objectTypes } = usePlatform();
  const { params } = usePlatform();
  const onto = useLoad(
    () => wid ? api.ontology(wid) : Promise.resolve(null as Ontology | null),
    [wid]);
  const [key, setKey] = useState("");
  const [name, setName] = useState("");
  const [target, setTarget] = useState(params.type || "");
  const templates = useMemo(() => capabilityTemplates(target, onto.data),
    [target, onto.data]);
  const contractExample = useMemo(() => {
    const example = capabilityContractField(target, onto.data);
    return contractExampleFor(example?.property, example?.numeric);
  }, [target, onto.data]);
  const [desc, setDesc] = useState("");
  const [kind, setKind] = useState("python");
  const [impl, setImpl] = useState("");
  const [contract, setContract] = useState("");
  const [inputs, setInputs] = useState<InputDraft[]>(() => [
    { ...emptyInputDraft("number"), name: "amount" },
  ]);
  const [risk, setRisk] = useState<"normal" | "high">("normal");
  const [open, setOpen] = useState(params.create === "1");

  const { run, running } = useAction(async () => {
    if (!wid) return;
    if (!key.trim() || !name.trim() || !target) { toast("标识、名称、作用对象都要填", "err"); return; }
    if (!impl.trim()) { toast("请填写实现内容", "err"); return; }
    const parsedInputs = parseInputDrafts(inputs);
    if (parsedInputs.error) { toast(parsedInputs.error, "err"); return; }
    let implementation: Record<string, unknown> = { kind };
    if (kind === "workflow") {
      try { implementation = { kind, steps: JSON.parse(impl) }; }
      catch { toast("编排步骤不是合法 JSON", "err"); return; }
    } else if (kind === "agent") {
      implementation = { kind, goal: impl.trim() };
    } else {
      implementation = { kind, source: impl };
    }
    let contractValue: Record<string, unknown> | undefined;
    if (contract.trim()) {
      const parsed = parseContract(contract);
      if (parsed.error) { toast(parsed.error, "err"); return; }
      contractValue = parsed.value;
    }
    await api.createCapability(wid, {
      key: key.trim(), name: name.trim(), target_type: target, description: desc.trim(),
      inputs: parsedInputs.inputs || [],
      implementation,
      risk,
      ...(contractValue ? { contract: contractValue } : {}),
    });
    toast(`能力「${name.trim()}」已创建草稿，发布后可执行`, "ok");
    setKey(""); setName(""); setDesc(""); setImpl(""); setContract("");
    setInputs([{ ...emptyInputDraft("number"), name: "amount" }]);
    setRisk("normal");
    void refreshRuntime();
    setOpen(false);
    onDone();
  }, [wid, key, name, target, desc, kind, impl, contract, inputs, risk, refreshRuntime]);

  return (
    <Card title="新建能力" sub="发布后才会进入运行时。" tight
          aside={<Btn size="sm" variant="subtle" onClick={() => setOpen(o => !o)}>{open ? "收起" : "打开表单"}</Btn>}>
      {!open && (
        <div className="aside-body">
          <p className="muted small">点右上角打开表单。能力由业务名称、作用对象、参数契约与实现组成。</p>
        </div>
      )}
      {open && (
        <div className="aside-body">
          <form className="panel-form" onSubmit={e => { e.preventDefault(); void run(); }}>
            <Field label="业务名称" hint="业务人员看到的名字，例如「更新对象状态」。">
              <TextInput value={name} placeholder="更新对象状态" onChange={e => setName(e.target.value)} />
            </Field>
            <Field label="标识" hint="英文短词，用于内部引用，例如 update_status。">
              <TextInput value={key} placeholder="update_status" onChange={e => setKey(e.target.value)} />
            </Field>
            <Field label="作用对象">
              <Select value={target} onChange={e => setTarget(e.target.value)}>
                <option value="">选择对象类型</option>
                {objectTypes.map(t => <option key={t} value={t}>{t}</option>)}
              </Select>
            </Field>
            <Field label="一句话说明"><TextInput value={desc} placeholder="说明动作的结果和影响" onChange={e => setDesc(e.target.value)} /></Field>
            <Field label="参数" top hint="执行时会按这里生成输入表单；必填项未填写时不能提交。">
              <CapabilityInputEditor value={inputs} onChange={setInputs} objectTypes={objectTypes}/>
            </Field>
            <Field label="风险级别" hint="高风险动作需要在确认执行对象、参数和影响后，再确认一次。">
              <Select aria-label="风险级别" value={risk}
                      onChange={e => setRisk(e.target.value as "normal" | "high")}>
                <option value="normal">普通</option>
                <option value="high">高风险（二次确认）</option>
              </Select>
            </Field>
            <Field label="怎么实现">
              <Select value={kind} onChange={e => { setKind(e.target.value); setImpl(templates[e.target.value] || ""); }}>
                <option value="python">脚本（Python）</option>
                <option value="workflow">编排（步骤）</option>
                <option value="agent">智能目标</option>
              </Select>
            </Field>
            <JsonField label="实现内容" value={impl} onChange={setImpl} rows={kind === "agent" ? 3 : 10}
                       hint={HINTS[kind]} />
            <JsonField label="执行契约（可选）" value={contract} onChange={setContract} rows={6}
                       hint='描述执行前后世界状态，不是参数 JSON Schema。顶层键：preconditions / postconditions / effects / idempotent / compensate。' />
            <div className="btn-row">
              <Btn type="submit" busy={running}><Lightning size={14} /> 创建能力</Btn>
              <Btn variant="subtle" type="button" onClick={() => setImpl(templates[kind] || "")}>填入示例</Btn>
              <Btn variant="subtle" type="button" onClick={() => setContract(contractExample)}>填入契约示例</Btn>
            </div>
          </form>
        </div>
      )}
    </Card>
  );
}

/** 对象引用参数：给出现有对象候选，也允许手工填写 Type/id 以支持尚未加载的引用。 */
function ObjectReferenceField({ input, fallbackType, value, onChange }: {
  input: CapabilityInput; fallbackType: string; value: string;
  onChange: (value: string) => void;
}) {
  const { wid } = usePlatform();
  const objectType = input.object_type || fallbackType;
  const candidates = useLoad(
    () => wid && objectType ? api.find(wid, objectType, {}) : Promise.resolve([] as Obj[]),
    [wid, objectType]);
  const listId = `cap-ref-${input.name}`;
  return <>
    <TextInput aria-label={`参数 ${input.name}`} list={listId} value={value}
               placeholder={`${objectType}/对象标识`}
               onChange={e => onChange(e.target.value)} />
    <datalist id={listId}>
      {(candidates.data || []).map(o => <option key={`${o.type}/${o.id}`} value={`${o.type}/${o.id}`}/>)}
    </datalist>
    <span className="field-hint">
      {candidates.loading ? "正在读取候选对象…" :
        candidates.error ? "候选读取失败，仍可手填对象引用" :
          `候选 ${(candidates.data || []).length} 个 · ${objectType}`}
    </span>
  </>;
}

function actionImpactText(cap: Capability): string {
  const contract = cap.contract || {};
  const pre = Array.isArray(contract.preconditions) && contract.preconditions.length
    ? JSON.stringify(contract.preconditions)
    : "未声明（服务端仍会校验权限、目标和参数）";
  const effects = Array.isArray(contract.effects) && contract.effects.length
    ? contract.effects.join("、")
    : "未声明预期影响范围";
  return `前置条件：${pre}\n预期影响：${effects}`;
}

function buildActionConfirmation(cap: Capability, ref: string,
                                 payload: Record<string, unknown>, second = false): string {
  const lines = [
    second ? `高风险动作二次确认 · ${cap.name}` : `确认执行「${cap.name}」`,
    `风险级别：${cap.risk === "high" ? "高风险" : "普通"}`,
    `执行对象：${ref}`,
    `参数：${JSON.stringify(payload)}`,
    actionImpactText(cap),
    "执行后将重新读取对象并验证规则。",
  ];
  if (second) lines.push("这是第二次确认；选择取消不会发送执行请求。");
  return lines.join("\n");
}

type RelatedGroup = { relation: string; direction: "in" | "out"; items: string[] };

/** Re-read every relation bound to the target type, through the authorized gateway. */
async function loadRelatedObjects(wid: string, ref: string): Promise<RelatedGroup[]> {
  const ontology = await api.runtime(wid);
  const objectType = ref.split("/")[0];
  const edges = (ontology.relations || []).flatMap(relation => [
    ...(relation.source === objectType
      ? [{ relation: relation.name, direction: "out" as const }] : []),
    ...(relation.target === objectType
      ? [{ relation: relation.name, direction: "in" as const }] : []),
  ]);
  return Promise.all(edges.map(async edge => ({
    ...edge,
    items: await api.related(wid, ref, edge.relation, edge.direction),
  })));
}

/** 执行抽屉：一次用户动作一个幂等键；未知结果只允许人工查证，不提供重试。 */
function RunDrawer({ cap, onClose }: { cap: Capability; onClose: () => void }) {
  const { wid, toast, params, go, refreshRuntime } = usePlatform();
  const [type, setType] = useState(cap.target_type);
  const [ref, setRef] = useState(params.ref?.startsWith(cap.target_type+"/") ? params.ref : "");
  const [args, setArgs] = useState<Record<string, string>>({});
  const [result, setResult] = useState<InvokeResult | null>(null);
  const [evidence, setEvidence] = useState("");
  const before = useRef<ObjectEvidence | null>(null);
  const relatedBefore = useRef<RelatedGroup[] | null>(null);
  const [after, setAfter] = useState<ObjectEvidence | null>(null);
  const [related, setRelated] = useState<RelatedGroup[] | null>(null);
  const [verificationError, setVerificationError] = useState("");
  const [transportError, setTransportError] = useState<string | null>(null);
  const [formError, setFormError] = useState("");
  const [auditRows, setAuditRows] = useState<AuditEvent[]>([]);
  const [auditError, setAuditError] = useState("");
  const [auditLoading, setAuditLoading] = useState(false);
  const keyRef = useRef(newIdempotencyKey());

  const candidates = useLoad(
    () => (wid && type ? api.find(wid, type, {}).catch(() => [] as Obj[]) : Promise.resolve([] as Obj[])),
    [wid, type],
  );
  useEffect(() => {
    if (!ref && candidates.data?.length) setRef(`${candidates.data[0].type}/${candidates.data[0].id}`);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [candidates.data]);

  // 参数一旦改动就是新的用户动作：清掉上次超时的提示，让下一次执行生成新键。
  useEffect(() => { setTransportError(null); setFormError(""); }, [ref, args]);
  useEffect(() => {
    if (!wid || !result?.execution_id || !isSuccess(executionStatus(result))) {
      setAuditRows([]);
      setAuditError("");
      setAuditLoading(false);
      return;
    }
    let alive = true;
    setAuditLoading(true);
    setAuditError("");
    api.audit(wid, 100).then(rows => {
      if (!alive) return;
      setAuditRows(rows.filter(entry =>
        String(entry.detail?.execution_id ?? "") === result.execution_id));
    }).catch(e => {
      if (alive) setAuditError((e as Error).message || String(e));
    }).finally(() => {
      if (alive) setAuditLoading(false);
    });
    return () => { alive = false; };
  }, [wid, result?.execution_id, result?.status]);

  const typed = useMemo(() => cap.inputs || [], [cap.inputs]);
  const { run, running } = useAction(async (reuseKey = false) => {
    if (!wid) return;
    const prepared = buildArgumentPayload(typed, args);
    if (prepared.error) { setFormError(prepared.error); return; }
    const payload = prepared.payload;
    setFormError("");
    // 超时/断网后重试必须复用同一个键；新的用户动作才生成新键。
    if (!reuseKey) {
      if (!ref.startsWith(cap.target_type + "/") || !ref.split("/")[1]) {
        setFormError("请选择当前类型的目标对象");
        return;
      }
      const [snapshot, beforeRelated] = await Promise.all([
        api.objectEvidence(wid, ref), loadRelatedObjects(wid, ref),
      ]);
      if (!snapshot) { setFormError("目标对象不存在或无权读取"); return; }
      if (snapshot.object.read_only === true) {
        setFormError("目标对象来自外部只读数据源，缺少合法写入能力，不能执行业务动作");
        return;
      }
      if (!window.confirm(buildActionConfirmation(cap, ref, payload))) return;
      if (cap.risk === "high"
          && !window.confirm(buildActionConfirmation(cap, ref, payload, true))) return;
      before.current = snapshot;
      relatedBefore.current = beforeRelated;
      keyRef.current = newIdempotencyKey();
      setAfter(null);
      setRelated(null);
      setVerificationError("");
      setResult(null);
    }
    try {
      const r = await api.invoke(wid, {
        function: `${cap.target_type}.${cap.key}`,
        target: ref || null,
        args: payload,
        idempotency_key: keyRef.current,
      });
      setResult(r);
      setTransportError(null);
      const st = executionStatus(r);
      if (isSuccess(st)) toast("执行成功；状态变更与校验记录已写入", "ok");
      else if (isUnknown(st)) toast("结果未知：请求可能已经生效，已停止自动重试；请查证后关闭", "warn");
      else if (st === "contract_failed") toast("契约未通过：运行时返回了结果，但后置条件不成立，按失败处理", "err");
      else toast(`执行${st === "failed" ? "失败" : "未成功"}：${r.error || "没有返回错误详情"}`, "err");
      candidates.reload();
      if (isSuccess(st)) {
        // Readback errors must never retry an already successful mutation.
        try {
          const current = await api.objectEvidence(wid,ref);
          if (!current) throw new Error("目标不存在或已失去读取权限");
          setAfter(current);
          setRelated(await loadRelatedObjects(wid, ref));
          void refreshRuntime();
        } catch (error) {
          setVerificationError("动作已执行，复验未完成 · " + (error as Error).message);
        }
      }
    } catch (e) {
      if (e instanceof ApiError && e.status === 0) {
        setTransportError(e.message);
        // 网络层没有响应时，先按幂等键回查；查到就展示真实记录，避免重复执行。
        try {
          const rec = await api.executionByKey(wid, keyRef.current);
          setResult({
            status: rec.status,
            ok: rec.status === "succeeded",
            execution_id: rec.execution_id,
            error: rec.error ?? rec.last_error ?? null,
            verification: rec.verification,
            started_at: rec.started_at ?? undefined,
            resolution: rec.resolution ?? undefined,
            retryable: rec.status === "unknown",
          });
          setTransportError(null);
          toast("已按幂等键查到这次执行的真实状态", "warn");
        } catch {
          /* 回查也失败时保留原提示，用户可以复用同一个键重试。 */
        }
      } else {
        setTransportError(null);
      }
      throw e;
    }
  }, [wid, cap, ref, args, typed, toast, refreshRuntime]);

  const resolve = useAction(async (outcome: "applied" | "not_applied") => {
    if (!wid || !result?.execution_id) return;
    const note = evidence.trim();
    const res = await api.resolveExecution(wid, result.execution_id, {
      outcome,
      decision: outcome,
      note,
      evidence: note,
      reason: note,
    });
    setResult(prev => prev ? {
      ...prev,
      status: outcome === "applied" ? "resolved_applied" : "resolved_not_applied",
      resolution: res.resolution ?? { outcome, note },
    } : prev);
    toast(
      outcome === "applied"
        ? "已记录查证结论：效果已生效；未知不会被改写成成功"
        : "已记录查证结论：效果未生效；如需重新执行，请作为一个新的用户动作",
      "warn",
    );
  }, [wid, result, evidence]);

  const status = result ? executionStatus(result) : null;
  const unknown = status ? isUnknown(status) : false;

  return (
    <Drawer title={`执行 · ${cap.name}`} sub={`${cap.target_type}.${cap.key}`} onClose={onClose} wide
            footer={<>
              <Btn busy={running} disabled={unknown || candidates.loading}
                   title={unknown ? "结果未知：先查证，随后才能作为一个新的动作执行" : undefined}
                   onClick={() => void run(!!transportError)}>
                {transportError ? "用同一幂等键重试" : "执行"}
              </Btn>
              {unknown && <span className="muted small">未知结果期间不能重新执行</span>}
              <Btn variant="subtle" onClick={onClose}>关闭</Btn>
            </>}>
      <fieldset style={{border:0,padding:0,minWidth:0}} disabled={running || unknown}>
      <Field label="目标对象" hint="从已同步进来的对象里选，也可以直接写引用。">
        <div className="field-inline">
          <Select className="w-md" value={type} onChange={e => { setType(e.target.value); setRef(""); }} aria-label="对象类型">
            <option value={cap.target_type}>{cap.target_type}</option>
          </Select>
          <Select className="w-lg" value={ref} onChange={e => setRef(e.target.value)} aria-label="具体对象">
            {!candidates.data?.length && <option value="">{candidates.loading ? "读取中…" : "没有可选对象，先去同步数据"}</option>}
            {(candidates.data || []).map(o => (
              <option key={`${o.type}/${o.id}`} value={`${o.type}/${o.id}`}>
                {o.type}/{o.id} {valuePreview(o.properties?.name ?? o.properties?.plate ?? "", 40)}
              </option>
            ))}
          </Select>
          <TextInput className="w-md" value={ref} onChange={e => setRef(e.target.value)} aria-label="对象引用" placeholder="Vehicle/V001" />
        </div>
      </Field>

      <div className="flow-section">
        <div className="result-head">
          <strong>执行上下文</strong>
          {cap.risk === "high" && <Tag kind="warn">高风险 · 需二次确认</Tag>}
        </div>
        <span className="mono">{cap.target_type}.{cap.key} → {ref || "未指定实例"}</span>
        {cap.description && <p>{cap.description}</p>}
        {cap.contract && Object.keys(cap.contract).length>0 && <Collapsible label="查看执行契约"><ValueView value={cap.contract}/></Collapsible>}
      </div>
      {typed.length === 0 && <p className="muted">这个能力不需要参数。</p>}
      {typed.map(i => {
        const required = i.required !== false;
        const enumOptions = Array.isArray(i.enum) ? i.enum : [];
        const hint = [
          INPUT_TYPE_LABEL[i.type] || i.type,
          required ? "必填" : "可选",
          i.description || "",
          i.object_type ? `引用 ${i.object_type}` : "",
          i.minimum != null || i.maximum != null
            ? `范围 ${i.minimum ?? "不限"} ~ ${i.maximum ?? "不限"}` : "",
          enumOptions.length ? `枚举 ${enumOptions.length} 项` : "",
        ].filter(Boolean).join(" · ");
        return <Field key={i.name} label={i.name + (required ? " *" : "（可选）")} hint={hint}>
          {enumOptions.length ? (
            <Select aria-label={`参数 ${i.name}`} value={args[i.name] ?? ""}
                    onChange={e => setArgs(a => ({ ...a, [i.name]: e.target.value }))}>
              <option value="">{required ? "请选择" : "未指定"}</option>
              {enumOptions.map((option, index) => <option key={index} value={JSON.stringify(option)}>
                {String(option)}
              </option>)}
            </Select>
          ) : i.type === "boolean" ? (
            <Select aria-label={`参数 ${i.name}`} value={args[i.name] ?? ""}
                    onChange={e => setArgs(a => ({ ...a, [i.name]: e.target.value }))}>
              <option value="">{required ? "请选择" : "未指定"}</option>
              <option value="true">是</option><option value="false">否</option>
            </Select>
          ) : i.type === "object_ref" ? (
            <ObjectReferenceField input={i} fallbackType={cap.target_type}
              value={args[i.name] ?? ""}
              onChange={value => setArgs(a => ({ ...a, [i.name]: value }))}/>
          ) : (
            <TextInput aria-label={`参数 ${i.name}`}
                       type={i.type === "date" ? "date"
                         : i.type === "number" || i.type === "integer" ? "number" : "text"}
                       min={i.type === "number" || i.type === "integer" || i.type === "date"
                         ? i.minimum ?? undefined : undefined}
                       max={i.type === "number" || i.type === "integer" || i.type === "date"
                         ? i.maximum ?? undefined : undefined}
                       step={i.type === "integer" ? "1" : i.type === "number" ? "any" : undefined}
                       value={args[i.name] ?? ""} placeholder={`参数 ${i.name}`}
                       onChange={e => setArgs(a => ({ ...a, [i.name]: e.target.value }))} />
          )}
        </Field>;
      })}

      </fieldset>
      {formError && <ErrorNote text={formError}/>}
      {transportError && (
        <div className="banner warn">
          <b>请求没有拿到响应：{transportError}</b>
          <p className="muted small">这不等于失败，也不等于成功。复用同一个幂等键重试不会重复执行；如果仍没有结论，请到运行页按执行编号查证。</p>
        </div>
      )}

      {result && (
        <>
          <div className="result-head">
            <h3>执行结果</h3>
            <StatusBadge status={status || undefined} />
            {result.idempotent_replay && <Tag kind="plain">幂等回放</Tag>}
            {result.execution_id && <span className="muted mono small">执行编号 {result.execution_id}</span>}
          </div>

          <dl className="kv">
            <div className="kv-pair"><dt>执行状态</dt><dd><StatusBadge status={status || undefined} /></dd></div>
            <div className="kv-pair"><dt>开始时间</dt><dd className="mono">{result.started_at ? formatLocal(result.started_at) : "后端未返回"}</dd></div>
            <div className="kv-pair"><dt>可重试标记</dt><dd>{result.retryable ? "retryable=true（仅表示可人工解析，不自动重试）" : "未标记"}</dd></div>
            <div className="kv-pair"><dt>最后错误</dt><dd className="mono">{result.error || "–"}</dd></div>
            {result.resolution && (
              <div className="kv-pair">
                <dt>人工查证</dt>
                <dd><StatusBadge status={result.resolution.outcome === "applied" ? "resolved_applied" : "resolved_not_applied"} /> {result.resolution.note || ""}</dd>
              </div>
            )}
          </dl>

          {unknown && (
            <div className="banner warn">
              <b>结果未知，已停止自动重试</b>
              <p>请求可能已经改变了业务世界，也可能没有。先到外部系统或对象实例查证，再记录结论；不要直接再执行一次。</p>
              {!result.execution_id && <p className="muted small">后端没有返回执行编号，这里无法写入查证结论；请到运行页执行记录里核对。</p>}
              <Field label="查证说明（可选）" hint="写清楚看了哪里、看到什么，便于审计。">
                <TextInput value={evidence} placeholder="例如：在车辆详情里看到余额已增加 100"
                           onChange={e => setEvidence(e.target.value)} />
              </Field>
              <div className="btn-row">
                <Btn size="sm" busy={resolve.running} disabled={!result.execution_id}
                     onClick={() => void resolve.run("applied")}>查证已生效</Btn>
                <Btn size="sm" variant="subtle" busy={resolve.running} disabled={!result.execution_id}
                     onClick={() => void resolve.run("not_applied")}>查证未生效</Btn>
              </div>
            </div>
          )}

          {status === "contract_failed" && (
            <div className="banner err" role="alert">
              契约未通过：运行时返回了成功结果，但后置条件不成立。这次执行按失败处理，不能对外说状态已按预期改变。
            </div>
          )}

          {verificationError && <ErrorNote text={verificationError}/>}
          {before.current && after && <>
            <ActionComparison before={before.current} after={after}/>
            {related !== null && <RelatedComparison before={relatedBefore.current || []}
              after={related} onOpen={item => go("state", {ref: item})}/>}
          </>}
          {isSuccess(status) && after && <ExecutionAudit entries={auditRows}
            loading={auditLoading} error={auditError}
            onOpen={() => go("settings", {tab: "audit"})}/>}
          {isSuccess(status) && after && <div className="btn-row">
            <Btn size="sm" variant="subtle" onClick={() => go("state", {ref})}>
              查看刷新后的对象详情
            </Btn>
          </div>}
          {result.verification && (
            <>
              <h3 className="h4">契约校验</h3>
              <ValueView value={result.verification} />
            </>
          )}

          {result.output !== undefined && result.output !== null && (
            <>
              <h3 className="h4">返回</h3>
              <ValueView value={result.output} />
            </>
          )}
          {!!result.changes?.length && (
            <>
              <h3 className="h4">改动了什么（{result.changes.length}）</h3>
              <TableWrap auto>
                <table>
                  <thead><tr><th>类型</th><th className="wrap">对象</th><th className="wrap">变化</th></tr></thead>
                  <tbody>
                    {result.changes.map((c, i) => <ChangeRow key={i} c={c} />)}
                  </tbody>
                </table>
              </TableWrap>
            </>
          )}
        </>
      )}
    </Drawer>
  );
}

export function ChangeRow({ c }: { c: Record<string, unknown> }) {
  const kind = String(c.kind || "");
  if (kind === "set_property")
    return <tr><td className="nowrap">属性变更</td><td className="wrap">{String(c.object)}.{String(c.property)}</td>
      <td className="wrap"><ValueView value={c.old} compact /> → <b><ValueView value={c.new} compact /></b></td></tr>;
  if (kind === "link")
    return <tr><td className="nowrap">建立关系</td><td className="wrap" colSpan={2}>
      {String(c.source)} –{String(c.relation)}→ {String(c.target)}</td></tr>;
  if (kind === "create_object")
    return <tr><td className="nowrap">新增对象</td><td className="wrap">{String(c.object)}</td>
      <td className="wrap"><ValueView value={c.properties} compact /></td></tr>;
  return <tr><td className="nowrap">{kind || "变更"}</td><td className="wrap" colSpan={2}><ValueView value={c} compact /></td></tr>;
}

function ActionComparison({before,after}: {before:ObjectEvidence; after:ObjectEvidence}) {
  const a = before.object.properties;
  const b = after.object.properties;
  const changed = Array.from(new Set([...Object.keys(a), ...Object.keys(b)]))
    .filter(key => JSON.stringify(a[key]) !== JSON.stringify(b[key]));
  return <section className="flow-section">
    <strong>对象复验 · {after.object.type}/{after.object.id}</strong>
    {changed.length ? <TableWrap><table>
      <thead><tr><th>属性</th><th>执行前</th><th>执行后</th></tr></thead>
      <tbody>{changed.map(key => <tr key={key}>
        <td>{key}</td><td><ValueView value={a[key]}/></td><td><ValueView value={b[key]}/></td>
      </tr>)}</tbody>
    </table></TableWrap> : <span>回读时未发现可见属性变化</span>}
    <strong>业务规则复验</strong>
    {!after.evaluations.length && <span>没有可复验的已发布规则</span>}
    {after.evaluations.map(item => {
      const old = before.evaluations.find(r => r.ruleId === item.ruleId && r.version === item.version);
      return <div key={item.ruleId}>{item.condition} · {old?.status ?? "无同版本记录"} → {item.status}</div>;
    })}
    <small>对比执行前后两次授权读取，期间其他写入也可能影响结果。</small>
  </section>;
}

function RelatedComparison({ before, after, onOpen }: {
  before: RelatedGroup[]; after: RelatedGroup[]; onOpen: (ref: string) => void;
}) {
  const keyOf = (group: RelatedGroup) => group.relation + ":" + group.direction;
  const oldByKey = new Map(before.map(group => [keyOf(group), group]));
  const newByKey = new Map(after.map(group => [keyOf(group), group]));
  const keys = Array.from(new Set([...oldByKey.keys(), ...newByKey.keys()]));
  return <section className="flow-section" data-related-refresh>
    <strong>关联对象刷新</strong>
    {!keys.length && <span>当前对象类型没有定义关系</span>}
    {keys.map(key => {
      const oldGroup = oldByKey.get(key);
      const nextGroup = newByKey.get(key);
      const relation = (nextGroup || oldGroup)!.relation;
      const direction = (nextGroup || oldGroup)!.direction;
      const oldItems = oldGroup?.items || [];
      const nextItems = nextGroup?.items || [];
      const added = nextItems.filter(item => !oldItems.includes(item));
      const removed = oldItems.filter(item => !nextItems.includes(item));
      return <div key={key} data-related-key={key}>
        <div className="flow-heading">
          <b>{relation} {direction === "out" ? "→" : "←"}</b>
          <Tag kind={added.length || removed.length ? "ok" : "plain"}>
            {oldItems.length} → {nextItems.length} 条
          </Tag>
        </div>
        {!!added.length && <div className="muted small">新增：{added.join("、")}</div>}
        {!!removed.length && <div className="muted small">移除：{removed.join("、")}</div>}
        {!!nextItems.length && <div className="chips">
          {nextItems.map(item => <button key={item} type="button" className="chip on"
            onClick={() => onOpen(item)}>{item}</button>)}
        </div>}
        {!nextItems.length && <p className="muted">执行后没有关联对象</p>}
      </div>;
    })}
    <small>执行前后重新读取授权关系；点击引用可打开刷新后的对象详情。</small>
  </section>;
}

function ExecutionAudit({ entries, loading, error, onOpen }: {
  entries: AuditEvent[]; loading: boolean; error: string; onOpen: () => void;
}) {
  return <section className="flow-section" data-execution-audit>
    <div className="flow-heading">
      <strong>审计记录</strong>
      <Btn size="sm" variant="subtle" onClick={onOpen}>查看全部操作记录</Btn>
    </div>
    {loading && <span className="muted">正在读取本次执行的审计记录…</span>}
    {!!error && <ErrorNote text={"审计记录读取失败：" + error}/>}
    {!loading && !error && !entries.length && <span className="muted">
      最近 100 条审计中没有找到本次执行编号；高频操作可能已把它挤出，请到操作记录里按执行编号核对。
    </span>}
    {entries.map((entry, index) => <div key={`${entry.ts}-${entry.action}-${index}`}
      data-audit-action={entry.action}
      data-audit-execution={String(entry.detail?.execution_id ?? "")}>
      <div className="audit-row">
        <span className="audit-ts">{formatLocal(entry.ts)}</span>
        <span><Tag kind="plain">{auditActionLabel(entry.action)}</Tag> <b>{entry.actor}</b> · {entry.target}</span>
      </div>
      <ValueView value={entry.detail || {}} compact/>
    </div>)}
  </section>;
}
