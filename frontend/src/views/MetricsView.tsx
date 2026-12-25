import { useEffect, useMemo, useState } from "react";
import { ArrowsClockwise, ChartLineUp, PencilSimple, Play, Plus } from "@phosphor-icons/react";
import {
  api, type BusinessMetricDefinition, type BusinessMetricEvaluation, type Ontology,
} from "../api";
import { useAction, usePlatform } from "../store";
import { LineageDrawer } from "../components/LineageDrawer";
import {
  Btn, Card, Drawer, Empty, ErrorNote, Field, Loading, PageHead, Select,
  TableWrap, Tag, TextInput, useLoad,
} from "../ui";
import { isExpectedEmptyWorkspaceMessage } from "../lib/emptyWorkspace";

const AGG_LABEL: Record<string, string> = {
  count: "计数", sum: "求和", avg: "平均", min: "最小值", max: "最大值",
};
const NULL_LABEL: Record<string, string> = {
  skip: "空值跳过", zero: "空值按 0",
};
const AGGREGATIONS = ["count", "sum", "avg", "min", "max"];
const SCALAR_TYPES = new Set(["string", "number", "integer", "boolean", "datetime", "date"]);

function metricValue(value: number | null | undefined, precision: number, unit = ""): string {
  if (value === null || value === undefined) return "无可用值";
  const shown = value.toLocaleString("zh-CN", {
    minimumFractionDigits: precision, maximumFractionDigits: precision,
  });
  return unit ? `${shown} ${unit}` : shown;
}

function displayValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function metricKeyName(value: string): string {
  return value.replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .replace(/[^A-Za-z0-9_]+/g, "_").toLowerCase();
}

function metricExample(onto: Ontology | null | undefined) {
  const candidates = Object.entries(onto?.objects || {}).map(([type, spec]) => {
    const fields = Object.entries(spec.properties || {});
    const numeric = fields.find(([, property]) =>
      property.type === "number" || property.type === "integer");
    const time = fields.find(([, property]) =>
      property.type === "date" || property.type === "datetime");
    const dimension = fields.find(([name, property]) =>
      name !== numeric?.[0] && name !== time?.[0] && SCALAR_TYPES.has(String(property.type)));
    return { type, spec, numeric, time, dimension };
  }).filter(candidate => candidate.numeric);
  const chosen = candidates.find(candidate => candidate.time && candidate.dimension)
    || candidates.find(candidate => candidate.dimension)
    || candidates[0];
  if (!chosen?.numeric) {
    return { hint: "先选择来源对象和可聚合的数值属性。", key: "例如 total_count", name: "例如 业务总量" };
  }
  const [field] = chosen.numeric;
  const [dimension] = chosen.dimension || [];
  const [time] = chosen.time || [];
  const label = chosen.spec.description || chosen.type;
  return {
    hint: `例如：对 ${chosen.type}.${field} 求和`
      + (dimension ? `，按 ${dimension} 分组` : "")
      + (time ? "，并限制最近 15 分钟" : "") + "。",
    key: `例如 ${metricKeyName(chosen.type)}_${field}`,
    name: `例如 ${label}汇总`,
  };
}

