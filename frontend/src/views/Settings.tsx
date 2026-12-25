import { useEffect, useState } from "react";
import { Plus } from "@phosphor-icons/react";
import { api, ROUTINE_AUDIT_ACTIONS, type AuditEvent, type Member, type ResetWorkspaceResult, type Workspace } from "../api";
import { useAction, usePlatform } from "../store";
import { LlmPicker, LlmTest, LLM_MODE_LABEL } from "../LlmPicker";
import { Btn, Card, Empty, Loading, PageHead, Select, TableWrap, Tag,
  TextInput, useLoad } from "../ui";
import { fmtTime } from "../metrics";
import { ValueView } from "../components/ValueView";
import { auditFocusKey } from "../lib/audit";
import { auditActionLabel } from "../lib/auditLabels";

const TABS = [
  { k: "llm", l: "模型服务" },
  { k: "workspace", l: "工作空间与成员" },
  { k: "health", l: "系统自检" },
  { k: "audit", l: "操作记录" },
  { k: "about", l: "关于" },
];

const ROLE_LABEL: Record<string, string> = { owner: "所有者", editor: "编辑者", viewer: "只读者" };

const WORKSPACE_CONTENT_LABEL: Record<string, string> = {
  ontology: "本体", datasource: "数据源", projection: "映射",
  projection_run: "同步记录", capability: "能力", application: "应用",
  release: "发布", deployment: "部署", schema_payload: "结构快照",
  execution: "执行记录", agent_run: "智能体运行", agent_step: "智能体步骤",
  objective: "目标", todo: "待办", event: "事件",
};

function workspaceContentLabel(kind: string): string {
  return WORKSPACE_CONTENT_LABEL[kind] || kind;
}

/** 清空返回的按种类统计；形状不认识时只显示总数，不猜。 */
function removedKindSummary(kinds: ResetWorkspaceResult["removed_kinds"]): string {
  if (!kinds) return "";
  const rows: [string, number | null][] = Array.isArray(kinds)
    ? kinds.map((k): [string, number | null] => [k, null])
    : Object.entries(kinds);
  const kept = rows.filter(([, n]) => n === null || n > 0);
  if (!kept.length) return "";
  const shown = kept.slice(0, 6).map(([k, n]) => n === null
    ? workspaceContentLabel(k)
    : `${workspaceContentLabel(k)} ${n}`);
  return shown.join("、") + (kept.length > 6 ? " 等" : "");
}

export function SettingsView() {
  const { params, llm, go } = usePlatform();
  const tab = params.tab || "llm";
  return (
    <>
      <PageHead
        kicker="Settings"
        title="设置"
        desc="模型来源、工作空间、成员与运行环境。改这里不会动业务数据；模型不可用时可以用演示模式继续体验。"
        meta={<>
          <span>模型来源 <b>{LLM_MODE_LABEL[llm.mode]}</b></span>
          {llm.mode === "openai" && <span>模型 <b>{llm.model || "未填"}</b></span>}
          <span>分区 <b>{TABS.find(t => t.k === tab)?.l || "模型服务"}</b></span>
        </>}
      />
      <Card tight>
        <div className="subtabs" role="tablist" tabIndex={0} aria-label="设置分区">
          {TABS.map(t => (
            <button key={t.k} type="button" role="tab" aria-selected={tab === t.k}
                    onClick={() => go("settings", { tab: t.k })}>{t.l}</button>
          ))}
        </div>
        <div className="card-pad">
          {tab === "llm" && (
            <>
              <LlmPicker />
              <LlmTest />
              <div className="banner info">
                当前来源：{LLM_MODE_LABEL[llm.mode]}
                {llm.mode === "openai" && ` · ${llm.model || "（未填模型名）"}`}。
                模型配置按工作空间保存；密钥只写不读，保存后只显示掩码。服务端也可以用环境变量固定：ONTO_LLM_BASE_URL / ONTO_LLM_MODEL / ONTO_LLM_API_KEY。
              </div>
              <p className="muted small">浏览器只记住模型名与模式，不保存 API Key；密钥不会写入 localStorage。</p>
            </>
          )}
          {tab === "workspace" && <><Identity /><Workspaces /><Members /></>}
          {tab === "health" && <Health />}
          {tab === "audit" && <Audit />}
          {tab === "about" && <About />}
        </div>
      </Card>
    </>
  );
}

