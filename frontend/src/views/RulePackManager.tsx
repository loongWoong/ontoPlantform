import { useState } from "react";
import { api, type SmartUiMeta, type SmartUiRulePack } from "../api";
import { Area, Btn, Drawer, ErrorNote, Field, Select, Skeleton, TextInput, useLoad } from "../ui";

const statuses: Record<string,string> = {
  builtin: "内置", draft: "草稿", published: "已发布", archived: "已归档",
};

export function RulePackManager({wid, meta, close, refresh}: {
  wid: string; meta: SmartUiMeta; close: () => void; refresh: () => void;
}) {
  const list = useLoad(() => api.smartUiRulePacks(wid), [wid]);
  const [selection, select] = useState("");
  const bound = list.data?.boundRulePackId || list.data?.defaultRulePackId || "";
  const id = selection || bound;
  const detail = useLoad(() => id ? api.smartUiRulePack(wid,id) : Promise.resolve(null), [wid,id]);
  const [industry, setIndustry] = useState(meta.activePack?.id ?? "");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const role = meta.actorRole ?? "viewer";
  const edit = role === "editor" || role === "owner";
  const owner = role === "owner";
  const [dirty,setDirty] = useState(false);
  const canLeave = () => !busy && (!dirty || window.confirm("放弃尚未保存的规则修改？"));

  async function perform(action: () => Promise<{id?: string; text: string}>) {
    setBusy(true);
    setMessage("");
    setError("");
    try {
      const result = await action();
      setMessage(result.text);
      if (result.id) {
        select(result.id);
        setDirty(false);
        list.reload();
        if (result.id === id) detail.reload();
        refresh();
      }
    } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  }

  return <Drawer wide title="视图生成配置" sub="行业包提供场景预设，规则包控制目标和视角选择。"
    onClose={() => { if (canLeave()) close(); }}>
    <Field label="工作空间行业包">
      <Select value={industry} disabled={!edit || busy} onChange={e => setIndustry(e.target.value)}>
        <option value="">不指定行业</option>
        {meta.packs?.map(p => <option key={p.id} value={p.id}>{p.name} · {p.version}</option>)}
      </Select>
    </Field>
    {edit && <Btn disabled={dirty || busy || industry === (meta.activePack?.id ?? "")}
      onClick={() => void perform(async () => {
        const result = await api.smartUiSetPack(wid,industry);
        return {id, text:"已更新行业包 · " + (result.packId || "不指定行业")};
      })}>应用行业包</Btn>}
    <Field label="视图规则包" hint="行业包指定的规则优先于工作空间绑定。">
      <Select value={id} disabled={busy} onChange={e => {
        if (canLeave()) { select(e.target.value); setMessage(""); setError(""); setDirty(false); }
      }}>
        {list.data?.items.map(p => <option key={p.id} value={p.id}>
          {p.name} · {statuses[p.status] ?? p.status}{p.id === bound ? " · 工作空间默认" : ""}
        </option>)}
      </Select>
    </Field>
    {list.error || detail.error ? <ErrorNote text={list.error || detail.error || ""}
      onRetry={() => { list.reload(); detail.reload(); }}/> :
      list.loading || detail.loading || detail.data?.id !== id ? <Skeleton rows={3}/> :
      <Editor key={id} pack={detail.data} wid={wid} role={role} edit={edit} owner={owner}
        bound={bound} busy={busy} dirty={dirty} change={v => {setDirty(v);setMessage("");setError("");}}
        perform={perform}/>}
    {error && <ErrorNote text={error}/>}
    {message && <p role="status">{message}</p>}
  </Drawer>;
}