export function MetricsView() {
  const { wid, online, go } = usePlatform();
  const metrics = useLoad(
    () => wid ? api.businessMetrics(wid) : Promise.resolve([] as BusinessMetricDefinition[]),
    [wid]);
  const onto = useLoad(
    () => wid ? api.ontology(wid) : Promise.resolve(null as Ontology | null),
    [wid]);
  const [selected, setSelected] = useState<string | null>(null);
  const [editing, setEditing] = useState<BusinessMetricDefinition | null>(null);
  const [creating, setCreating] = useState(false);
  const rows = metrics.data || [];
  const current = rows.find(row => row.key === selected) || null;
  const example = useMemo(() => metricExample(onto.data), [onto.data]);
  const expectedMessage = [metrics.error, onto.error].find(
    message => !!message && isExpectedEmptyWorkspaceMessage(message),
  );

  return (
    <>
      <PageHead
        kicker="Metrics"
        title="业务指标"
        desc="用声明式口径定义可复算的业务指标：来源对象与属性、聚合、单位精度、维度、时间窗口、空值处理和不可变版本。"
        actions={<Btn variant="subtle" onClick={() => { void metrics.reload(); void onto.reload(); }}
                      busy={metrics.loading || onto.loading}>
          <ArrowsClockwise size={14} /> 刷新
        </Btn>}
        meta={<>
          <Tag kind={online ? "ok" : "warn"}>{online ? "平台在线" : "服务未连接"}</Tag>
          <Tag kind="plain">{rows.length} 个指标</Tag>
        </>}
      />
      {!wid ? <Empty title="先选择工作空间" hint="业务指标归属于工作空间，并读取其已发布的运行时对象。" /> : (
        <>
          {expectedMessage && (
            <ErrorNote text={expectedMessage} tone="warn" retryLabel="去创建本体"
                       onRetry={() => go("ontology")} />
          )}
          {metrics.error && metrics.error !== expectedMessage
            && <ErrorNote text={metrics.error} onRetry={metrics.reload}/>}
          {onto.error && onto.error !== expectedMessage
            && <ErrorNote text={onto.error} onRetry={onto.reload}/>}
          {(metrics.loading || onto.loading) && !metrics.data && <Loading/>}
          <Card title="指标目录" sub="每个标识只展示最新版本；历史版本保留在版本记录中，评估结果记录所用版本。"
                aside={<Btn size="sm" onClick={() => setCreating(true)} disabled={!onto.data}>
                  <Plus size={13}/> 新建指标
                </Btn>}>
            {!metrics.loading && !rows.length && (
              <Empty title="还没有业务指标"
                     hint={`先定义指标，再点击评估。${example.hint}`}
                     action={<Btn size="sm" onClick={() => setCreating(true)} disabled={!onto.data}>新建指标</Btn>}/>
            )}
            {!!rows.length && <TableWrap>
              <table>
                <thead><tr>
                  <th>指标</th><th>来源</th><th>口径</th><th>单位 / 精度</th>
                  <th>维度</th><th>时间窗口</th><th>版本</th><th>操作</th>
                </tr></thead>
                <tbody>
                  {rows.map(row => <tr key={row.key}>
                    <td className="wrap"><b>{row.name}</b>
                      <div className="muted mono small">{row.key}</div>
                      {row.description && <div className="muted small">{row.description}</div>}
                    </td>
                    <td className="nowrap">{row.object_type}
                      {row.aggregation !== "count" && <span> · {row.field}</span>}
                    </td>
                    <td className="nowrap">{AGG_LABEL[row.aggregation] || row.aggregation}</td>
                    <td className="nowrap">{row.unit || "–"} · {row.precision} 位小数</td>
                    <td className="wrap">{row.dimensions.length ? row.dimensions.join("、") : "整体"}</td>
                    <td className="wrap">{row.time_field
                      ? `${row.time_field} · 最近 ${row.window_seconds} 秒` : "全部时间"}</td>
                    <td className="nowrap">v{row.version}</td>
                    <td><div className="pill-row">
                      <Btn size="sm" variant="tint" onClick={() => setSelected(row.key)}>
                        <Play size={12}/> 评估
                      </Btn>
                      <Btn size="sm" variant="subtle" aria-label={`编辑指标 ${row.name}`}
                           onClick={() => setEditing(row)}>
                        <PencilSimple size={12}/> 新版本
                      </Btn>
                    </div></td>
                  </tr>)}
                </tbody>
              </table>
            </TableWrap>}
          </Card>

          {current && <MetricDetail key={current.key} wid={wid} metric={current}/>}
          {!current && !!rows.length && <p className="muted small">选择一个指标并点击「评估」，查看实际计算结果和逐项样本计数。</p>}

          {(creating || editing) && onto.data && (
            <MetricForm wid={wid} onto={onto.data} existing={editing}
                        onClose={() => { setCreating(false); setEditing(null); }}
                        onSaved={saved => {
                          setCreating(false); setEditing(null);
                          setSelected(saved.key);
                          void metrics.reload();
                        }}/>
          )}
        </>
      )}
    </>
  );
}

