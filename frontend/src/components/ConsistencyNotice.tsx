import type { ConsistencyDetail } from "../api";
import { TableWrap } from "../ui";

/** 外部只读查询的真实一致性边界：显示每步读取时间，绝不声称跨源事务快照。 */
export function ConsistencyNotice({detail, digest, compact = false}: {
  detail?: ConsistencyDetail | null; digest?: string; compact?: boolean;
}) {
  if (!detail) return null;
  const reads = detail.reads || [];
  const cache = detail.cached_reads ? ` · 缓存 ${detail.cached_reads} 步` : "";
  return <div className="banner info consistency-notice" data-consistency-boundary="independent_reads">
    <b>一致性边界 · 各源独立读取，不是事务快照</b>
    <div>
      {detail.source_count} 个源 · {detail.read_count} 次读取{cache}
      {detail.earliest_read_at
        ? ` · 最早 ${detail.earliest_read_at} · 最晚 ${detail.latest_read_at} · 跨度 ${detail.read_span_ms} ms`
        : " · 本次为执行计划，尚未读取数据"}
      {!detail.complete && " · 结果被截断，不能视为完整快照"}
    </div>
    {!!reads.length && <TableWrap auto>
      <table data-consistency-reads>
        <thead><tr><th>步骤</th><th>源</th><th>对象类型</th><th>资产</th><th>路径</th><th>读取时间</th></tr></thead>
        <tbody>
          {reads.map(read => <tr key={read.step}>
            <td className="nowrap mono">{read.step + 1}</td>
            <td className="wrap">{read.source_name || read.source_id}
              <span className="muted"> · {read.kind}</span></td>
            <td className="nowrap">{read.object_type}</td>
            <td className="wrap mono">{read.asset}</td>
            <td className="wrap">{read.path?.length ? read.path.join(" → ") : "根"}</td>
            <td className="nowrap mono">{read.cache_hit ? "缓存 " : ""}{read.read_at}</td>
          </tr>)}
        </tbody>
      </table>
    </TableWrap>}
    {!compact && <div>{detail.snapshot_guidance}</div>}
    {digest && <div className="mono small" data-consistency-digest={digest}>结果指纹 {digest}</div>}
  </div>;
}
