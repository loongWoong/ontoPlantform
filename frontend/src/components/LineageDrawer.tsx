import { api, type LineageResult } from "../api";
import {
  Btn, Drawer, ErrorNote, Loading, TableWrap, Tag, useLoad,
} from "../ui";

export type LineageTarget =
  | {kind: "metric"; key: string; version?: number; at?: string; label?: string}
  | {kind: "property"; objectType: string; property: string};

function scalar(value: unknown): string {
  if (value === null || value === undefined || value === "") return "—";
  if (typeof value === "object") return JSON.stringify(value);
  return String(value);
}

function MappingPath({data}: {data: LineageResult}) {
  const target = data.target;
  return <div className="studio-lineage" aria-label="血缘路径">
    <span className="studio-lineage-label">血缘路径</span>
    <div className="studio-lineage-nodes">
      <span className="studio-lineage-node">{data.kind === "metric" ? "指标" : "属性"} {target.name || target.key || target.property}</span>
      <span className="studio-lineage-arrow" aria-hidden="true">→</span>
      <span className="studio-lineage-node">对象 {target.object_type}{target.property ? ` · ${target.property}` : ""}</span>
      {data.sources.map(source => <span key={`${source.projection_id}:${source.asset}`}>
        <span className="studio-lineage-arrow" aria-hidden="true">→</span>
        <span className="studio-lineage-node">映射 {source.projection_name} / {source.asset}</span>
        <span className="studio-lineage-arrow" aria-hidden="true">→</span>
        <span className="studio-lineage-node">源 {source.datasource_name || source.datasource_id} · {source.source_kind}</span>
      </span>)}
    </div>
  </div>;
}

function MetricValue({data}: {data: LineageResult}) {
  const evaluation = data.evaluation;
  if (!evaluation) return null;
  return <section className="flow-section">
    <h3 className="h4">数值与口径</h3>
    <div className="result-head">
      <strong>{evaluation.value == null ? "无可用值" : scalar(evaluation.value)} {evaluation.unit}</strong>
      <Tag kind="ok">v{evaluation.version}</Tag>
    </div>
    <div className="mono small" data-lineage-formula>{evaluation.formula}</div>
    <dl className="kv">
      <div className="kv-pair"><dt>对象</dt><dd>{evaluation.object_type}{evaluation.field ? `.${evaluation.field}` : " · 全部对象"}</dd></div>
      <div className="kv-pair"><dt>聚合</dt><dd>{evaluation.aggregation}
        {evaluation.dimensions.length ? ` · 维度 ${evaluation.dimensions.join("、")}` : " · 无维度"}</dd></div>
      <div className="kv-pair"><dt>空值处理</dt><dd>{evaluation.null_handling}</dd></div>
      {evaluation.window && <div className="kv-pair"><dt>时间窗口</dt>
        <dd className="mono">{evaluation.window.field} · {evaluation.window.start} ~ {evaluation.window.end}</dd></div>}
      <div className="kv-pair"><dt>计算时间</dt><dd className="mono">{evaluation.computed_at}</dd></div>
      <div className="kv-pair"><dt>读取时间</dt><dd className="mono">{evaluation.read_at}</dd></div>
    </dl>
    <div className="chips">
      <Tag kind="plain">对象 {evaluation.rows_total}</Tag>
      <Tag kind="plain">参与 {evaluation.rows_considered}</Tag>
      <Tag kind="plain">取值 {evaluation.included_values}</Tag>
      <Tag kind={evaluation.null_values ? "warn" : "plain"}>空值 {evaluation.null_values}</Tag>
      <Tag kind={evaluation.invalid_values ? "warn" : "plain"}>非数值 {evaluation.invalid_values}</Tag>
    </div>
  </section>;
}