function Identity() {
  const { authMode, token, setToken, toast } = usePlatform();
  const [draft, setDraft] = useState("");
  const secured = authMode !== "local";
  const modeLabel = authMode === "token+session"
    ? "Bearer 令牌或 OIDC/LDAP 会话"
    : authMode === "session"
      ? "OIDC/LDAP 会话令牌"
      : authMode === "token"
        ? "Bearer 访问令牌"
        : "本地操作者（回环，缺省 admin）";
  return (
    <Card title="身份与访问" sub="本地回环请求缺省使用 admin actor；启用服务端令牌后，调用者必须提交令牌。"
          aside={<Tag kind={secured ? "ok" : "plain"}>{secured ? "已启用服务端认证" : "本地操作者"}</Tag>}>
      <dl className="kv">
        <div className="kv-pair"><dt>当前模式</dt><dd>{modeLabel}</dd></div>
        <div className="kv-pair"><dt>令牌状态</dt><dd className="mono">{token ? `已设置（${token.length} 字符，不回显）` : "未设置"}</dd></div>
      </dl>
      <div className="inline-create wrap">
        <TextInput type="password" value={draft} placeholder="粘贴访问令牌或会话 token（可留空清除）"
                   aria-label="访问令牌" autoComplete="off"
                   onChange={e => setDraft(e.target.value)} />
        <Btn size="sm" onClick={() => { setToken(draft); setDraft(""); toast(draft.trim() ? "访问令牌已写入当前标签页会话" : "访问令牌已清除", "ok"); }}>保存令牌</Btn>
        <Btn size="sm" variant="subtle" disabled={!token} onClick={() => { setToken(""); setDraft(""); toast("访问令牌已清除", "ok"); }}>清除</Btn>
      </div>
      <p className="muted small">令牌只存在 sessionStorage，关闭标签页即失效；不会写入 localStorage，也不会写进模型配置。OIDC/LDAP 登录返回的会话 token 可直接粘贴到此处。</p>
    </Card>
  );
}

