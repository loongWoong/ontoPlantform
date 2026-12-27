import { lazy, Suspense, Component, useEffect, useRef, useState, type ComponentType, type ReactNode } from "react";
import {
  CaretRight, Command as CommandIcon, Graph, MagnifyingGlass,
  SidebarSimple, Sparkle, SquaresFour,
} from "@phosphor-icons/react";
import { api } from "./api";
import { LS, PlatformProvider, useAction, usePlatform } from "./store";
import { Btn, Select, Tag, Loading } from "./ui";
import { AiDrawer } from "./views/AiDrawer";
import { CommandPalette } from "./CommandPalette";
import { NAV, PAGE_LABEL } from "./nav";
import { topModal } from "./lib/modal";
import { Workbench } from "./views/Workbench";
const OntologyView = lazy(async () => ({default: (await import("./views/Ontology")).OntologyView}));
const DataView = lazy(async () => ({default: (await import("./views/Data")).DataView}));
const CapabilityView = lazy(async () => ({default: (await import("./views/Capability")).CapabilityView}));
const ApplicationView = lazy(async () => ({default: (await import("./views/Application")).ApplicationView}));
const StateView = lazy(async () => ({default: (await import("./views/StateBrowser")).StateView}));
const MetricsView = lazy(async () => ({default: (await import("./views/MetricsView")).MetricsView}));
const SmartUIView = lazy(async () => ({default: (await import("./views/SmartUI")).SmartUIView}));
const AIView = lazy(async () => ({default: (await import("./views/AIView")).AIView}));
const AssistantView = lazy(async () => ({default: (await import("./views/Assistant")).AssistantView}));
const SettingsView = lazy(async () => ({default: (await import("./views/Settings")).SettingsView}));
const SecurityView = lazy(async () => ({default: (await import("./views/Security")).SecurityView}));

const TaskCenter = lazy(() => import("./views/TaskCenter"));
const OperationsView = lazy(async () => ({default: (await import("./views/Operations")).OperationsView}));

const VIEWS: Record<string, ComponentType> = {
  workbench: Workbench,
  tasks: TaskCenter,
  ontology: OntologyView,
  data: DataView,
  capability: CapabilityView,
  application: ApplicationView,
  state: StateView,
  metrics: MetricsView,
  smartui: SmartUIView,
  aiview: AIView,
  operations: OperationsView,
  assistant: AssistantView,
  settings: SettingsView,
  security: SecurityView,
};

export default function App() {
  return (
    <ErrorBoundary>
      <PlatformProvider>
        <Shell />
      </PlatformProvider>
    </ErrorBoundary>
  );
}

/** 渲染期异常不该整站白屏：兜底成可读的错误 + 重载入口。 */
class ErrorBoundary extends Component<{ children: ReactNode }, { err: Error | null }> {
  state = { err: null as Error | null };
  static getDerivedStateFromError(err: Error) { return { err }; }
  componentDidCatch(error: Error, info: { componentStack?: string | null }) {
    console.error("界面渲染异常", error, info.componentStack || "");
  }
  render() {
    if (!this.state.err) return this.props.children;
    return (
      <div className="fatal">
        <div className="page-kicker">Console error</div>
        <h1>界面出错了</h1>
        <p className="muted">{String(this.state.err.message || this.state.err)}</p>
        <div className="btn-row">
          <Btn onClick={() => location.reload()}>重新加载</Btn>
          <Btn variant="subtle" onClick={() => this.setState({ err: null })}>就地重试</Btn>
        </div>
      </div>
    );
  }
}

function TokenGate() {
  const { authMode, token, setToken, online } = usePlatform();
  const [draft, setDraft] = useState("");
  const [error, setError] = useState("");
  const primaryRef = useRef<HTMLInputElement>(null);
  useEffect(() => {
    if (online && (authMode === "token" || authMode === "token+session") && !token) {
      const timer = window.setTimeout(() => primaryRef.current?.focus(), 0);
      return () => window.clearTimeout(timer);
    }
    return undefined;
  }, [authMode, online, token]);
  if (token || (online && authMode !== "token" && authMode !== "token+session")) return null;
  const submit = async () => {
    const next = draft.trim();
    if (!next) { setError("请输入部署时设置的 ONTO_API_TOKEN"); return; }
    try {
      const res = await fetch("/api/workspaces", {
        headers: { Accept: "application/json", Authorization: `Bearer ${next}` },
      });
      if (!res.ok) throw new Error(`令牌验证失败（HTTP ${res.status}）`);
      setToken(next);
      setDraft("");
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "令牌验证失败");
    }
  };
  if (!online && !token && !["token", "token+session"].includes(authMode)) return null;
  return (
    <div className="fatal" role="dialog" aria-label="访问令牌">
      <div className="page-kicker">Secure deployment</div>
      <h1>输入访问令牌</h1>
      <p className="muted">Docker / 局域网部署需要 Bearer 访问令牌。令牌只保存在当前标签页的 sessionStorage。</p>
      <div className="inline-create wrap">
        <input type="password" autoComplete="off" aria-label="访问令牌" value={draft}
               ref={primaryRef} placeholder="ONTO_API_TOKEN"
               onChange={e => setDraft(e.target.value)} />
        <Btn onClick={submit}>验证并进入</Btn>
      </div>
      {error && <p role="alert" className="muted">{error}</p>}
    </div>
  );
}