function MetricDetail({ wid, metric }: { wid: string; metric: BusinessMetricDefinition }) {
  const versions = useLoad(
    () => api.businessMetricVersions(wid, metric.key), [wid, metric.key, metric.version]);
  const [version, setVersion] = useState(metric.version);
  const [at, setAt] = useState("");
  const [result, setResult] = useState<BusinessMetricEvaluation | null>(null);
  const [lineageOpen, setLineageOpen] = useState(false);
  const [error, setError] = useState("");
  const { run, running } = useAction(async () => {
    setError("");
    try {
      setResult(await api.evaluateBusinessMetric(wid, metric.key, {
        version,
        ...(at.trim() ? { at: at.trim() } : {}),
      }));
    } catch (e) {
      setError((e as Error).message || String(e));
      throw e;
    }
  }, [wid, metric.key, version, at]);

  useEffect(() => { setVersion(metric.version); }, [metric.key, metric.version]);
  useEffect(() => { setResult(null); setError(""); setLineageOpen(false); }, [version]);
  const history = versions.data || [];
  const detail = result?.definition || metric;
  return (
    <Card title={`指标详情 · ${metric.name}`}
          sub="评估读取运行时对象快照；时间窗口按评估时刻向前滚动，结果展示所用版本、窗口和样本计数。"
          aside={<Tag kind="plain">{metric.key}</Tag>}>
      <div className="flow-grid">
        <Field label="评估版本">
          <Select aria-label="评估版本" value={String(version)}
                  onChange={e => setVersion(Number(e.target.value))}>
            {(history.length ? history : [metric]).map(row =>
              <option key={row.version} value={row.version}>
                v{row.version}{row.version === metric.version ? "（最新）" : ""}
              </option>)}
          </Select>
        </Field>
        <Field label="评估时刻（可选）"
               hint="留空使用服务端当前时间；填写 ISO 时间或 YYYY-MM-DD 可复算固定窗口。">
          <TextInput aria-label="评估时刻" value={at} placeholder="例如 2026-01-01T10:10:00+00:00"
                     onChange={e => setAt(e.target.value)}/>
        </Field>
      </div>
      <div className="btn-row">
        <Btn busy={running} onClick={() => void run()}><ChartLineUp size={14}/> 计算指标</Btn>
        {versions.loading && <span className="muted small">读取版本…</span>}
      </div>
      {error && <ErrorNote text={error}/>}
      {result && result.version !== version && <ErrorNote text="当前结果来自另一个版本，请重新计算。"/>}
      {result && result.version === version && <>
        <section className="flow-section" data-metric-result>
          <div className="result-head">
            <strong>{metricValue(result.value, result.precision, result.unit)}</strong>
            <div className="btn-row flat">
              <Tag kind="ok">已计算 · v{result.version}</Tag>
              <Btn size="sm" variant="subtle" onClick={() => setLineageOpen(true)}>查看血缘</Btn>
            </div>
          </div>
          <div className="mono small">{result.formula}</div>
          <dl className="kv">
            <div className="kv-pair"><dt>来源</dt><dd>{detail.object_type}{detail.field ? "." + detail.field : " · 全部对象"}</dd></div>
            <div className="kv-pair"><dt>空值处理</dt><dd>{NULL_LABEL[detail.null_handling] || detail.null_handling}</dd></div>
            <div className="kv-pair"><dt>评估时刻</dt><dd className="mono">{result.computed_at}</dd></div>
            <div className="kv-pair"><dt>读取时间</dt><dd className="mono">{result.read_at}</dd></div>
            {result.window && <div className="kv-pair">
              <dt>时间窗口</dt><dd className="mono">{result.window.start} ~ {result.window.end}</dd>
            </div>}
          </dl>
          <div className="chips">
            <Tag kind="plain">对象 {result.rows_total}</Tag>
            <Tag kind="plain">参与 {result.rows_considered}</Tag>
            <Tag kind="plain">取值 {result.included_values}</Tag>
            <Tag kind={result.null_values ? "warn" : "plain"}>空值 {result.null_values}</Tag>
            {!!result.rows_excluded_window && <Tag kind="plain">窗口外 {result.rows_excluded_window}</Tag>}
            {!!result.rows_missing_time && <Tag kind="plain">缺时间 {result.rows_missing_time}</Tag>}
            {!!result.rows_invalid_time && <Tag kind="warn">非法时间 {result.rows_invalid_time}</Tag>}
            {!!result.invalid_values && <Tag kind="warn">非数值 {result.invalid_values}</Tag>}
          </div>
          {result.groups.length > 0 && <TableWrap>
            <table>
              <thead><tr>
                {result.dimensions.map(name => <th key={name}>{name}</th>)}
                <th>指标值</th><th>对象</th><th>取值</th><th>空值</th>
              </tr></thead>
              <tbody>
                {result.groups.map((group, index) => <tr key={index}>
                  {result.dimensions.map(name => <td key={name}>{displayValue(group.group[name])}</td>)}
                  <td><b>{metricValue(group.value, result.precision, result.unit)}</b></td>
                  <td className="mono">{group.rows}</td>
                  <td className="mono">{group.included_values}</td>
                  <td className="mono">{group.null_values}</td>
                </tr>)}
              </tbody>
            </table>
          </TableWrap>}
        </section>
      </>}
      {lineageOpen && result && result.version === version && (
        <LineageDrawer wid={wid}
          target={{kind: "metric", key: metric.key, version: result.version,
                   at: result.computed_at, label: metric.name}}
          onClose={() => setLineageOpen(false)}/>
      )}
    </Card>
  );
}

