import { ArrowClockwise, ArrowCounterClockwise, SlidersHorizontal } from "@phosphor-icons/react";
import { Btn } from "../ui";
import {
  describeQueryError,
  EMPTY_QUERY_DETAIL,
  EMPTY_QUERY_TITLE,
} from "../lib/queryFeedback";

/** 查询失败的三类恢复入口：刷新目录/权限、同一请求重试、去绑定页修正字段。 */
export function QueryFailureNote({ error, onRefresh, onRetry, onEditBinding }: {
  error: unknown;
  onRefresh?: () => void;
  onRetry?: () => void;
  onEditBinding?: () => void;
}) {
  const view = describeQueryError(error);
  const buttons = view.recoveries.filter(code =>
    (code === "refresh" && onRefresh) || (code === "retry" && onRetry) ||
    (code === "edit-binding" && onEditBinding));
  return (
    <div className="banner err" role="alert" data-query-error={view.code}>
      <b>{view.title}</b>
      <div>{view.detail}</div>
      {buttons.length > 0 && <div className="btn-row">
        {buttons.includes("retry") && onRetry &&
          <Btn size="sm" onClick={onRetry}><ArrowCounterClockwise size={13}/> 重试查询</Btn>}
        {buttons.includes("refresh") && onRefresh &&
          <Btn size="sm" variant="subtle" onClick={onRefresh}><ArrowClockwise size={13}/> 刷新查询目录</Btn>}
        {buttons.includes("edit-binding") && onEditBinding &&
          <Btn size="sm" variant="subtle" onClick={onEditBinding}><SlidersHorizontal size={13}/> 检查读取绑定</Btn>}
      </div>}
    </div>
  );
}

/** 成功但为空：明确这是真正的空结果，不提供“重试同一条件”这种无效恢复。 */
export function QueryEmptyNote({ onClear }: { onClear?: () => void }) {
  return (
    <div className="banner info" data-query-outcome="empty">
      <b>{EMPTY_QUERY_TITLE}</b>
      <div>{EMPTY_QUERY_DETAIL}</div>
      {onClear && <div className="btn-row">
        <Btn size="sm" variant="subtle" onClick={onClear}>清空筛选条件</Btn>
      </div>}
    </div>
  );
}