function Editor({pack, wid, role, edit, owner, bound, busy, dirty, change, perform}: {
  pack: SmartUiRulePack; wid: string; role: string; edit: boolean; owner: boolean;
  bound: string; busy: boolean; dirty: boolean; change: (v:boolean)=>void;
  perform: (action:()=>Promise<{id?:string; text:string}>)=>Promise<void>;
}) {
  const {id,status} = pack;
  const writable = edit && status === "draft";
  const original = JSON.stringify({name:pack.name, version:pack.version, description:pack.description,
    budget:pack.budget, rules:pack.rules},null,2);
  const [source,setSource] = useState(original);
  const [question,setQuestion] = useState("查看对象趋势");
  const [newName,setNewName] = useState("");
  function parse() {
    const value = JSON.parse(source);
    if (!value || !Array.isArray(value.rules) || !value.name?.trim()) throw Error("请填写名称及规则数组");
    return {...value,id};
  }
  function mutate(label:string, action:()=>Promise<SmartUiRulePack>, warning?:string) {
    if (warning && !window.confirm(warning)) return;
    void perform(async () => {
      const result = await action();
      return {id:result.id, text:label + " · " + result.name};
    });
  }
  return <>
    <Field label="规则定义" hint={writable ? "可编辑名称、版本、视角预算和选图条件。" : "只读版本。编辑前请先克隆。"}>
      <Area rows={12} className="code" value={source} readOnly={!writable || busy}
        onChange={e => {setSource(e.target.value);change(e.target.value !== original);}}/>
    </Field>
    <div className="btn-row">
      <Btn variant="subtle" disabled={busy} onClick={() => void perform(async () => {
        const result = await api.smartUiValidateRulePack(wid,parse());
        if (!result.ok) throw Error(result.issues.map(i => i.message).join(" / "));
        return {text:"校验通过 · " + result.hash.slice(7,19)};
      })}>校验规则</Btn>
      {writable && <Btn disabled={busy || !dirty}
        onClick={() => mutate("已保存",()=>api.smartUiUpdateRulePack(wid,id,parse()))}>保存修改</Btn>}
      {edit && <Btn disabled={busy || dirty} variant="subtle"
        onClick={() => mutate("已克隆",()=>api.smartUiCloneRulePack(wid,id))}>克隆</Btn>}
    </div>
    {edit && <>
      <Field label="试运行问题"><TextInput value={question} onChange={e=>setQuestion(e.target.value)}/></Field>
      <div className="btn-row">
        <Btn variant="tint" disabled={busy || !question.trim()} onClick={() => void perform(async () => {
          const result = await api.smartUiDryRunRulePack(wid,id,{question,roles:[role],pack:parse()});
          if (!result.ok) throw Error(result.issues.map(i=>i.message).join(" / "));
          return {text:"试运行通过 · " + result.finalPerspectives?.join(" / ")};
        })}>试运行</Btn>
        {owner && writable && <Btn disabled={busy || dirty}
          onClick={() => mutate("已发布",()=>api.smartUiPublishRulePack(wid,id),"发布此版本并归档原发布版本？")}>发布规则包</Btn>}
        {["published","builtin"].includes(status) && id !== bound && <Btn disabled={busy}
          onClick={() => void perform(async () => {
            await api.smartUiBindRulePack(wid,id);
            return {id,text:"已更新工作空间默认规则包"};
          })}>设为工作空间默认</Btn>}
        {owner && status === "archived" && pack.published_at && <Btn disabled={busy}
          onClick={() => mutate("已回滚",()=>api.smartUiRollbackRulePack(wid,id),"恢复此版本并归档当前发布版本？")}>回滚至此版本</Btn>}
        {owner && !pack.builtin && status !== "archived" && <Btn variant="subtle" disabled={busy || dirty || id === bound}
          onClick={() => mutate("已归档",()=>api.smartUiArchiveRulePack(wid,id),"确认归档此版本？")}>归档</Btn>}
      </div>
      <Field label="新规则包名称" hint="使用内置规则作为初始内容。">
        <TextInput value={newName} onChange={e=>setNewName(e.target.value)}/>
      </Field>
      <Btn disabled={busy || dirty || !newName.trim()} variant="subtle" onClick={() =>
        mutate("已创建",()=>api.smartUiCreateRulePack(wid,{name:newName.trim(),baseId:"onto.rules.default"}))}>创建规则包</Btn>
    </>}
  </>;
}
