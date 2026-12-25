/** A brand-new workspace is a normal onboarding state, not a failed API call.
 *  The API layer localizes these prerequisites, so classify by that copy. */
export function isExpectedEmptyWorkspaceMessage(message: string): boolean {
  return message.includes("这个工作空间还没有本体")
    || message.includes("业务世界还没启动");
}