function MetricForm({ wid, onto, existing, onClose, onSaved }: {
  wid: string; onto: Ontology; existing: BusinessMetricDefinition | null;
  onClose: () => void; onSaved: (metric: BusinessMetricDefinition) => void;
}) {
  const { toast } = usePlatform();
  const objectTypes = useMemo(() => Object.keys(onto.objects || {}), [onto]);
  const [key, setKey] = useState(existing?.key || "");
  const [name, setName] = useState(existing?.name || "");
  const [description, setDescription] = useState(existing?.description || "");
  const [objectType, setObjectType] = useState(existing?.object_type || objectTypes[0] || "");
  const [aggregation, setAggregation] = useState(existing?.aggregation || "count");
  const [field, setField] = useState(existing?.field || "");
  const [unit, setUnit] = useState(existing?.unit || "");
  const [precision, setPrecision] = useState(String(existing?.precision ?? 0));
  const [dimensions, setDimensions] = useState<string[]>(existing?.dimensions || []);
  const [timeField, setTimeField] = useState(existing?.time_field || "");
  const [windowSeconds, setWindowSeconds] = useState(
    existing?.window_seconds == null ? "" : String(existing.window_seconds));
  const [nullHandling, setNullHandling] = useState(existing?.null_handling || "skip");
  const [error, setError] = useState("");

  const spec = onto.objects?.[objectType];
  const properties = Object.entries(spec?.properties || {});
  const numericFields = properties.filter(([, p]) => p.type === "number" || p.type === "integer");
  const timeFields = properties.filter(([, p]) => p.type === "datetime" || p.type === "date");
  const scalarFields = properties.filter(([, p]) => SCALAR_TYPES.has(String(p.type)));
  const exampleField = numericFields.some(([name]) => name === field)
    ? field : numericFields[0]?.[0];
  const exampleObject = spec?.description || objectType;
  const exampleName = aggregation === "count"
    ? `${exampleObject}数量`
    : `${exampleObject}${exampleField ? ` ${exampleField} ` : ""}汇总`;

  const { run, running } = useAction(async () => {
    setError("");
    if (!name.trim() || !objectType) { setError("名称和来源对象必填"); return; }
    if (!existing && !/^[A-Za-z0-9_]+$/.test(key.trim())) {
      setError("指标标识只能包含字母、数字、下划线"); return;
    }
    if (aggregation !== "count" && !field) { setError("请选择要聚合的数值属性"); return; }
    const precisionNumber = Number(precision);
    if (!Number.isInteger(precisionNumber) || precisionNumber < 0 || precisionNumber > 12) {
      setError("精度必须是 0 到 12 的整数"); return;
    }
    let windowNumber: number | null = null;
    if (windowSeconds.trim()) {
      windowNumber = Number(windowSeconds);
      if (!Number.isInteger(windowNumber) || windowNumber <= 0) {
        setError("时间窗口必须是正整数秒"); return;
      }
    }
    const payload: Record<string, unknown> = {
      name: name.trim(), description: description.trim(),
      object_type: objectType, aggregation,
      field: aggregation === "count" ? null : field || null,
      unit: unit.trim(), precision: precisionNumber,
      dimensions, time_field: timeField || null, window_seconds: windowNumber,
      null_handling: aggregation === "count" ? "skip" : nullHandling,
    };
    if (!existing) payload.key = key.trim();
    if (existing) payload.expected_version = existing.version;
    const saved = existing
      ? await api.updateBusinessMetric(wid, existing.key, payload)
      : await api.createBusinessMetric(wid, payload);
    toast(`指标「${saved.name}」已保存为 v${saved.version}`, "ok");
    onSaved(saved);
  }, [wid, existing, key, name, description, objectType, aggregation, field,
      unit, precision, dimensions, timeField, windowSeconds, nullHandling]);

  return <Drawer wide title={existing ? `指标新版本 · ${existing.name}` : "新建业务指标"}
                 sub="保存即产生新版本；历史版本与已产生的评估记录不改写。"
                 onClose={onClose}
                 footer={<div className="btn-row flat">
                   <Btn busy={running} onClick={() => void run()}>保存指标</Btn>
                   <Btn variant="subtle" onClick={onClose}>取消</Btn>
                 </div>}>
    {error && <ErrorNote text={error}/>}
    <div className="flow-grid">
      <Field label="指标标识" hint="稳定英文短名；编辑时不能改。">
        <TextInput aria-label="指标标识" value={key} disabled={!!existing}
                   placeholder={`例如 ${metricKeyName(objectType) || "metric"}`
                     + `${aggregation === "count" ? "_count" : exampleField ? `_${exampleField}` : ""}`}
                   onChange={e => setKey(e.target.value)}/>
      </Field>
      <Field label="指标名称"><TextInput aria-label="指标名称" value={name}
        placeholder={`例如 ${exampleName}`} onChange={e => setName(e.target.value)}/></Field>
    </div>
    <Field label="说明（可选）"><TextInput aria-label="指标说明" value={description}
      placeholder="这个指标回答什么业务问题" onChange={e => setDescription(e.target.value)}/></Field>
    <div className="flow-grid">
      <Field label="来源对象">
        <Select aria-label="来源对象" value={objectType} onChange={e => {
          setObjectType(e.target.value); setField(""); setDimensions([]);
          setTimeField(""); setWindowSeconds("");
        }}>
          {objectTypes.map(type => <option key={type} value={type}>{type}</option>)}
        </Select>
      </Field>
      <Field label="聚合方式">
        <Select aria-label="聚合方式" value={aggregation} onChange={e => {
          const next = e.target.value; setAggregation(next);
          if (next === "count") { setField(""); setNullHandling("skip"); }
        }}>
          {AGGREGATIONS.map(value => <option key={value} value={value}>{AGG_LABEL[value]}</option>)}
        </Select>
      </Field>
    </div>
    {aggregation !== "count" && <Field label="来源属性" hint="数值聚合只接受 number / integer 属性。">
      <Select aria-label="来源属性" value={field} onChange={e => setField(e.target.value)}>
        <option value="">选择数值属性</option>
        {numericFields.map(([prop, spec]) => <option key={prop} value={prop}>{prop} · {spec.type}</option>)}
      </Select>
    </Field>}
    <div className="flow-grid">
      <Field label="单位（可选）"><TextInput aria-label="单位" value={unit}
        placeholder="例如 元" onChange={e => setUnit(e.target.value)}/></Field>
      <Field label="精度" hint="结果四舍五入到多少位小数">
        <TextInput aria-label="精度" type="number" min={0} max={12} step={1} value={precision}
          onChange={e => setPrecision(e.target.value)}/>
      </Field>
    </div>
    <Field label="分组维度" top hint="可多选；不选表示整个对象类型聚合。">
      {!scalarFields.length ? <p className="muted">这个对象类型没有可作为维度的标量属性。</p> : (
        <div className="chips">
          {scalarFields.map(([prop, spec]) => <label key={prop} className="flow-label">
            <input type="checkbox" aria-label={`维度 ${prop}`} checked={dimensions.includes(prop)}
                   onChange={() => setDimensions(dimensions.includes(prop)
                     ? dimensions.filter(item => item !== prop) : [...dimensions, prop])}/>
            {prop} <small>{spec.type}</small>
          </label>)}
        </div>
      )}
    </Field>
    <div className="flow-grid">
      <Field label="时间字段（可选）" hint="设置后会按评估时刻和窗口过滤。">
        <Select aria-label="时间字段" value={timeField} onChange={e => {
          setTimeField(e.target.value);
          if (!e.target.value) setWindowSeconds("");
        }}>
          <option value="">不按时间过滤</option>
          {timeFields.map(([prop, spec]) => <option key={prop} value={prop}>{prop} · {spec.type}</option>)}
        </Select>
      </Field>
      <Field label="时间窗口（秒）" hint="与时间字段成对设置；例如 900 表示最近 15 分钟。">
        <TextInput aria-label="时间窗口" type="number" min={1} step={1} value={windowSeconds}
                   disabled={!timeField} placeholder="例如 900"
                   onChange={e => setWindowSeconds(e.target.value)}/>
      </Field>
    </div>
    {aggregation !== "count" && <Field label="空值处理" hint="skip：空值不参与计算；zero：空值按 0 参与。">
      <Select aria-label="空值处理" value={nullHandling}
              onChange={e => setNullHandling(e.target.value)}>
        <option value="skip">空值跳过</option>
        <option value="zero">空值按 0</option>
      </Select>
    </Field>}
    {!!existing && <p className="muted small">基于 v{existing.version} 创建新版本；原版本保持不变。</p>}
  </Drawer>;
}
