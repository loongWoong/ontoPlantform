import { TaskEntry } from "../tasks/TaskEntry";
import { ModelStudio } from "./ModelStudio";
import { TypeDesigner } from "./TypeDesigner";
import { useEffect, useState } from "react";
import {
  ArrowCounterClockwise, ArrowRight, CheckCircle, ListChecks, PencilSimple, SealCheck, Trash, WarningCircle,
} from "@phosphor-icons/react";
import {
  api, type ObjectTypeSpec, type OntologyImpact, type OntologyLint,
  type RelationSpec, type VocabTerm,
} from "../api";
import { useAction, usePlatform } from "../store";
import { OntologyGraph } from "../components/OntologyGraph";
import { OntologyDraftPanel } from "./OntologyDraft";
import { OntologyWorkflow } from "./OntologyWorkflow";
import {
  MetaEditDrawer, RelationEditDrawer, TermEditDrawer,
} from "./OntologyEdit";
import {
  Btn, Card, Collapsible, Drawer, Empty, ErrorNote, Field, KIND_LABEL, LIFECYCLE_LABEL,
  Loading, PageHead, PropertyList, Select, TableWrap, Tag, TextInput, useLoad,
} from "../ui";


type Panel = "object" | "relation" | "term";

export function OntologyView() {
  const { wid, toast, confirm, refreshRuntime, go, objectTypes, params } = usePlatform();
  const [panel, setPanel] = useState<Panel>(params.panel === "relation" ? "relation" : "object");
  /** 本体结构的三种读法：表格用来改，关系图看全局联系，工程流看一轮怎么收敛。 */
  const [view, setView] = useState<"studio" | "table" | "graph" | "workflow">(params.panel==="relation"?"table":"studio");
  const [selected,setSelected]=useState(params.type||"");
  useEffect(()=>setSelected(params.type||""),[params.type]);
  const [problems,setProblems]=useState<string[]|null>(null);
  const [lint, setLint] = useState<OntologyLint | null>(null);
  const [impact, setImpact] = useState<OntologyImpact | null>(null);
  const load = useLoad(() => (wid ? api.ontology(wid) : Promise.resolve(null)), [wid]);
  const refreshModel=()=>{setProblems(null);setLint(null);setImpact(null);load.reload();};
  const ont = load.data;
  const frozen = ont?.lifecycle === "published";
  /** 修订草稿（有 parent_version）才能丢弃；非修订草稿没有可恢复的上一版。 */
  const canDiscard = ont?.lifecycle === "draft" && typeof ont?.parent_version === "number";

  /* ---- 编辑抽屉：一次只开一个 ---- */
  const [editMeta, setEditMeta] = useState(false);
  const [editObject, setEditObject] = useState<string | null>(null);
  const [editRelation, setEditRelation] = useState<string | null>(null);
  const [editTerm, setEditTerm] = useState<string | null>(null);
  const closeEditors = () => {
    setEditMeta(false); setEditObject(null); setEditRelation(null); setEditTerm(null);
  };

  /* ---- 新增关系 ---- */
  const objectNames = Object.keys(ont?.objects || {});
  const [relName, setRelName] = useState("");
  const [relSource, setRelSource] = useState(params.type || "");
  const [relTarget, setRelTarget] = useState("");
  const [cardinality,setCardinality]=useState("");
  const [inverse,setInverse]=useState("");
  const [relDesc, setRelDesc] = useState("");
  const { run: addRelation, running: addingRel } = useAction(async () => {
    if (!wid) return;
    if (!relName.trim() || !relSource || !relTarget) { toast("关系名、源对象、目标对象都要填", "err"); return; }
    if(ont?.relations[relName.trim()]) throw new Error("关系标识重复，请编辑已有关系");
    await api.addRelation(wid, { cardinality,inverse:inverse.trim(),name: relName.trim(), source: relSource, target: relTarget, description: relDesc.trim() });
    setRelName(""); setRelDesc("");setCardinality("");setInverse("");
    toast(`关系「${relName.trim()}」已加入草稿`, "ok");
    refreshModel();
  }, [wid, ont, relName, relSource, relTarget, relDesc,cardinality,inverse]);

  /* ---- 新增术语 ---- */
  const [term, setTerm] = useState("");
  const [concept, setConcept] = useState("");
  const [termKind, setTermKind] = useState("object");
  const [aliases, setAliases] = useState("");
  const { run: addTerm, running: addingTerm } = useAction(async () => {
    if (!wid) return;
    if (!term.trim() || !concept.trim()) { toast("术语和它指向的概念都要填", "err"); return; }
    if(ont?.vocabulary[term.trim()]) throw new Error("术语已存在，请编辑已有术语");
    await api.addTerm(wid, {
      term: term.trim(), concept: concept.trim(), kind: termKind,
      aliases: aliases.split(/[，,、]/).map(s => s.trim()).filter(Boolean),
    });
    setTerm(""); setConcept(""); setAliases("");
    toast(`术语「${term.trim()}」已加入草稿`, "ok");
    refreshModel();
  }, [wid, ont, term, concept, termKind, aliases]);

  /* ---- 删除草稿里的一行 ---- */
  const { run: removeRow, running: removing } = useAction(async (kind: Panel, name: string) => {
    if (!wid) return;
    if (kind === "object") await api.removeObject(wid, name);
    else if (kind === "relation") await api.removeRelation(wid, name);
    else await api.removeTerm(wid, name);
    toast(`已从草稿删除${kind === "object" ? "对象" : kind === "relation" ? "关系" : "术语"}「${name}」`, "ok");
    refreshModel();
  }, [wid]);

  const askRemove = (kind: Panel, name: string) => confirm({
    title: `删除${kind === "object" ? "对象「" : kind === "relation" ? "关系「" : "术语「"}${name}」？`,
    danger: true,
    confirmText: "确认删除",
    body: (
      <p className="muted">
        {kind === "term"
          ? "只删除这条业务术语映射，对象、关系与运行时数据都不受影响。"
          : "仍被其他对象、能力、数据映射或应用引用时，服务端会拒绝并说明原因；运行时里已有的对象实例不会被删除。"}
      </p>
    ),
    run: async () => { await removeRow(kind, name); },
  });

  /* ---- 检查 / 发布 / 修订 ---- */
  const { run: validate, running: validating } = useAction(async () => {
    if (!wid) return;
    const r = await api.validateOntology(wid);
    setProblems(r.problems);
    if (r.ok) toast("语义检查通过，可以发布", "ok");
    else toast("还有 " + r.problems.length + " 个问题：" + r.problems.join("；"), "err");
  }, [wid]);

  const { run: loadImpact, running: impacting } = useAction(async () => {
    if (!wid) return;
    const r = await api.ontologyImpact(wid);
    setImpact(r);
  }, [wid]);

  const { run: runLint, running: linting } = useAction(async () => {
    if (!wid) return;
    const r = await api.lintOntology(wid);
    setLint(r);
    toast(r.ok ? "建模检查没有警告" : `建模检查发现 ${r.warnings.length} 条警告`, r.ok ? "ok" : "warn");
  }, [wid]);

  const { run: publish, running: publishing } = useAction(async () => {
    if (!wid) return;
    const check=await api.validateOntology(wid);
    setProblems(check.problems);
    if (!check.ok) {toast("语义检查未通过，请修正后发布","err");return;}
    await api.publishOntology(wid);
    await refreshRuntime();
    toast("业务世界已启动，现在可以接入数据了", "ok");
    setLint(null);
    refreshModel();
  }, [wid]);

  const { run: openPublish, running: checkingPublish } = useAction(async () => {
    if (!wid) return;
    const check = await api.validateOntology(wid);
    setProblems(check.problems);
    if (!check.ok) {
      toast("语义检查未通过，请修正后发布", "err");
      return;
    }
    const preview = await api.ontologyImpact(wid);
    if (!preview.can_publish) {
      setImpact(preview);
      toast(`发布前有 ${preview.problems.length + preview.validation_errors.length} 项阻塞；请先按迁移方案处理`, "warn");
      return;
    }
    confirm({
      title: "发布这个业务世界？",
      danger: true,
      confirmText: "确认发布",
      body: <ImpactSummary impact={preview} compact/>,
      run: async () => { await publish(); },
    });
  }, [wid, publish, confirm]);

  const { run: revise, running: revising } = useAction(async () => {
    if (!wid) return;
    await api.reviseOntology(wid);
    toast("已复制出一个新草稿版本，可以继续演进", "ok");
    refreshModel();
  }, [wid]);

  /* ---- 丢弃修订草稿：恢复上一发布版本 ---- */
  const { run: discardDraft, running: discarding } = useAction(async () => {
    if (!wid) return;
    const res = await api.discardOntologyDraft(wid);
    const back = res.restored?.version;
    toast(typeof back === "number" ? `已丢弃草稿，当前定义恢复为 v${back}` : "已丢弃草稿，恢复到上一发布版本", "ok");
    await refreshRuntime();
    refreshModel();
  }, [wid]);

  if (load.loading && !ont) {
    return (
      <>
        <PageHead kicker="Ontology" title="本体" desc="读取业务世界定义…" />
        <Loading />
      </>
    );
  }
  if (load.error) {
    return (
      <>
        <PageHead kicker="Ontology" title="本体" desc="本体定义业务世界里有什么、如何相连。" />
        <ErrorNote text={load.error} onRetry={load.reload} />
      </>
    );
  }
  if (!ont) {
    return (
      <>
        <PageHead kicker="Ontology" title="本体"
                  desc="本体回答：这个业务世界里有什么东西，它们之间是什么关系。先把语言对齐，再谈数据与动作。" />
        <Card title="创建第一份本体" aside={<TaskEntry choices={["create_ontology"]}/>} sub="名字用于内部标识，建议用英文；说明写给业务同事看。">
          <CreateOntologyForm onDone={load.reload} />
        </Card>
        <Card title="建模顺序" tone="sunken">
          <p>1. 先列对象类型：业务里真实存在、需要被追踪的名词。</p>
          <p>2. 再补属性：每个对象需要记住哪些事实。</p>
          <p>3. 然后连关系：对象之间如何互相引用。</p>
          <p>4. 最后补术语：业务口语如何映射到对象与属性。</p>
        </Card>
      </>
    );
  }

  const objectCount = Object.keys(ont.objects || {}).length;
  const relationCount = Object.keys(ont.relations || {}).length;
  const termCount = Object.keys(ont.vocabulary || {}).length;

  return (
    <>
      <PageHead
        kicker="Ontology"
        title="本体"
        desc={frozen
          ? "已发布，定义已锁定；运行时以发布版本为准。需要演进时复制出新草稿。"
          : "草稿状态：对象、关系与业务术语都还没有生效，发布后才进入运行时。"}
        meta={<>
          <span>名称 <b>{ont.name}</b></span>
          <span>版本 <b>v{ont.version}</b></span>
          <span>对象 <b>{objectCount}</b></span>
          <span>关系 <b>{relationCount}</b></span>
          <span>术语 <b>{termCount}</b></span>
        </>}
        actions={<>
          {frozen && <TaskEntry choices={["publish_ontology","configure_mapping"]}/>}
          {!frozen && (
            <Btn variant="subtle" disabled={discarding} onClick={() => setEditMeta(true)}>
              <PencilSimple size={14} /> 编辑信息
            </Btn>
          )}
          {canDiscard && (
            <Btn variant="subtle" busy={discarding} onClick={() => confirm({
              title: `丢弃草稿 v${ont.version}？`,
              danger: true,
              confirmText: "丢弃草稿",
              body: (
                <>
                  <p className="muted">
                    会删除当前草稿（v{ont.version}），并把上一发布版本
                    {typeof ont.parent_version === "number" ? ` v${ont.parent_version} ` : ""}
                    恢复为生效定义。
                  </p>
                  <p className="muted">
                    运行时与发布指针不动，已经接进运行时的对象与关系不受影响；
                    但草稿里这次改的对象、关系、术语和元信息都会丢，不可撤销。
                  </p>
                </>
              ),
              run: async () => { await discardDraft(); },
            })}>
              <ArrowCounterClockwise size={14} /> 丢弃草稿
            </Btn>
          )}
          {!frozen && <Btn variant="subtle" busy={validating} onClick={() => void validate()}>
            <ListChecks size={14} /> 语义检查
          </Btn>}
          <Btn variant="subtle" busy={impacting} onClick={() => void loadImpact()}>
            <WarningCircle size={14} /> 发布影响
          </Btn>
          <Btn variant="subtle" busy={linting} onClick={() => void runLint()}>
            <WarningCircle size={14} /> 建模检查
          </Btn>
          {frozen ? (
            <Btn variant="subtle" busy={revising} onClick={() => confirm({
              title: "复制为新草稿版本？",
              body: <p className="muted">当前发布版本会保留；新草稿的版本号与结构版本都加一，可以继续修改。</p>,
              confirmText: "开始修订",
              run: async () => { await revise(); },
            })}>修订</Btn>
          ) : view !== "workflow" ? (
            <Btn busy={checkingPublish || publishing} onClick={() => void openPublish()}>
              <SealCheck size={14} /> 发布
            </Btn>
          ) : null}
        </>}
      />



      {problems && !frozen && <div className={"banner "+(problems.length?"warn":"info")} role="status">
        <strong>{problems.length?"语义检查未通过 · "+problems.length+" 项":"语义检查通过"}</strong>
        {problems.map((problem,i)=><p key={i}>{problem}</p>)}
      </div>}
      {lint && (
        <div className={"banner " + (lint.ok ? "info" : "warn")}>
          <b>建模检查 · v{lint.version}</b>{" "}
          {lint.ok ? "没有发现可改进项。" : `发现 ${lint.warnings.length} 条警告（不会阻止发布）：`}
          {!!lint.warnings.length && (
            <ul className="doc-list">
              {lint.warnings.map((w, i) => (
                <li key={`${w.code}-${w.subject}-${i}`}>
                  <span className="mono small">{w.subject}</span> · {w.message}
                </li>
              ))}
            </ul>
          )}
        </div>
      )}

      <div className="subtabs compact onto-view-tabs" role="tablist" aria-label="本体展示方式">
        <button type="button" role="tab" aria-selected={view === "studio"} onClick={()=>setView("studio")}>对象设计</button>
        <button type="button" role="tab" aria-selected={view === "table"}
                onClick={() => setView("table")}>全部定义</button>
        <button type="button" role="tab" aria-selected={view === "graph"}
                onClick={() => setView("graph")}>关系图</button>
        <button type="button" role="tab" aria-selected={view === "workflow"}
                onClick={() => setView("workflow")}>工程流</button>
      </div>

      {view==="studio" ? <>
        <ModelStudio ont={ont} selected={selected} onSelect={name=>{setSelected(name);go("ontology",{type:name});}} edit={setEditObject} relation={setEditRelation} term={setEditTerm}
          create={(kind,name)=>{
            setPanel(kind);setView("table");
            if(kind==="relation") setRelSource(name);
            else {setTermKind("object");setConcept(name);}
            requestAnimationFrame(()=>document.querySelector(".model-create")?.scrollIntoView({block:"center"}));
          }}/>
        {!frozen && <Collapsible label="AI 辅助建模 · 从业务描述生成草稿">
          <OntologyDraftPanel frozen={false} onApplied={async()=>{await refreshRuntime();refreshModel();}}/>
        </Collapsible>}
      </> : view === "workflow" ? (
        <div className="wf-full">
          <OntologyWorkflow
            ontology={ont}
            onRefresh={async () => { await refreshRuntime(); refreshModel(); }}
            onShowStructure={next => setView(next)}
          />
        </div>
      ) : (
      <div className={frozen?"layout":"layout main-stage"}>
        <div>
          <Card title={frozen ? "已发布结构" : "本体草稿"} sub="运行时的结构版本由发布动作推进；这里展示的是平台侧定义。"
                aside={<Tag kind={frozen ? "ok" : "warn"}>{LIFECYCLE_LABEL[ont.lifecycle] || ont.lifecycle}</Tag>}>
            {view === "graph" ? (
              <OntologyGraph
                ontology={ont}
                frozen={frozen}
                onEditObject={name => setEditObject(name)}
                onEditRelation={name => setEditRelation(name)}
              />
            ) : (
              <>
                <Collapsible defaultOpen label="AI 快速建模：粘贴一段业务描述，自动生成草稿">
                  <OntologyDraftPanel
                    frozen={frozen}
                    onApplied={async () => { await refreshRuntime(); refreshModel(); }}
                  />
                </Collapsible>

                <ObjectsTable objects={ont.objects} frozen={frozen} busy={removing}
                              onEdit={name => setEditObject(name)}
                              onDelete={name => askRemove("object", name)} />
                <RelationsTable relations={ont.relations} frozen={frozen} busy={removing}
                                onEdit={name => setEditRelation(name)}
                                onDelete={name => askRemove("relation", name)} />
                <VocabTable terms={ont.vocabulary} frozen={frozen} busy={removing}
                            onEdit={term => setEditTerm(term)}
                            onDelete={term => askRemove("term", term)} />

                <div className="btn-row">
                  {objectCount > 0 && (
                    <Btn variant="subtle" size="sm" onClick={() => go("state")}>
                      去对象实例 <ArrowRight size={13} />
                    </Btn>
                  )}
                  <Btn variant="subtle" size="sm" onClick={() => go("data")}>
                    去接入数据 <ArrowRight size={13} />
                  </Btn>
                </div>
              </>
            )}
          </Card>

          <Collapsible label="这份本体怎么变成运行时结构">
            <p>发布时编译器会做引用解析、语义校验与类型转换，产出运行时结构交给内核。</p>
            <p>平台不保存第二份业务状态，对象实例只存在于内核里；后续查询与动作都走同一条校验后的链路。</p>
          </Collapsible>
        </div>

        {!frozen && <div className="model-create"><Card title="添加到草稿" tight aside={frozen ? <Tag kind="warn">已锁定</Tag> : undefined}>
          <div className="subtabs" role="tablist" tabIndex={0} aria-label="新增内容类型">
            {([["object", "对象"], ["relation", "关系"], ["term", "业务术语"]] as [Panel, string][]).map(([k, l]) => (
              <button key={k} type="button" role="tab" aria-selected={panel === k}
                      disabled={frozen} onClick={() => setPanel(k)}>{l}</button>
            ))}
          </div>
          <div className="aside-body">
            {frozen && <div className="banner warn">定义已锁定，不能继续添加；先点右上角「修订」。</div>}

            {panel === "object" && <Btn onClick={()=>setEditObject("")}>新建对象</Btn>}

            {panel === "relation" && (
              <form className="panel-form" onSubmit={e => { e.preventDefault(); void addRelation(); }}>
                <Field label="关系名"><TextInput value={relName} placeholder="passes" onChange={e => setRelName(e.target.value)} disabled={frozen} /></Field>
                <Field label="源对象">
                  <Select value={relSource} onChange={e => setRelSource(e.target.value)} disabled={frozen}>
                    <option value="">选择对象</option>
                    {objectNames.map(o => <option key={o} value={o}>{o}</option>)}
                  </Select>
                </Field>
                <Field label="目标对象">
                  <Select value={relTarget} onChange={e => setRelTarget(e.target.value)} disabled={frozen}>
                    <option value="">选择对象</option>
                    {objectNames.map(o => <option key={o} value={o}>{o}</option>)}
                  </Select>
                </Field>
                <Field label="关系基数"><Select value={cardinality} onChange={e=>setCardinality(e.target.value)}>
                  <option value="">未限定</option><option value="one-to-one">一对一</option><option value="one-to-many">一对多</option>
                  <option value="many-to-one">多对一</option><option value="many-to-many">多对多</option>
                </Select></Field>
                <Field label="反向关系"><TextInput value={inverse} placeholder="可选" onChange={e=>setInverse(e.target.value)}/></Field>
                <Field label="业务含义"><TextInput value={relDesc} placeholder="车辆通过收费站" onChange={e => setRelDesc(e.target.value)} disabled={frozen} /></Field>
                <Btn type="submit" busy={addingRel} disabled={frozen}>添加关系</Btn>
              </form>
            )}

            {panel === "term" && (
              <form className="panel-form" onSubmit={e => { e.preventDefault(); void addTerm(); }}>
                <Field label="说法" hint="业务人员嘴里怎么讲，例如「收费站」。">
                  <TextInput value={term} placeholder="收费站" onChange={e => setTerm(e.target.value)} disabled={frozen} />
                </Field>

                <Field label="种类">
                  <Select value={termKind} onChange={e => {setTermKind(e.target.value);setConcept("");}} disabled={frozen}>
                    <option value="object">对象</option>
                    <option value="property">属性</option>
                    <option value="relation">关系</option>
                  </Select>
                </Field>
                <Field label="指向概念"><Select value={concept} onChange={e=>setConcept(e.target.value)}>
                  <option value="">选择概念</option>
                  {(termKind==="object"?objectNames:termKind==="relation"?Object.keys(ont.relations):
                    objectNames.flatMap(n=>Object.keys(ont.objects[n].properties).map(k=>n+"."+k))).map(k=><option key={k}>{k}</option>)}
                </Select></Field>
                <Field label="同义词" hint="逗号分隔。同义词越多，AI 越听得懂人话。">
                  <TextInput value={aliases} placeholder="收费场站, 站点" onChange={e => setAliases(e.target.value)} disabled={frozen} />
                </Field>
                <Btn type="submit" busy={addingTerm} disabled={frozen}>添加术语</Btn>
                <button type="button" className="link" onClick={() => go("assistant")}>去 AI 助手试用这些术语</button>
              </form>
            )}

            {!!objectTypes.length && (
              <div className="aside-note">
                <div className="section-title">运行时已生效</div>
                <div className="tag-list">{objectTypes.map(t => <Tag key={t} kind="ok">{t}</Tag>)}</div>
              </div>
            )}
          </div>
        </Card></div>}
      </div>
      )}

      {!frozen && wid && editMeta && (
        <MetaEditDrawer wid={wid} ont={ont} onClose={closeEditors}
                        onSaved={() => { closeEditors(); refreshModel(); }} />
      )}
      {!frozen && wid && editObject!==null && (
        <TypeDesigner key={editObject} wid={wid} name={editObject} names={objectNames} spec={ont.objects[editObject]}
          onClose={closeEditors} onSaved={name=>{setSelected(name);closeEditors();refreshModel();if(view==="studio") go("ontology",{type:name});}}/>
      )}
      {!frozen && wid && editRelation && ont.relations[editRelation] && (
        <RelationEditDrawer key={`rel-${editRelation}`} wid={wid} name={editRelation} spec={ont.relations[editRelation]}
                            onClose={closeEditors}
                            onSaved={() => { closeEditors(); refreshModel(); }} />
      )}
      {!frozen && wid && editTerm && ont.vocabulary[editTerm] && (
        <TermEditDrawer key={`term-${editTerm}`} wid={wid} term={editTerm} spec={ont.vocabulary[editTerm]}
                        onClose={closeEditors}
                        onSaved={() => { closeEditors(); refreshModel(); }} />
      )}
      {impact && (
        <Drawer wide title="发布前变更影响与迁移方案"
                sub={impact.baseline ? "首次发布" : `基于已发布 v${impact.base_version} 对比草稿 v${impact.draft_version}`}
                onClose={() => setImpact(null)}
                footer={<Btn variant="subtle" onClick={() => setImpact(null)}>关闭</Btn>}>
          <ImpactSummary impact={impact}/>
        </Drawer>
      )}
    </>
  );
}