export function LineageDrawer({wid, target, onClose}: {
  wid: string; target: LineageTarget; onClose: () => void;
}) {
  const data = useLoad<LineageResult | null>(() => {
    if (target.kind === "metric") {
      return api.metricLineage(wid, target.key, {version: target.version, at: target.at});
    }
    return api.propertyLineage(wid, target.objectType, target.property);
  }, [wid, target.kind, target.kind === "metric" ? target.key : target.objectType,
      target.kind === "metric" ? target.version : target.property,
      target.kind === "metric" ? target.at : ""]);
  const title = target.kind === "metric"
    ? `指标血缘 · ${target.label || target.key}`
    : `属性血缘 · ${target.objectType}.${target.property}`;
  return <Drawer wide title={title} sub="从数值或属性沿已发布映射回溯源资产、查询条件与读取时间。"
                 onClose={onClose}>
    {data.loading && !data.data && <Loading/>}
    {data.error && <ErrorNote text={data.error} onRetry={data.reload}/>}
    {data.data && (() => {
      const result = data.data;
      const errors: string[] = Array.isArray(result.notes) ? result.notes : [];
      return <>
        {result.masked && <div className="banner warn">
          <b>敏感字段已按当前账号权限脱敏</b>
          <div>血缘只展示字段与映射元数据，不返回原始属性值。
            {result.masked_fields?.length ? ` 当前策略涉及：${result.masked_fields.join("、")}` : ""}</div>
        </div>}
        <MappingPath data={result}/>
        {result.kind === "metric" ? <MetricValue data={result}/> : <section className="flow-section">
          <h3 className="h4">属性</h3>
          <dl className="kv">
            <div className="kv-pair"><dt>对象类型</dt><dd>{result.target.object_type}</dd></div>
            <div className="kv-pair"><dt>属性</dt><dd className="mono">{result.target.property}</dd></div>
            <div className="kv-pair"><dt>类型</dt><dd>{scalar(result.target.property_schema?.type)}</dd></div>
            <div className="kv-pair"><dt>读取时间</dt>
              <dd className="mono">{result.read_time?.metadata_read_at || "—"}</dd></div>
            {result.read_time?.source_read_at && <div className="kv-pair"><dt>最近同步</dt>
              <dd className="mono">{result.read_time.source_read_at}</dd></div>}
          </dl>
          {!!result.metrics?.length && <div>
            <b>引用此属性的指标</b>
            <div className="chips">{result.metrics.map(metric =>
              <Tag key={metric.key} kind="plain">{metric.name} · v{metric.version}</Tag>)}</div>
          </div>}
        </section>}
        <section className="flow-section">
          <h3 className="h4">字段映射与源资产</h3>
          {!result.sources.length && <p className="muted">
            {errors.join("；") || "没有找到覆盖此属性的投影映射。"}
          </p>}
          {result.sources.map(source => <div key={`${source.projection_id}:${source.asset}`}>
            <div className="flow-heading">
              <b>{source.projection_name} → {source.asset}</b>
              <Tag kind="plain">{source.source_kind}</Tag>
            </div>
            <dl className="kv">
              <div className="kv-pair"><dt>数据源</dt>
                <dd>{source.datasource_name || source.datasource_id}</dd></div>
              <div className="kv-pair"><dt>主键字段</dt><dd className="mono">{source.id_field}</dd></div>
              <div className="kv-pair"><dt>字段映射</dt>
                <dd>{(source.fields || []).map(field =>
                  <span key={`${field.source_field}:${field.property}`} className="mono"
                        title={field.masked ? "按当前权限脱敏" : undefined}>
                    {field.source_field} → {field.property}{field.masked ? "（已脱敏）" : ""}{"　"}
                  </span>)}</dd></div>
              <div className="kv-pair"><dt>筛选条件</dt>
                <dd className="mono">{Object.keys(source.mapping_filter || {}).length
                  ? JSON.stringify(source.mapping_filter) : "无（读取整个资产）"}</dd></div>
              <div className="kv-pair"><dt>最近同步</dt>
                <dd>{source.last_run
                  ? `${source.last_run.status} · ${source.last_run.finished_at || source.last_run.started_at || "—"}${source.last_run.actor ? ` · ${source.last_run.actor}` : ""}`
                  : "没有运行记录"}</dd></div>
            </dl>
          </div>)}
        </section>
        <section className="flow-section">
          <h3 className="h4">查询条件</h3>
          <TableWrap auto>
            <table><tbody>
              {Object.entries(result.conditions || {}).map(([key, value]) =>
                <tr key={key}><th>{key}</th><td className="wrap mono">{scalar(value)}</td></tr>)}
            </tbody></table>
          </TableWrap>
        </section>
        <section className="flow-section">
          <h3 className="h4">时间与范围</h3>
          <div className="chips">
            {Object.entries(result.read_time || {}).filter(([, value]) => value != null)
              .map(([key, value]) => <Tag key={key} kind="plain">{key} {scalar(value)}</Tag>)}
          </div>
          {!!errors.length && <p className="muted small">{errors.join("；")}</p>}
          {!result.metrics?.length && result.kind === "property" && result.target.property &&
            <p className="muted small">没有业务指标直接引用该属性。</p>}
        </section>
        <div className="btn-row"><Btn variant="subtle" onClick={onClose}>关闭血缘</Btn></div>
      </>;
    })()}
  </Drawer>;
}
