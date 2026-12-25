/** 展示原语：所有页面的排版、间距、表单、表格、抽屉都只用这里的组件。
 *  视觉规则：1px 结构线、无渐变、无重阴影、标签常驻、表格永远可横滚。 */
import {
  Children, cloneElement, isValidElement, useEffect, useId, useRef, useState,
  type ReactElement, type ReactNode, type SelectHTMLAttributes,
  type InputHTMLAttributes, type TextareaHTMLAttributes, type ButtonHTMLAttributes,
} from "react";
import { Check, Copy, WarningCircle } from "@phosphor-icons/react";
import type { AgentStep, Obj, PropertySpec } from "./api";
import { usePlatform } from "./store";
import { ValueView } from "./components/ValueView";
import { isTopModal } from "./lib/modal";

/* ---------------- 数据加载 ---------------- */
export function useLoad<T>(loader: () => Promise<T>, deps: unknown[], label = "加载中") {
  const [data, setData] = useState<T | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [nonce, setNonce] = useState(0);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => {
    let cancelled = false;
    setLoading(true); setError(null);
    loader()
      .then(d => { if (!cancelled && alive.current) { setData(d); setLoading(false); } })
      .catch(e => { if (!cancelled && alive.current) { setError(e?.message || String(e)); setLoading(false); } });
    return () => { cancelled = true; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [...deps, nonce]);
  return { data, error, loading, reload: () => setNonce(n => n + 1), label };
}

/* ---------------- 页头 ---------------- */
export function PageHead({ kicker, title, desc, actions, meta }: {
  kicker?: ReactNode; title: ReactNode; desc?: ReactNode;
  actions?: ReactNode; meta?: ReactNode;
}) {
  return (
    <header className="page-head">
      <div className="page-head-main">
        {kicker && <div className="page-kicker">{kicker}</div>}
        <h1>{title}</h1>
        {desc && <p className="page-desc">{desc}</p>}
        {meta && <div className="page-meta">{meta}</div>}
      </div>
      {actions && <div className="page-actions">{actions}</div>}
    </header>
  );
}

/* ---------------- 布局 ---------------- */
export function Card({ title, sub, aside, children, tight, tone, id }: {
  title?: ReactNode; sub?: ReactNode; aside?: ReactNode; children: ReactNode;
  tight?: boolean; tone?: "sunken" | "green" | "amber" | "red" | "blue"; id?: string;
}) {
  return (
    <section className="card" id={id} data-tight={tight ? "true" : undefined} data-tone={tone}>
      {(title || aside) && (
        <div className="card-head">
          <div className="card-head-main">
            {title && <h2 className="card-title">{title}</h2>}
            {sub && <p className="card-sub">{sub}</p>}
          </div>
          {aside && <div className="card-aside">{aside}</div>}
        </div>
      )}
      {children}
    </section>
  );
}

export function Section({ title, children, aside }: { title: ReactNode; children: ReactNode; aside?: ReactNode }) {
  return (
    <>
      <div className="h4-row">
        <h3 className="h4">{title}</h3>
        {aside}
      </div>
      {children}
    </>
  );
}

export function Collapsible({ label, children, defaultOpen = false }: {
  label: ReactNode; children: ReactNode; defaultOpen?: boolean;
}) {
  return (
    <details className="collapse" open={defaultOpen}>
      <summary>{label}</summary>
      <div className="collapse-body">{children}</div>
    </details>
  );
}

export function Stat({ label, value, foot, tone, unit }: {
  label: ReactNode; value: ReactNode; foot?: ReactNode;
  tone?: "sunken" | "green" | "amber" | "red" | "blue"; unit?: ReactNode;
}) {
  return (
    <div className="stat" data-tone={tone}>
      <span className="stat-label">{label}</span>
      <span className="stat-value">{value}{unit && <small>{unit}</small>}</span>
      {foot && <span className="stat-foot">{foot}</span>}
    </div>
  );
}

/** 极简折线：只画真实样本，不画网格与坐标轴。 */
export function Sparkline({ points, width = 220, height = 46, tone = "ink" }: {
  points: number[]; width?: number; height?: number; tone?: "ink" | "green" | "red";
}) {
  const values = points.filter(v => Number.isFinite(v));
  if (values.length < 2) return <span className="muted mono">样本不足</span>;
  const min = Math.min(...values), max = Math.max(...values);
  const span = max - min || 1;
  const step = width / (values.length - 1);
  const coords = values.map((v, i) => `${(i * step).toFixed(1)},${(height - 4 - ((v - min) / span) * (height - 8)).toFixed(1)}`);
  const stroke = tone === "green" ? "#3d6744" : tone === "red" ? "#98372e" : "#1a1814";
  return (
    <svg viewBox={`0 0 ${width} ${height}`} width={width} height={height} role="img" aria-label="趋势折线">
      <polyline points={coords.join(" ")} fill="none" stroke={stroke} strokeWidth="1.4"
                strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** 一条 4px 的比率条，用于 SLO / 完成度；轨道只做底，不抢视觉。 */
export function Meter({ value, max = 1, tone }: {
  value: number; max?: number; tone?: "ok" | "warn" | "err";
}) {
  const pct = Math.max(0, Math.min(1, max ? value / max : 0)) * 100;
  return <span className={`meter${tone ? " " + tone : ""}`}><span style={{ width: `${pct}%` }} /></span>;
}

/* ---------------- 表单 ---------------- */
/** 控件没写 aria-label 时，用字段标签兜底 –– 屏幕阅读器与探针都只认常驻标签。 */
function labelControls(children: ReactNode, label: string, autoId: string,
                        describedBy = "", invalid = false) {
  let firstId: string | undefined;
  const content = Children.map(children, (c: ReactNode, index) => {
    if (!isValidElement(c)) return c;
    const el = c as ReactElement<Record<string, unknown>>;
    const p = el.props || {};
    if (el.type !== TextInput && el.type !== Select && el.type !== Area) return c;
    const props: Record<string, unknown> = {};
    if (!p["aria-label"] && label) props["aria-label"] = label;
    if (!p.id) props.id = index === 0 ? autoId : `${autoId}-${index}`;
    if (describedBy) {
      props["aria-describedby"] = [p["aria-describedby"], describedBy]
        .filter(Boolean).join(" ");
    }
    if (invalid && p["aria-invalid"] === undefined) props["aria-invalid"] = true;
    const id = p.id || props.id;
    if (!firstId && typeof id === "string") firstId = id;
    return Object.keys(props).length ? cloneElement(el, props) : c;
  });
  return { content, firstId };
}

export function Field({ label, hint, error, children, top }: {
  label: ReactNode; hint?: ReactNode; error?: ReactNode; children: ReactNode; top?: boolean;
}) {
  const autoId = useId();
  const labelText = typeof label === "string" ? label : "";
  const hintId = `${autoId}-hint`;
  const errorId = `${autoId}-error`;
  const describedBy = [hint ? hintId : "", error ? errorId : ""]
    .filter(Boolean).join(" ");
  const { content, firstId } = labelControls(
    children, labelText, autoId, describedBy, !!error);
  return (
    <div className={"field" + (top ? " field-top" : "")}>
      <label htmlFor={firstId}>{label}</label>
      <div className="field-ctl">{content}</div>
      {error && <span id={errorId} className="field-error" role="alert">{error}</span>}
      {hint && <span id={hintId} className="field-hint">{hint}</span>}
    </div>
  );
}

type BtnProps = ButtonHTMLAttributes<HTMLButtonElement> & {
  variant?: "primary" | "subtle" | "tint" | "link" | "danger";
  size?: "md" | "sm";
  busy?: boolean;
};
export function Btn({ variant = "primary", size = "md", busy, children, ...rest }: BtnProps) {
  const cls = [
    variant === "primary" && "primary",
    variant === "subtle" && "subtle",
    variant === "tint" && "tint",
    variant === "link" && "link",
    variant === "danger" && "danger",
    size === "sm" && "sm",
  ].filter(Boolean).join(" ");
  return (
    <button type="button" className={cls} {...rest} disabled={rest.disabled || busy}
            aria-busy={busy || undefined}>
      {busy ? "处理中…" : children}
    </button>
  );
}

export function TextInput(props: InputHTMLAttributes<HTMLInputElement>) {
  return <input {...props} />;
}
export function Select(props: SelectHTMLAttributes<HTMLSelectElement>) {
  return <select {...props} />;
}
export function Area(props: TextareaHTMLAttributes<HTMLTextAreaElement>) {
  return <textarea {...props} />;
}

export function Tag({ kind = "", children }: { kind?: "" | "ok" | "warn" | "err" | "plain"; children: ReactNode }) {
  return <span className={"tag " + kind}>{children}</span>;
}

export const LIFECYCLE_LABEL: Record<string, string> = {
  draft: "草稿", validated: "已校验", published: "已发布", deprecated: "已废弃", none: "未创建",
};
export const KIND_LABEL: Record<string, string> = {
  static: "静态样例", sqlite: "数据库", rest: "接口",
  table: "表格", card: "卡片", chart: "图表", map: "地图",
  python: "脚本", workflow: "编排", agent: "智能目标",
};
export const labelOf = (map: Record<string, string>, v: string) => map[v] || v;

export function Empty({ title, hint, action }: { title: string; hint?: ReactNode; action?: ReactNode }) {
  return (
    <div className="empty">
      <b>{title}</b>
      {hint && <div>{hint}</div>}
      {action && <div className="empty-act">{action}</div>}
    </div>
  );
}

export function Loading({ text = "加载中" }: { text?: string }) {
  return (
    <div className="loading" role="status" aria-label={text}>
      <span className="skeleton" style={{ flex: 1 }}>
        <span /><span /><span />
      </span>
    </div>
  );
}

export function Skeleton({ rows = 3 }: { rows?: number }) {
  return (
    <div className="skeleton" aria-hidden="true">
      {Array.from({ length: rows }, (_, i) => <span key={i} />)}
    </div>
  );
}

export function ErrorNote({ text, onRetry, retryLabel = "重试", tone = "err" }: {
  text: string; onRetry?: () => void; retryLabel?: string; tone?: "err" | "warn";
}) {
  return (
    <div className={`banner ${tone}`} role={tone === "err" ? "alert" : "status"}>
      <WarningCircle size={14} weight="bold" className="inline-icon" aria-hidden="true" />
      {text}
      {onRetry && <button type="button" className="link" onClick={onRetry}>{retryLabel}</button>}
    </div>
  );
}

/* ---------------- 表格 ---------------- */
export function TableWrap({ children, auto }: { children: ReactNode; auto?: boolean }) {
  return <div className={"tablewrap" + (auto ? " auto" : "")} tabIndex={0}>{children}</div>;
}

/** 属性列表：把 name:type 渲染成可换行的小代码块，避免把 JSX 当字符串拼接。 */
export type PropertyLike = { name?: string; type?: string; description?: string };

export function PropertyList({ properties, empty = "–" }: {
  properties?: Array<PropertyLike | string> | Record<string, PropertyLike> | null;
  empty?: string;
}) {
  const list = Array.isArray(properties) ? properties : Object.values(properties || {});
  if (!list.length) return <>{empty}</>;
  return (
    <span className="prop-list">
      {list.map((raw, i) => {
        const p: PropertyLike = typeof raw === "string" ? { name: raw } : (raw || {});
        const label = [p.name, p.type].filter(Boolean).join(":");
        return <code key={`${p.name || "prop"}-${i}`} title={p.description || label}>{label || "?"}</code>;
      })}
    </span>
  );
}

/** 对象表格：引用可点，长属性省略 + 悬浮全文；14 列也不会撑破页面 */
export function ObjectTable({ objects, onOpen }: { objects: Obj[]; onOpen?: (ref: string) => void }) {
  const { go } = usePlatform();
  const cols = Array.from(new Set(objects.flatMap(o => Object.keys(o.properties || {}))));
  if (!objects.length) return <Empty title="没有对象" hint="换个过滤条件，或先去「数据」页同步数据。" />;
  const open = (ref: string) => (onOpen ? onOpen(ref) : go("state", { ref }));
  return (
    <TableWrap>
      <table>
        <thead>
          <tr>
            <th>对象</th>
            {cols.map(c => <th key={c}>{c}</th>)}
            <th>操作</th>
          </tr>
        </thead>
        <tbody>
          {objects.map((o,index) => {
            const ref = `${o.type}/${o.id}`;
            return (
              <tr key={ref+":"+index}>
                <td className="nowrap">{o.read_only ? ref : <button type="button" className="link" onClick={() => open(ref)}>{ref}</button>}</td>
                {cols.map(c => {
                  const v = o.properties[c];
                  return (
                    <td key={c} className="wrap">
                      <ValueView value={v} field={c} compact limit={26} />
                    </td>
                  );
                })}
                <td className="nowrap">{o.read_only ? "外部只读" : <button type="button" className="link" onClick={() => open(ref)}>详情</button>}</td>
              </tr>
            );
          })}
        </tbody>
      </table>
    </TableWrap>
  );
}

/* ---------------- 抽屉 ---------------- */
export function Drawer({ title, sub, onClose, children, wide, footer }: {
  title: ReactNode; sub?: ReactNode; onClose: () => void; children: ReactNode; wide?: boolean; footer?: ReactNode;
}) {
  const { confirm } = usePlatform();
  const titleId = useId();
  const dialogRef = useRef<HTMLDivElement>(null);
  const dirtyRef = useRef(false);
  const closeRef = useRef<() => void>(() => {});
  const requestClose = () => {
    if (!dirtyRef.current) { onClose(); return; }
    confirm({
      title: "放弃未保存的修改？",
      body: <p className="muted">关闭后，当前表单里尚未保存的内容会丢失。</p>,
      confirmText: "放弃修改",
      danger: true,
      run: async () => { onClose(); },
    });
  };
  closeRef.current = requestClose;
  useEffect(() => {
    const previousFocus = document.activeElement instanceof HTMLElement
      ? document.activeElement : null;
    const root = dialogRef.current;
    const modalRoot = root?.closest<HTMLElement>('[role="dialog"][aria-modal="true"]');
    const snapshot = () => root ? Array.from(root.querySelectorAll<
      HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement
    >('input:not([disabled]):not([type="hidden"]), select:not([disabled]), textarea:not([disabled])'))
      .map(el => el instanceof HTMLInputElement
        && (el.type === "checkbox" || el.type === "radio")
        ? String(el.checked) : el.value).join("\u001f") : "";
    const initial = snapshot();
    const onEdit = () => { dirtyRef.current = snapshot() !== initial; };
    const body = root?.querySelector<HTMLElement>(".drawer-body");
    const onBodyClick = (e: Event) => {
      if (!(e.target instanceof Element) || !e.target.closest("button")) return;
      window.setTimeout(() => {
        if (root?.isConnected) dirtyRef.current = snapshot() !== initial;
      }, 0);
    };
    const focusables = () => root ? Array.from(root.querySelectorAll<HTMLElement>(
      'a[href], button:not([disabled]), input:not([disabled]), ' +
      'select:not([disabled]), textarea:not([disabled]), ' +
      '[tabindex]:not([tabindex="-1"])'
    )).filter(el => el.offsetParent !== null) : [];
    (focusables()[0] || root)?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (!isTopModal(modalRoot)) return;
      if (e.key === "Escape") {
        e.preventDefault();
        closeRef.current();
        return;
      }
      const items = focusables();
      if (e.key !== "Tab" || !items.length) return;
      const first = items[0];
      const last = items[items.length - 1];
      const active = document.activeElement;
      if (e.shiftKey && (active === first || !root?.contains(active))) {
        e.preventDefault();
        last.focus();
      } else if (!e.shiftKey && (active === last || !root?.contains(active))) {
        e.preventDefault();
        first.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    root?.addEventListener("input", onEdit);
    root?.addEventListener("change", onEdit);
    body?.addEventListener("click", onBodyClick);
    const previous = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      window.removeEventListener("keydown", onKey);
      root?.removeEventListener("input", onEdit);
      root?.removeEventListener("change", onEdit);
      body?.removeEventListener("click", onBodyClick);
      document.body.style.overflow = previous;
      previousFocus?.focus?.();
    };
  }, []);
  return (
    <div className="scrim" role="dialog" aria-modal="true" aria-labelledby={titleId}
         onClick={e => { if (e.target === e.currentTarget) requestClose(); }}>
      <div ref={dialogRef} tabIndex={-1} className={"drawer" + (wide ? " wide" : "")}>
        <div className="drawer-head">
          <div className="grow">
            <h2 id={titleId}>{title}</h2>
            {sub && <div className="muted">{sub}</div>}
          </div>
          <button type="button" className="subtle sm" onClick={requestClose}>关闭</button>
        </div>
        <div className="drawer-body">{children}</div>
        {footer && <div className="drawer-foot">{footer}</div>}
      </div>
    </div>
  );
}

/* ---------------- 推理链 ---------------- */
export function Timeline({ steps }: { steps: AgentStep[] }) {
  if (!steps.length) return <p className="muted">没有留下步骤记录。</p>;
  return (
    <ol className="timeline">
      {steps.map((st, i) => (
        <li key={i}>
          <div className="thought">
            <b>{String(i + 1).padStart(2, "0")}</b> {st.thought || "（这一步没有写想法）"}
          </div>
          <div className="mono muted">
            <Tag kind={typeof st.observation === "string"
              && st.observation.startsWith("tool error:") ? "err" : "plain"}>
              {st.action?.tool || "action"}
            </Tag>{" "}
            {JSON.stringify(st.action?.args ?? {})}
          </div>
          {typeof st.observation === "string"
            && st.observation.startsWith("tool error:") && (
            <div className="banner warn">工具调用失败：{st.observation}</div>
          )}
          {!!st.observation && (
            <pre className="obs">{typeof st.observation === "string"
              ? st.observation : JSON.stringify(st.observation, null, 2)}</pre>
          )}
        </li>
      ))}
    </ol>
  );
}

/* ---------------- 行编辑器 ---------------- */
export interface Row { a: string; b: string }
export function RowEditor({ rows, onChange, phA, phB, bKind, bOptions }: {
  rows: Row[];
  onChange: (rows: Row[]) => void;
  phA: string; phB: string;
  bKind?: "text" | "select";
  bOptions?: string[];
}) {
  const set = (i: number, patch: Partial<Row>) => onChange(rows.map((r, j) => (i === j ? { ...r, ...patch } : r)));
  return (
    <div className="rows-edit">
      {rows.map((r, i) => (
        <div className="r" key={i}>
          <input value={r.a} placeholder={phA} aria-label={phA}
                 onChange={e => set(i, { a: e.target.value })} />
          {bKind === "select" ? (
            <select value={r.b} aria-label={phB} onChange={e => set(i, { b: e.target.value })}>
              {(bOptions || ["string"]).map(o => <option key={o} value={o}>{o}</option>)}
            </select>
          ) : (
            <input value={r.b} placeholder={phB} aria-label={phB}
                   onChange={e => set(i, { b: e.target.value })} />
          )}
          <button type="button" className="subtle" aria-label="删除这一行"
                  onClick={() => onChange(rows.filter((_, j) => j !== i))}>×</button>
        </div>
      ))}
      <Btn variant="subtle" size="sm" onClick={() => onChange([...rows, { a: "", b: bKind === "select" ? (bOptions?.[0] || "string") : "" }])}>
        添加一行
      </Btn>
    </div>
  );
}

/* ---------------- 过滤行编辑器：属性 / 比较 / 值 ---------------- */
export const FILTER_OPS = [
  { v: "", label: "等于" },
  { v: "gt", label: "大于" },
  { v: "gte", label: "不小于" },
  { v: "lt", label: "小于" },
  { v: "lte", label: "不大于" },
  { v: "contains", label: "包含" },
  { v: "in", label: "属于" },
];
export interface FilterRow { prop: string; op: string; value: string }
export function FilterRowEditor({ rows, onChange, properties, propPh = "属性名" }: {
  rows: FilterRow[]; onChange: (r: FilterRow[]) => void; propPh?: string; properties?:Record<string, PropertySpec>;
}) {
  const set = (i: number, patch: Partial<FilterRow>) =>
    onChange(rows.map((r, j) => (i === j ? { ...r, ...patch } : r)));
  return (
    <div className="rows-edit">
      {rows.map((r, i) => {
        const prop=properties?.[r.prop];
        const options=prop?.enum?.length ? prop.enum : prop?.type==="boolean" ? [true,false]:[];
        return <div className="r filter" key={i}>
          {properties ? <select value={r.prop} aria-label="属性名" onChange={e=>set(i,{prop:e.target.value,value:"",op:""})}>
            <option value="">选择属性</option>
            {Object.entries(properties).map(([key,p])=><option key={key} value={key}>{key} · {p.description||p.type}</option>)}
          </select> : <input value={r.prop} placeholder={propPh} aria-label="属性名" onChange={e => set(i, { prop: e.target.value })} />}
          <select value={r.op} aria-label="比较方式" onChange={e => set(i, { op: e.target.value })}>
            {FILTER_OPS.filter(o=>!prop || (prop.type==="boolean"?["","in"].includes(o.v):["integer","number","datetime"].includes(prop.type)?o.v!=="contains":true)).map(o => <option key={o.v} value={o.v}>{o.label}</option>)}
          </select>
          {options.length>0 && r.op!=="in" ? <select aria-label="值" value={r.value} onChange={e=>set(i,{value:e.target.value})}>
            <option value="">选择值</option>{options.map(v=><option key={String(v)}>{String(v)}</option>)}
          </select> : <input type={r.op!=="in"&&["number","integer"].includes(prop?.type||"")?"number":"text"} step={prop?.type==="integer"?1:"any"} value={r.value} placeholder={r.op==="in"?"多个值用逗号分隔":prop?.unit||"输入值"} aria-label="值" onChange={e => set(i, { value: e.target.value })} />}
          <button type="button" className="subtle" aria-label="删除这条条件"
                  onClick={() => onChange(rows.filter((_, j) => j !== i))}>×</button>
        </div>;
      })}
      <Btn variant="subtle" size="sm" onClick={() => onChange([...rows, { prop: "", op: "", value: "" }])}>添加条件</Btn>
    </div>
  );
}

/** 把过滤行编译成后端过滤语法（prop / prop__gt / 类型自动识别） */
export function buildFilters(rows: FilterRow[], properties?:Record<string,PropertySpec>): Record<string, unknown> {
  const out: Record<string, unknown> = {};
  for (const r of rows) {
    const prop = r.prop.trim();
    if (!prop) continue;
    const key = r.op ? `${prop}__${r.op}` : prop;
    const raw = r.value.trim();
    if (raw === "") continue;
    const cast=properties?.[prop]?.type==="string" ? String : guessScalar;
    if (r.op === "in") { out[key] = raw.split(/[,，、]/).map(v => cast(v.trim())).filter(v => v !== ""); continue; }
    out[key] = cast(raw);
  }
  return out;
}

/** 值类型推断：前导零的编号（"00123"）必须保持字符串，否则查不到 */
function guessScalar(raw: string): unknown {
  if (raw === "true") return true;
  if (raw === "false") return false;
  if (raw !== "" && !Number.isNaN(Number(raw)) && /^-?(0|[1-9]\d*)(\.\d+)?$/.test(raw)) return Number(raw);
  return raw;
}

/* ---------------- JSON 输入 ---------------- */
export function JsonField({ label, value, onChange, hint, rows = 8, required }: {
  label: ReactNode; value: string; onChange: (v: string) => void;
  hint?: ReactNode; rows?: number; required?: boolean;
}) {
  const [err, setErr] = useState<string | null>(null);
  const check = (v: string) => {
    if (!v.trim()) { setErr(required ? "不能为空" : null); return; }
    try { JSON.parse(v); setErr(null); } catch (e) { setErr("JSON 语法错误：" + (e as Error).message); }
  };
  return (
    <div className="field field-top">
      <label>{label}</label>
      <div className="field-ctl">
        <textarea className="code" rows={rows} value={value} aria-label={typeof label === "string" ? label : "JSON"}
                  onChange={e => { onChange(e.target.value); check(e.target.value); }}
                  onBlur={() => check(value)} />
        {err && <span className="field-error">{err}</span>}
        {hint && <span className="field-hint">{hint}</span>}
      </div>
    </div>
  );
}

/** 复制按钮：长 JSON / 引用都用它 */
export function CopyBtn({ text, label = "复制" }: { text: string; label?: string }) {
  const { toast } = usePlatform();
  const [done, setDone] = useState(false);
  return (
    <Btn variant="subtle" size="sm"
         onClick={() => navigator.clipboard?.writeText(text)
           .then(() => { setDone(true); setTimeout(() => setDone(false), 1500); toast("已复制", "ok"); })
           .catch(() => toast("浏览器不允许复制，请手动选择", "err"))}>
      {done ? <Check size={13} weight="bold" /> : <Copy size={13} />} {done ? "已复制" : label}
    </Btn>
  );
}
