import type { AuditEvent } from "../api";

/** 同一秒内会落多条审计；定位键必须包含动作与目标，不能只用时间戳。 */
export function auditFocusKey(entry: Pick<AuditEvent, "ts" | "action" | "target">): string {
  return [entry.ts, entry.action, entry.target].join("|");
}