function Workspaces() {
  const { wid, setWorkspace, clearWorkspace, toast, confirm, refreshRuntime } = usePlatform();
  const load = useLoad(() => api.workspaces(), []);
  const [name, setName] = useState("");
  const [desc, setDesc] = useState("");
  const { run, running } = useAction(async () => {
    if (!name.trim()) { toast("请填写工作空间名称", "err"); return; }
    const ws = await api.createWorkspace(name.trim(), desc.trim());
    toast(`已创建工作空间「${name.trim()}」`, "ok");
    setName(""); setDesc("");
    load.reload();
    setWorkspace(ws.id);
  }, [name, desc, setWorkspace, toast]);

  const askDelete = (w: Workspace) => {
    confirm({
      title: `删除工作空间「${w.name}」？`,
      body: <p className="muted">只会删除这个空工作空间的成员、配置与运行时缓存；审计记录保留，删除后不能恢复。</p>,
      confirmText: "永久删除",
      danger: true,
      run: async () => {
        await api.deleteWorkspace(w.id);
        toast(`已删除工作空间「${w.name}」`, "ok");
        if (w.id === wid) {
          const remaining = (load.data || []).filter(x => x.id !== w.id);
          if (remaining.length) setWorkspace(remaining[0].id);
          else clearWorkspace();
        }
        load.reload();
      },
    });
  };

  /** 清空：删业务内容、留空间与审计。不可撤销，所以要求手打空间名。 */
  const askReset = (w: Workspace) => {
    const blockers = (w.blockers || []).map(workspaceContentLabel).join("、");
    const isCurrent = w.id === wid;
    confirm({
      title: `清空工作空间「${w.name}」？`,
      body: (
        <>
          <p className="muted">
            会删除这个工作空间里的本体、数据源、映射、能力、应用、发布与运行实例，
            以及运行时里的全部对象数据{blockers ? `（当前有：${blockers}）` : ""}。
          </p>
          <p className="muted">
            保留工作空间本身、成员、模型配置与审计记录。清空后不可撤销，也没有备份；
            需要保留的内容请先导出或另建工作空间。
          </p>
          {isCurrent && <p className="muted">这是当前工作空间：清空后各页面的对象类型与完成度计数会一起归零。</p>}
        </>
      ),
      confirmText: "永久清空",
      danger: true,
      input: {
        label: `输入工作空间名称「${w.name}」以确认`,
        placeholder: w.name,
        expected: w.name,
        hint: "必须与名称逐字一致（含大小写与空格）；清空后业务数据不能恢复。",
      },
      run: async typed => {
        const res = await api.resetWorkspace(w.id, typed ?? w.name);
        const kinds = removedKindSummary(res.removed_kinds);
        toast(`已清空「${res.name}」：删除 ${res.removed_documents} 条定义文档${kinds ? `（${kinds}）` : ""}`, "ok");
        if (isCurrent) await refreshRuntime();
        load.reload();
      },
    });
  };

  return (
    <Card title="工作空间" sub="每个工作空间是一套独立的本体与运行时状态；切换不会影响其他空间。">
      <TableWrap auto>
        <table>
          <thead><tr><th>名称</th><th>标识</th><th className="wrap">说明</th><th>操作</th></tr></thead>
          <tbody>
            {(load.data || []).map(w => {
              const blockers = (w.blockers || []).map(workspaceContentLabel).join("、");
              return (
                <tr key={w.id}>
                  <td className="nowrap"><b>{w.name}</b></td>
                  <td className="nowrap" title={w.id}>{w.id}</td>
                  <td className="wrap">{w.description || "–"}</td>
                  <td className="nowrap">
                    <div className="btn-row flat">
                      {w.id === wid ? <Tag kind="ok">当前</Tag>
                        : <Btn size="sm" variant="tint" onClick={() => setWorkspace(w.id)}>进入</Btn>}
                      {w.deletable === false
                        ? <>
                            <span title={blockers ? `不能直接删除：还有${blockers}` : undefined}>
                              <Tag kind="plain">有内容</Tag>
                            </span>
                            <Btn size="sm" variant="subtle" onClick={() => askReset(w)}>清空</Btn>
                          </>
                        : <Btn size="sm" variant="subtle" onClick={() => askDelete(w)}>删除</Btn>}
                    </div>
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </TableWrap>
      <p className="muted small">
        「删除」只适用于空工作空间；还有内容的空间显示「有内容」，先「清空」再删除。
        清空会删掉本体、数据源、映射、能力、应用、发布与运行实例，保留工作空间、成员、模型配置和审计记录，不可撤销。
      </p>
      <form className="inline-create wrap" onSubmit={e => { e.preventDefault(); void run(); }}>
        <TextInput value={name} placeholder="新工作空间名称，如 公交三公司" aria-label="名称" onChange={e => setName(e.target.value)} />
        <TextInput value={desc} placeholder="一句话说明（可选）" aria-label="说明" onChange={e => setDesc(e.target.value)} />
        <Btn type="submit" size="sm" busy={running}>创建并进入</Btn>
      </form>
    </Card>
  );
}

function Members() {
  const { wid, toast } = usePlatform();
  const load = useLoad(() => (wid ? api.members(wid) : Promise.resolve([] as Member[])), [wid]);
  const [user, setUser] = useState("");
  const [role, setRole] = useState("editor");

  const { run, running } = useAction(async () => {
    if (!wid) return;
    if (!user.trim()) { toast("请填写成员标识，例如邮箱或工号", "err"); return; }
    await api.addMember(wid, user.trim(), role);
    toast(`已把「${user.trim()}」加入工作空间（${ROLE_LABEL[role]}）`, "ok");
    setUser("");
    load.reload();
  }, [wid, user, role]);

  return (
    <Card title="成员与角色" sub="当前版本记录成员与角色，作为后续权限校验的边界；不会改变已有数据的可见性。"
          aside={<Tag kind="plain">{load.data?.length ?? 0} 人</Tag>}>
      {load.loading && <Loading />}
      {!load.loading && !load.data?.length && (
        <Empty title="还没有登记成员" hint="先登记一个负责人，再按需加编辑者与只读者。" />
      )}
      {!!load.data?.length && (
        <TableWrap auto>
          <table>
            <thead><tr><th>成员</th><th>角色</th><th>操作</th></tr></thead>
            <tbody>
              {load.data.map(m => (
                <tr key={m.user}>
                  <td className="nowrap mono">{m.user}</td>
                  <td className="nowrap"><Tag kind={m.role === "owner" ? "ok" : "plain"}>{ROLE_LABEL[m.role] || m.role}</Tag></td>
                  <td className="nowrap muted small">
                    {m.role === "owner" ? "记录为所有者" : "权限由服务端策略决定"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableWrap>
      )}
      <form className="inline-create wrap" onSubmit={e => { e.preventDefault(); void run(); }}>
        <TextInput value={user} placeholder="成员标识，如 alice@example.com" aria-label="成员标识"
                   onChange={e => setUser(e.target.value)} />
        <Select value={role} onChange={e => setRole(e.target.value)} aria-label="角色">
          <option value="owner">所有者</option>
          <option value="editor">编辑者</option>
          <option value="viewer">只读者</option>
        </Select>
        <Btn type="submit" size="sm" busy={running}><Plus size={13} /> 添加成员</Btn>
      </form>
      <p className="muted small">
        角色决定可执行动作，不决定读范围：工作空间内成员可见全部对象；v0.3 不做对象级 ACL。所有者管理成员与工作空间，编辑者可以改本体、能力与应用，只读者只能查看与提问。
        当前本地回环模式缺省 actor 是 admin，界面上的成员角色只在显式传入 user 或令牌模式下生效；服务端始终按工作空间角色校验写操作。对象级 ACL 不在 v0.3 范围。
      </p>
    </Card>
  );
}

function Health() {
  const { wid, completeness, objectTypes, relationTypes } = usePlatform();
  const load = useLoad(() => api.health(), []);
  if (load.loading && !load.data) return <Loading />;
  const h = load.data;
  if (!h) return <Empty title="后端未响应" hint="确认 python -m onto_platform.interfaces.api 正在运行。" />;

  const yes = (v: boolean) => <Tag kind={v ? "ok" : "warn"}>{v ? "正常" : "需注意"}</Tag>;
  const llmOk = !!h.llm_configured && !!h.llm_provider && h.llm_provider !== "none";
  return (
    <>
      <TableWrap auto>
        <table>
          <thead><tr><th>检查项</th><th>结果</th><th>操作</th></tr></thead>
          <tbody>
            <tr><td className="nowrap">版本</td><td className="wrap">{h.version}</td><td>{yes(true)}</td></tr>
            <tr><td className="nowrap">接口版本</td><td className="wrap">{h.api_version ? `v${h.api_version}` : "未知（请重启 onto-api）"}</td><td>{yes((h.api_version || 0) >= 2)}</td></tr>
            <tr><td className="nowrap">接口能力</td><td className="wrap">{h.features?.length ?? 0} 项</td><td>{yes(!!h.features?.length)}</td></tr>
            <tr><td className="nowrap">定义存储</td><td className="wrap">{h.backend || "memory"}</td><td>{yes(true)}</td></tr>
            <tr><td className="nowrap">运行时状态存储</td><td className="wrap">{h.runtime_store || "未返回"}</td><td>{yes(!!h.runtime_store && h.runtime_store !== "memory")}</td></tr>
            <tr><td className="nowrap">模型服务</td><td className="wrap">{h.llm_provider || "none"}</td><td>{yes(llmOk)}</td></tr>
            <tr><td className="nowrap">前端控制台</td><td className="wrap">{h.console === "react" ? "React 构建版" : "旧版单文件"}</td><td>{yes(h.console === "react")}</td></tr>
          </tbody>
        </table>
      </TableWrap>
      <p className="muted small">运行时状态存储如果是 memory，进程重启后业务状态会清空；演练环境正常，生产要换持久化存储。</p>

      {completeness && wid && (
        <>
          <h2 className="h4">这个工作空间走到哪一步了</h2>
          <div className="chips">
            <span className="chip on">对象类型 {objectTypes.length}</span>
            <span className="chip on">关系类型 {relationTypes.length}</span>
            <span className="chip">能力 {completeness.capabilities}（已发布 {completeness.published_capabilities}）</span>
            <span className="chip">应用 {completeness.applications}（已发布 {completeness.published_applications}）</span>
            {completeness.suggestions.map(s => <span key={s} className="chip">{s}</span>)}
          </div>
        </>
      )}
    </>
  );
}

function Audit() {
  const { wid, toast, params, go } = usePlatform();
  const [limit, setLimit] = useState("30");
  const [fetched, setFetched] = useState("30");
  const [hideRoutine, setHideRoutine] = useState(true);
  const focus = params.focus || "";
  const load = useLoad(
    () => (wid ? api.audit(
      wid, Number(fetched) || 30,
      hideRoutine ? ROUTINE_AUDIT_ACTIONS : [],
    ) : Promise.resolve([] as AuditEvent[])),
    [wid, fetched, hideRoutine],
  );
  const events = load.data || [];
  const focusMatched = !!focus && events.some(entry => auditFocusKey(entry) === focus);
  useEffect(() => {
    if (!focus || !load.data) return;
    document.querySelector('[data-audit-focus="true"]')?.scrollIntoView({block: "center"});
  }, [focus, load.data]);
  const exportJson = () => {
    if (!events.length) { toast("还没有可导出的记录", "warn"); return; }
    const blob = new Blob([JSON.stringify(events, null, 2)], { type: "application/json;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `audit-${wid || "workspace"}-${new Date().toISOString().slice(0, 10)}.json`;
    document.body.appendChild(a);
    a.click();
    a.remove();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
    toast(`已导出 ${events.length} 条操作记录`, "ok");
  };
  return (
    <>
      <form className="inline-create" onSubmit={e => { e.preventDefault(); setFetched(limit); load.reload(); }}>
        <TextInput className="w-xs" type="number" min={10} max={500} value={limit} aria-label="读取条数"
                   onChange={e => setLimit(e.target.value)} />
        <Btn type="submit" size="sm" busy={load.loading}>读取最近操作</Btn>
        <Btn type="button" size="sm" variant="subtle" onClick={exportJson} disabled={!events.length}>导出 JSON</Btn>
        <label className="flow-label">
          <input type="checkbox" checked={hideRoutine}
                 onChange={e => setHideRoutine(e.target.checked)} />
          隐藏系统自动周期
        </label>
      </form>
      <p className="muted small">
        {hideRoutine
          ? "默认隐藏 controller.cycle 调度周期，保留用户操作与审计证据；取消勾选可查看全部周期。"
          : "正在显示系统自动周期（controller.cycle）记录。"}
      </p>
      {!events.length && <Empty title="暂无操作记录" hint="做过定义、同步或执行之后，这里会有痕迹。" />}
      {!!focus && !load.loading && (
        <div className={"banner " + (focusMatched ? "info" : "warn")} data-audit-focus-note>
          {focusMatched
            ? "已从工作台定位到指定操作记录。"
            : `当前读取的最近 ${events.length} 条操作记录中没有找到指定记录；它可能更早，请增大读取条数后重试。`}
          <div className="btn-row">
            <Btn size="sm" variant="subtle" onClick={() => go("settings", { tab: "audit" })}>清除定位</Btn>
          </div>
        </div>
      )}
      {!!events.length && (
        <TableWrap>
          <table>
            <thead><tr><th>时间</th><th>操作者</th><th>动作</th><th className="wrap">对象</th><th className="wrap">细节</th></tr></thead>
            <tbody>
              {events.map((e, i) => (
                <tr key={i} data-audit-focus={focus && auditFocusKey(e) === focus ? "true" : undefined}
                    className={focus && auditFocusKey(e) === focus ? "row-focus" : undefined}>
                  <td className="nowrap mono">{fmtTime(e.ts)}</td>
                  <td className="nowrap">{e.actor}</td>
                  <td className="nowrap">
                    <span title={e.action}>{auditActionLabel(e.action)}</span>
                    {auditActionLabel(e.action) !== e.action
                      && <div className="muted mono small">{e.action}</div>}
                  </td>
                  <td className="wrap">{e.target}</td>
                  <td className="wrap"><ValueView value={e.detail || {}} compact /></td>
                </tr>
              ))}
            </tbody>
          </table>
        </TableWrap>
      )}
      <p className="muted small">操作记录只追加，不提供界面删除；需要留存证据时从这里导出。</p>
    </>
  );
}

function About() {
  const load = useLoad(() => api.health(), []);
  const h = load.data;
  return (
    <>
      <dl className="kv">
        <div className="kv-pair"><dt>平台</dt><dd>OntoPlatform · 业务世界平台 v{h?.version || "0.3.0"}</dd></div>
        <div className="kv-pair"><dt>前端</dt><dd>React + TypeScript + Vite，构建产物由 Python 后端直接托管</dd></div>
        <div className="kv-pair"><dt>启动</dt><dd className="mono">python -m onto_platform.interfaces.api（一条命令，运行时不需要 Node）</dd></div>
        <div className="kv-pair"><dt>快捷键</dt><dd>Ctrl/⌘ + K 打开命令面板与「问一问」 · Esc 关闭抽屉与弹窗</dd></div>
        <div className="kv-pair"><dt>设计依据</dt><dd>design.txt §41 前端信息架构 / §42 前端设计原则</dd></div>
      </dl>
      {!h && <Empty title="后端未响应" hint="确认服务正在运行，然后点上方状态灯重试。" />}
    </>
  );
}