function ImpactSummary({impact, compact = false}: {impact: OntologyImpact; compact?: boolean}) {
  const c = impact.changes;
  const counts = c.counts;
  const additions = [
    ["对象", c.objects_added], ["属性", c.properties_added],
    ["关系", c.relations_added],
  ] as const;
  return <div data-ontology-impact>
    <div className={"banner " + (impact.compatible ? "info" : "warn")}>
      <b>{impact.baseline ? "首次发布" : `v${impact.base_version} → v${impact.draft_version}`}</b>
      <div>
        {impact.baseline
          ? "没有上一发布版本可比对；将建立首批对象、关系与运行时结构。"
          : (impact.compatible
            ? "结构与现有实例兼容，没有发现不兼容变更。"
            : `有 ${impact.problems.length} 项不兼容变更，发布会被服务端拒绝；需要先执行迁移。`)}
      </div>
      {impact.validation_errors.length > 0 && <div>
        另有 {impact.validation_errors.length} 项语义错误会阻止发布：
        {impact.validation_errors.slice(0, 3).join("；")}
      </div>}
    </div>
    <div className="chips">
      <Tag kind="plain">对象 +{counts.objects_added ?? 0} / -{counts.objects_removed ?? 0}</Tag>
      <Tag kind="plain">属性 +{counts.properties_added ?? 0} / 改 {counts.properties_changed ?? 0} / -{counts.properties_removed ?? 0}</Tag>
      <Tag kind="plain">关系 +{counts.relations_added ?? 0} / 改 {counts.relations_changed ?? 0} / -{counts.relations_removed ?? 0}</Tag>
      {!compact && <Tag kind="plain">运行时待校验 {impact.runtime_impact.violation_count}</Tag>}
    </div>
    {!compact && additions.some(([, items]) => items.length > 0) && <p className="small">
      {additions.filter(([, items]) => items.length > 0)
        .map(([label, items]) => <span key={label}><b>{label}新增：</b>{items.slice(0, 12).join("、")}{items.length > 12 ? "…" : ""}　</span>)}
    </p>}
    {!compact && c.properties_changed.length > 0 && <div className="small">
      <b>属性变更：</b>
      {c.properties_changed.map(item => <span key={item.path} className="mono" style={{marginRight: 10}}>
        {item.path}（{item.fields.join("、")}）
      </span>)}
    </div>}
    {impact.problems.length > 0 && <>
      <h3>不兼容问题</h3>
      <ul>{impact.problems.map((item, index) => <li key={index}>{item}</li>)}</ul>
      <h3>迁移方案</h3>
      <ol>{impact.migration_plan.map((item, index) => <li key={index}>
        <div>{item.action}</div>
        <div className="muted small">{item.problem}</div>
      </li>)}</ol>
    </>}
    {impact.runtime_impact.violation_count > 0 && <>
      <div className="banner warn">
        现有运行时对象有 {impact.runtime_impact.violation_count} 条不满足新结构；
        发布前需要回填/清理，或在确认影响后使用 allow_breaking。
      </div>
      <ul>{impact.runtime_impact.violations.map(item => <li key={item.ref}>
        <span className="mono">{item.ref}</span>：{item.problems.join("；")}
      </li>)}</ul>
    </>}
  </div>;
}

