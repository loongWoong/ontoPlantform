import { useEffect, useRef, useState, type ReactNode } from "react";
import { Btn, ErrorNote, Field, Select, TextInput } from "../ui";
import { formatLocal } from "../lib/time";
import { taskApi, type Choice, type Property, type Resource } from "./api";
import { asList, asString, labels, parseValue, toggle } from "./logic";

export function useChoices(wid: string, resource: Resource, parent = "", enabled = true) {
  const [options, setOptions] = useState<Choice[]>([]);
  const [next, setNext] = useState<number | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [version, setVersion] = useState(0);
  const [search, setSearch] = useState("");
  const signature = JSON.stringify([wid, resource, parent, search, version, enabled]);
  const current = useRef(signature);
  const [loaded, setLoaded] = useState("");
  async function load(offset: number) {
    setBusy(true); setError("");
    try {
      const page = await taskApi.options(wid, resource, parent, offset, search);
      if (current.current !== signature) return;
      setOptions(prev => offset ? [...prev, ...page.items] : page.items);
      setNext(page.next_offset);
      setLoaded(signature);
    } catch (e) {
      if (current.current === signature) setError(e instanceof Error ? e.message : "读取候选失败");
    } finally { if (current.current === signature) setBusy(false); }
  }
  useEffect(() => {
    current.current = signature;
    setNext(null); setError(""); setOptions([]); setBusy(enabled);
    if (enabled) void load(0);
    return () => { current.current = ""; };
  }, [signature]);
  return { items: loaded === signature && enabled ? options : [], busy: enabled && busy, enabled,
    error, refresh: () => setVersion(v => v + 1), more: next === null ? null : () => void load(next),
    search, setSearch };
}

export function choiceLabel(c: Choice) {
  const isRef = c.properties || c.id.includes("/");
  return [
    c.label,
    isRef && c.label !== c.id ? c.id : "",
    c.version ? "v" + c.version : "",
    c.created_at ? formatLocal(c.created_at) : "",
    c.current ? "当前生效" : "", c.unavailable ? "能力缺失" : "",
  ].filter(Boolean).join(" · ");
}

export function Picker({ title, data, value, onChange, multiple = false, hint, empty, error, placeholder }: {
  title: string; data: ReturnType<typeof useChoices>; value: unknown; multiple?: boolean; hint?: ReactNode;
  onChange: (v: string | string[]) => void; empty?: ReactNode; error?: string; placeholder?: string;
}) {
  const ids = asList<string>(value);
  const selected = asString(value);
  const showSearch = data.items.length >= 25 || data.more || data.search;
  const titleText = placeholder || "请选择" + title;
  return <div className="tc-picker">
    {showSearch && <TextInput type="search" aria-label={"搜索" + title} placeholder={"搜索" + title}
      value={data.search} onChange={e => data.setSearch(e.target.value)} />}
    {multiple ? <fieldset className="tc-choice">
      <legend>{title}{ids.length > 0 && <span>已选 {ids.length}</span>}</legend>
      {!!data.items.length && <div className="tc-checks">
        {data.items.map(item => <label key={item.id}><input type="checkbox" value={item.id}
          disabled={item.unavailable} checked={ids.includes(item.id)} onChange={() => onChange(toggle(ids, item.id))} />
          <span>{choiceLabel(item)}</span></label>)}
      </div>}
      {!data.enabled && <p className="muted">{titleText}</p>}
      {data.busy && <p role="status">读取中…</p>}
      {hint && <p className="muted small">{hint}</p>}
      {error && <p className="field-error" role="alert">{error}</p>}
    </fieldset> : <Field label={title} hint={hint} error={error}>
      <Select value={selected} disabled={!data.enabled || data.busy && !data.items.length}
        onChange={e => onChange(e.target.value)}>
        <option value="">{data.busy ? "读取中…" : titleText}</option>
        {selected && !data.items.some(c => c.id === selected) && <option value={selected}>{selected}</option>}
        {data.items.map(c => <option key={c.id} value={c.id} disabled={c.unavailable}>{choiceLabel(c)}</option>)}
      </Select>
    </Field>}
    {data.error && <ErrorNote text={data.error} onRetry={data.refresh} />}
    {data.enabled && !data.busy && !data.error && !data.items.length &&
      <div className="tc-gap">{data.search ? "没有匹配项" : empty || "暂无可选项"}</div>}
    {data.more && <Btn size="sm" variant="link" disabled={data.busy} onClick={data.more}>加载更多</Btn>}
  </div>;
}

export function ValueInput({ prop, label, value, set, multi = false }: {
  prop?: Partial<Property>; label: string; value: unknown; set: (v: unknown) => void; multi?: boolean;
}) {
  const type = prop?.type || "string";
  const number = type === "number" || type === "integer";
  const vals = prop?.enum;
  const current = value == null ? "" : typeof value === "object"
    ? Array.isArray(value) ? value.join("，") : JSON.stringify(value) : String(value);
  if (!multi && (type === "boolean" || vals?.length)) return <Select aria-label={label} value={current}
    onChange={e => set(parseValue(e.target.value, type))}>
    <option value="">请选择</option>
    {type === "boolean" ? <><option value="true">是</option><option value="false">否</option></> :
      vals?.map(v => <option key={String(v)}>{v}</option>)}
  </Select>;
  if (multi || type === "array") return <TextInput aria-label={label} value={current}
    placeholder="多项用逗号分隔" onChange={e => set(e.target.value)} />;
  return <TextInput aria-label={label} type={number ? "number" : type === "date" ? "date" : "text"}
    value={current} min={prop?.minimum ?? undefined} max={prop?.maximum ?? undefined}
    step={type === "number" ? "any" : undefined} placeholder={prop?.unit || labels[type] || "请输入"}
    onChange={e => set(parseValue(e.target.value, type))} />;
}

export function EnumSelect({ title, value, items, set, placeholder, names = labels }: {
  title: string; value: unknown; items: readonly string[]; set: (v: string) => void;
  placeholder?: string; names?: Record<string, string>;
}) {
  return <Select aria-label={title} value={asString(value)} onChange={e => set(e.target.value)}>
    {placeholder && <option value="">{placeholder}</option>}
    {items.filter(Boolean).map(v => <option value={v} key={v}>{names[v] || v}</option>)}
  </Select>;
}

