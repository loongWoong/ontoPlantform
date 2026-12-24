/** 外部只读查询的失败态与空态：先说明发生了什么，再给出可执行的恢复动作。 */

export type QueryRecovery = "refresh" | "retry" | "edit-binding";

export interface QueryFailureView {
  code: string;
  title: string;
  detail: string;
  recoveries: QueryRecovery[];
}

export const EMPTY_QUERY_TITLE = "查询成功，但没有符合条件的对象";
export const EMPTY_QUERY_DETAIL =
  "这是执行成功后的真实空结果；它不代表未配置、无权限或数据源故障。可调整查询条件后重新查询。";

type ErrorShape = {
  code?: unknown;
  status?: unknown;
  type?: unknown;
  retryable?: unknown;
  message?: unknown;
};

/** 新后端用稳定 code；旧响应只有 type / message 时按同样的语义兜底。 */
export function queryErrorCode(error: unknown): string {
  const e = (error || {}) as ErrorShape;
  if (typeof e.code === "string" && e.code) return e.code;
  const message = String(e.message || "").toLowerCase();
  if (e.type === "AccessDeniedError" || message.includes("not authorized"))
    return "access_denied";
  if (message.includes("no virtual plan") || message.includes("not configured"))
    return "query_not_configured";
  if (message.includes("binding changed") || message.includes("binding changed; republish"))
    return "query_binding_changed";
  if (message.includes("source column drift")) return "query_field_mismatch";
  if (message.includes("timed out") || message.includes("timeout"))
    return "query_source_timeout";
  if (e.type === "ConnectorError") return "connector";
  if (e.type === "Timeout" || e.type === "Network") return "network";
  if (e.type === "ValidationError") return "validation";
  return "";
}

export function describeQueryError(error: unknown): QueryFailureView {
  const e = (error || {}) as ErrorShape;
  const code = queryErrorCode(error);
  const raw = String(e.message || "查询没有完成");
  switch (code) {
    case "query_not_configured":
      return {
        code,
        title: "尚未配置外部读取绑定",
        detail: "平台不会把未配置当成空结果。刷新查询目录后重新选择读取方式；有权限的成员可到应用查询页发布只读绑定。",
        recoveries: ["refresh", "edit-binding"],
      };
    case "access_denied":
      return {
        code,
        title: "当前账号无权读取这些对象",
        detail: "你不在该绑定的读取名单内，或授权刚被撤销。刷新后按最新权限重新查询，平台不会用空结果掩盖拒绝。",
        recoveries: ["refresh"],
      };
    case "query_binding_changed":
      return {
        code,
        title: "读取绑定已变化",
        detail: "当前页面仍在使用旧版本。刷新查询目录后重新选择当前绑定，旧版本不会继续被查询。",
        recoveries: ["refresh"],
      };
    case "query_field_mismatch":
      return {
        code,
        title: "源字段与绑定不一致",
        detail: "数据源列可能已改名或删除，本次没有返回空数据。请到应用查询页重新校验并发布读取绑定。",
        recoveries: ["refresh", "edit-binding"],
      };
    case "query_source_timeout":
      return {
        code,
        title: "数据源读取超时",
        detail: "在限定时间内没有返回结果。可用相同条件重试；持续超时请缩小查询范围，或请管理员调整合理的超时额度。",
        recoveries: ["retry"],
      };
    case "connector":
      return {
        code,
        title: "数据源读取失败",
        detail: "连接器没有完成读取，本次结果不会被当成空数据。检查数据源连接后可重试。",
        recoveries: ["retry"],
      };
    case "network":
      return {
        code,
        title: "读取结果没有送达",
        detail: "服务连接中断或请求超时。检查服务后可重试，当前不会显示旧结果或伪造空结果。",
        recoveries: ["retry"],
      };
    case "validation":
      return {
        code,
        title: "查询条件需要调整",
        detail: raw,
        recoveries: [],
      };
    default:
      return {
        code: code || "query_failed",
        title: "查询没有完成",
        detail: raw,
        recoveries: e.retryable === true || e.status === 0 ? ["retry"] : [],
      };
  }
}