function CreateOntologyForm({ onDone }: { onDone: () => void }) {
  const { wid, toast } = usePlatform();
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const { run, running } = useAction(async () => {
    if (!wid) return;
    if (!name.trim()) { toast("请填写本体名称", "err"); return; }
    await api.createOntology(wid, name.trim(), desc.trim());
    toast(`本体「${name.trim()}」已创建`, "ok");
    onDone();
  }, [wid, name, desc]);
  return (
    <form className="panel-form" onSubmit={e => { e.preventDefault(); void run(); }}>
      <Field label="本体名称" hint="内部标识，建议英文小写，例如 traffic。">
        <TextInput value={name} placeholder="traffic" onChange={e => setName(e.target.value)} />
      </Field>
      <Field label="一句话说明">
        <TextInput value={desc} placeholder="例如：高速收费与放行的业务世界" onChange={e => setDesc(e.target.value)} />
      </Field>
      <div className="btn-row flat">
        <Btn type="submit" busy={running}><CheckCircle size={14} /> 创建本体</Btn>
      </div>
    </form>
  );
}

function ObjectsTable({ objects, frozen, busy, onEdit, onDelete }: {
  objects: Record<string, ObjectTypeSpec>; frozen: boolean; busy: boolean;
  onEdit: (name: string) => void;
  onDelete: (name: string) => void;
}) {
  const { go, params } = usePlatform();
  const entries = Object.entries(objects).sort(([a],[b]) => Number(b===params.type)-Number(a===params.type));
  if (!entries.length) return <Empty title="还没有对象" hint="在右侧「对象」页签里添加第一个业务对象。" />;
  return (
    <>
      <h3 className="h4">对象（{entries.length}）</h3>
      <TableWrap>
        <table>
          <thead><tr><th>对象</th><th>业务含义</th><th className="wrap">属性</th>{!frozen && <th>操作</th>}</tr></thead>
          <tbody>
            {entries.map(([name, o]) => (
              <tr key={name}>
                <td className="nowrap">{frozen ? <button className="link" onClick={() => go("workbench",{type:name})}>{name}</button> : <b>{name}</b>}</td>
                <td title={o.description || ""}>{o.description || "–"}</td>
                <td className="wrap">
                  <PropertyList properties={o.properties} />
                </td>
                {!frozen && (
                  <td className="nowrap">
                    <div className="btn-row flat">
                      <Btn size="sm" variant="subtle" disabled={busy}
                           aria-label={`编辑对象 ${name}`} title="编辑业务含义、身份键、元语义与属性"
                           onClick={() => onEdit(name)}>
                        <PencilSimple size={12} /> 编辑
                      </Btn>
                      <Btn size="sm" variant="subtle" disabled={busy}
                           aria-label={`删除对象 ${name}`} title="从草稿删除"
                           onClick={() => onDelete(name)}>
                        <Trash size={12} /> 删除
                      </Btn>
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
    </>
  );
}

function RelationsTable({ relations, frozen, busy, onEdit, onDelete }: {
  relations: Record<string, RelationSpec>; frozen: boolean; busy: boolean;
  onEdit: (name: string) => void;
  onDelete: (name: string) => void;
}) {
  const entries = Object.entries(relations);
  if (!entries.length) return null;
  return (
    <>
      <h3 className="h4">关系（{entries.length}）</h3>
      <TableWrap>
        <table>
          <thead><tr><th>关系</th><th>源 → 目标</th><th className="wrap">含义</th>{!frozen && <th>操作</th>}</tr></thead>
          <tbody>
            {entries.map(([n, r]) => (
              <tr key={n}>
                <td className="nowrap"><b>{n}</b></td>
                <td className="nowrap">{r.source} → {r.target}</td>
                <td className="wrap" title={r.description || ""}>{r.description || "–"}</td>
                {!frozen && (
                  <td className="nowrap">
                    <div className="btn-row flat">
                      <Btn size="sm" variant="subtle" disabled={busy}
                           aria-label={`编辑关系 ${n}`} title="编辑业务含义、基数与反向关系"
                           onClick={() => onEdit(n)}>
                        <PencilSimple size={12} /> 编辑
                      </Btn>
                      <Btn size="sm" variant="subtle" disabled={busy}
                           aria-label={`删除关系 ${n}`} title="从草稿删除"
                           onClick={() => onDelete(n)}>
                        <Trash size={12} /> 删除
                      </Btn>
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      </TableWrap>
    </>
  );
}

function VocabTable({ terms, frozen, busy, onEdit, onDelete }: {
  terms: Record<string, VocabTerm>; frozen: boolean; busy: boolean;
  onEdit: (term: string) => void;
  onDelete: (term: string) => void;
}) {
  const entries = Object.entries(terms);
  if (!entries.length) return null;
  return (
    <>
      <h3 className="h4">业务术语（{entries.length}）</h3>
      <div className="chips">
        {entries.map(([t, v]) => (
          <span key={t} className="chip" title={`${KIND_LABEL[v.kind] || v.kind} · 同义词：${(v.aliases || []).join("、") || "无"}`}>
            {t} → {v.concept}
            {!frozen && (
              <>
                <button type="button" className="link" disabled={busy}
                        aria-label={`编辑术语 ${t}`} title="编辑指向、种类与同义词"
                        onClick={() => onEdit(t)}>编辑</button>
                <button type="button" className="chip-x" disabled={busy}
                        aria-label={`删除术语 ${t}`} title="从草稿删除"
                        onClick={() => onDelete(t)}>×</button>
              </>
            )}
          </span>
        ))}
      </div>
    </>
  );
}