function Shell() {
  const { nav, wid, workspaceName, go, params, setAiOpen, aiOpen } = usePlatform();
  const [collapsed, setCollapsed] = useState(() => localStorage.getItem(LS.collapsed) === "1");
  const [palette, setPalette] = useState(false);
  const [navOpen, setNavOpen] = useState(false);
  const routeRef = useRef({ nav, wid });
  const View = VIEWS[nav] || Workbench;
  const needsWorkspace = nav !== "workbench" && nav !== "settings";

  useEffect(() => { localStorage.setItem(LS.collapsed, collapsed ? "1" : "0"); }, [collapsed]);
  useEffect(() => { setNavOpen(false); }, [nav]);
  useEffect(() => {
    const page = PAGE_LABEL[nav] || "";
    document.title = [page, workspaceName, "OntoPlatform"].filter(Boolean).join(" · ");
  }, [nav, workspaceName]);
  useEffect(() => {
    if (!navOpen) return;
    const side = document.querySelector<HTMLElement>(".side");
    const focusables = () => side ? Array.from(side.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), ' +
      'select:not([disabled]), textarea:not([disabled]), ' +
      '[tabindex]:not([tabindex="-1"])'
    )).filter(el => el.offsetParent !== null) : [];
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement : null;
    const current = document.querySelector<HTMLElement>(
      ".side .nav-item[aria-current='page']") || focusables()[0];
    current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key !== "Tab") return;
      const items = focusables();
      if (!items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !side?.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || !side?.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => {
      window.removeEventListener("keydown", onKey);
      previousFocus?.focus?.();
    };
  }, [navOpen]);
  useEffect(() => {
    // A hash-only route change keeps the old page's scroll position; start
    // the next page at its heading. Audit focus links scroll to their row
    // after loading instead, so do not reset over that explicit target.
    if (!params.focus) window.scrollTo(0, 0);
  }, [nav, wid]);                         // params focus intentionally read at transition
  useEffect(() => {
    const previous = routeRef.current;
    routeRef.current = { nav, wid };
    if (previous.nav === nav && previous.wid === wid) return;
    const active = document.activeElement instanceof HTMLElement
      ? document.activeElement : null;
    const fromSidebar = active === document.body
      || !!active?.closest(".side")
      || !!active?.closest(".nav-burger")
      || !!active?.closest("#main-content");
    if (!fromSidebar || topModal() || params.focus) return;
    const frame = window.requestAnimationFrame(() => {
      if (topModal() || params.focus) return;
      const heading = document.querySelector<HTMLElement>(
        "#main-content h1, #main-content h2");
      if (!heading) return;
      if (!heading.hasAttribute("tabindex")) heading.setAttribute("tabindex", "-1");
      heading.focus({ preventScroll: true });
    });
    return () => window.cancelAnimationFrame(frame);
  }, [nav, wid]);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const mod = e.metaKey || e.ctrlKey;
      const top = topModal();
      const commandOpen = top?.classList.contains("cmdk-scrim") === true;
      if (mod && e.key.toLowerCase() === "k" && (!top || commandOpen)) {
        e.preventDefault(); setPalette(p => !p);
      }
      if (e.key === "Escape" && !top) setNavOpen(false);
      if (mod || e.altKey) return;
      const target = e.target instanceof HTMLElement ? e.target : null;
      const focusedTab = target?.closest<HTMLElement>('[role="tab"]') || null;
      const list = focusedTab?.closest<HTMLElement>('[role="tablist"]')
        || (target?.getAttribute("role") === "tablist" ? target : null);
      if (!list) return;
      if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(e.key)) return;
      const tabs = Array.from(list.querySelectorAll<HTMLElement>('[role="tab"]'))
        .filter(item => item.closest('[role="tablist"]') === list
          && !item.hasAttribute("disabled"));
      const tab = focusedTab
        || tabs.find(item => item.getAttribute("aria-selected") === "true")
        || tabs[0];
      if (!tab) return;
      const index = tabs.indexOf(tab);
      if (index < 0) return;
      const next = e.key === "ArrowLeft" ? (index - 1 + tabs.length) % tabs.length
        : e.key === "ArrowRight" ? (index + 1) % tabs.length
        : e.key === "Home" ? 0 : tabs.length - 1;
      e.preventDefault();
      tabs[next].focus();
      tabs[next].click();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    // Every tablist is one Tab stop: the selected tab (or the first usable
    // one) is reachable, and the arrow keys move between the rest.
    const syncTabs = () => {
      document.querySelectorAll<HTMLElement>('[role="tablist"]').forEach(list => {
        const tabs = Array.from(list.querySelectorAll<HTMLElement>('[role="tab"]'))
          .filter(item => item.closest('[role="tablist"]') === list);
        if (!tabs.length) return;
        const selected = tabs.find(tab => tab.getAttribute("aria-selected") === "true"
          && !tab.hasAttribute("disabled"))
          || tabs.find(tab => !tab.hasAttribute("disabled"))
          || tabs[0];
        tabs.forEach(tab => {
          const next = tab === selected ? 0 : -1;
          if (tab.tabIndex !== next) tab.tabIndex = next;
        });
      });
    };
    const observer = new MutationObserver(syncTabs);
    observer.observe(document.body, {
      subtree: true, childList: true, attributes: true,
      attributeFilter: ["aria-selected", "disabled"],
    });
    syncTabs();
    return () => observer.disconnect();
  }, []);

  return (
    <>
    <TokenGate />
    <div className={"app" + (collapsed ? " nav-collapsed" : "") + (navOpen ? " nav-open" : "")}>
      <a className="skip-link" href="#main-content">跳到主内容</a>
      {navOpen && <button type="button" className="nav-scrim" aria-label="关闭导航" onClick={() => setNavOpen(false)} />}
      <SideNav collapsed={collapsed} toggle={() => setCollapsed(c => !c)}
               onNavigate={() => setNavOpen(false)} />
      <div className="main">
        <TopBar navOpen={navOpen} onMenu={() => setNavOpen(o => !o)}
                onSearch={() => setPalette(true)} />
        <main className="content" id="main-content">
          {needsWorkspace && !wid ? (
            <div className="card narrow-card">
              <div className="page-kicker">Workspace required</div>
              <h2 className="card-lead">还没有选择工作空间</h2>
              <p className="card-sub card-lead-sub">
                工作空间是一套独立的业务世界，包含本体、数据、能力与应用。先在工作台创建或切换一个。
              </p>
              <div className="btn-row">
                <Btn onClick={() => go("workbench")}>去工作台</Btn>
                <Btn variant="subtle" onClick={() => go("settings", { tab: "workspace" })}>管理工作空间</Btn>
              </div>
            </div>
          ) : (
            <div key={JSON.stringify([wid, nav, nav==="ontology"?"":params.type, params.app])} className="flow-root">
              {params.type && nav !== "workbench" && <div className="flow-context">
                <Btn size="sm" variant="link" onClick={() => go("workbench",{type:params.type})}>返回对象工作台</Btn>
                <CaretRight/> <b>{params.type}</b>
                <Btn size="sm" variant="subtle" onClick={() => go(nav)}>清除对象范围</Btn>
              </div>}
              <Suspense fallback={<Loading/>}><View /></Suspense>
            </div>
          )}
        </main>
      </div>

      <button type="button" className="ai-fab" onClick={() => setAiOpen(true)} title="问一问（在命令面板里也可以）">
        <Sparkle size={15} weight="fill" aria-hidden="true" /> 问一问
      </button>
      {aiOpen && <AiDrawer />}
      <CommandPalette open={palette} onClose={() => setPalette(false)} />
    </div>
    </>
  );
}

function SideNav({ collapsed, toggle, onNavigate }: {
  collapsed: boolean; toggle: () => void; onNavigate: () => void;
}) {
  const { nav, go, workspaceName, wid, objectTypes, completeness } = usePlatform();
  return (
    <aside className="side" aria-label="平台导航">
      <div className="brand">
        <span className="brand-mark" aria-hidden="true">
          <Graph size={17} weight="bold" />
        </span>
        {!collapsed && (
          <span className="brand-text">
            <b>OntoPlatform</b>
            <em>业务世界控制台</em>
          </span>
        )}
      </div>

      <nav id="primary-nav" aria-label="主导航">
        {NAV.map((g, i) => (
          <div key={i}>
            {!!g.group && !collapsed && <div className="nav-group">{g.group}</div>}
            {g.items.map(it => {
              const missingOntology = it.id === "ontology" && completeness?.object_types === 0;
              return (
                <button key={it.id} type="button" className="nav-item" data-active={nav === it.id}
                        onClick={() => { onNavigate(); go(it.id); }} title={collapsed ? it.label : undefined}
                        aria-current={nav === it.id ? "page" : undefined}>
                  <span className="nav-ico" aria-hidden="true">{it.icon}</span>
                  {!collapsed && <span className="nav-label">{it.label}</span>}
                  {!collapsed && it.id === "state" && objectTypes.length > 0 && (
                    <span className="nav-count">{objectTypes.length}</span>
                  )}
                  {!collapsed && missingOntology && <span className="nav-dot" title="还没有定义对象类型" />}
                </button>
              );
            })}
          </div>
        ))}
      </nav>

      <div className="side-foot">
        {!collapsed && (
          <button type="button" className="ws-chip" onClick={() => go("settings", { tab: "workspace" })}
                  title="切换或管理工作空间">
            <span>当前工作空间</span>
            <b>{workspaceName || "未选择"}</b>
            <span>{wid ? wid : "先在工作台创建"}</span>
          </button>
        )}
        {!collapsed && completeness && (
          <div className="side-completeness">
            对象类型 {completeness.object_types} · 关系 {completeness.relation_types} · 能力 {completeness.capabilities}
          </div>
        )}
        <button type="button" className="nav-collapse" onClick={toggle}
                aria-label={collapsed ? "展开导航" : "收起导航"}>
          <SidebarSimple size={14} aria-hidden="true" />
        </button>
      </div>
    </aside>
  );
}

function TopBar({ onMenu, onSearch, navOpen }: {
  onMenu: () => void; onSearch: () => void; navOpen: boolean;
}) {
  const { nav, workspaces, wid, setWorkspace, online, version, llm, llmReady, toast, setAiOpen } = usePlatform();
  const { run, running } = useAction(async () => {
    const h = await api.health();
    toast(
      h.llm_provider && h.llm_provider !== "none" ? `服务正常，模型走 ${h.llm_provider}` : "服务正常，未配置模型服务",
      h.llm_provider && h.llm_provider !== "none" ? "ok" : "warn",
    );
  }, []);

  const llmText = llm.mode === "demo" ? "演示模式"
    : llm.mode === "openai" ? (llm.model || "工作空间模型")
    : llmReady ? "平台默认模型" : "未配模型";
  const llmOk = llm.mode !== "platform" || llmReady;

  return (
    <header className="top">
      <button type="button" className="nav-burger" onClick={onMenu}
              aria-label={navOpen ? "关闭导航" : "打开导航"}
              aria-expanded={navOpen} aria-controls="primary-nav">
        <SquaresFour size={17} />
      </button>
      <label className="top-ws" htmlFor="ws-select">工作空间</label>
      <Select id="ws-select" className="w-lg" value={wid || ""} disabled={!workspaces.length}
              onChange={e => void setWorkspace(e.target.value)} aria-label="当前工作空间">
        {workspaces.length === 0 && <option value="">（还没有工作空间）</option>}
        {workspaces.map(w => <option key={w.id} value={w.id}>{w.name}</option>)}
      </Select>
      <span className="top-page">
        {PAGE_LABEL[nav] || ""}
        <CaretRight size={10} className="crumb-caret" aria-hidden="true" />
      </span>
      <span className="grow" />
      <button type="button" className="top-search" onClick={onSearch} title="打开命令面板">
        <MagnifyingGlass size={14} aria-hidden="true" />
        <span>搜索与命令</span>
        <kbd aria-hidden="true"><CommandIcon size={9} className="kbd-ico" /> K</kbd>
      </button>
      <button type="button" className="mobile-assistant" aria-label="问一问" onClick={() => setAiOpen(true)}>
        <Sparkle size={16} aria-hidden="true"/>
      </button>
      <button type="button" className="brand-mini" onClick={() => void run()} disabled={running}
              title="点击重新检查服务连接">
        <span className={"status-dot" + (online ? "" : " off")} />
        {online ? `v${version}` : "服务不可达"}
        <Tag kind={llmOk ? "ok" : "warn"}>{llmText}</Tag>
      </button>
    </header>
  );
}

/** 供命令面板复用的导航元数据。 */
export function navItems(): { id: string; label: string; icon: ReactNode }[] {
  return NAV.flatMap(g => g.items);
}
