import { describe, expect, it } from "vitest";
import { isExpectedEmptyWorkspaceMessage } from "./emptyWorkspace";

describe("empty workspace messages", () => {
  it("recognizes no-ontology and not-yet-published states", () => {
    expect(isExpectedEmptyWorkspaceMessage(
      "这个工作空间还没有本体：请先到「本体」页创建。")).toBe(true);
    expect(isExpectedEmptyWorkspaceMessage(
      "业务世界还没启动：请先到「本体」页点「发布」。")).toBe(true);
  });

  it("still reports real failures", () => {
    expect(isExpectedEmptyWorkspaceMessage("接口超时，请检查服务。")).toBe(false);
    expect(isExpectedEmptyWorkspaceMessage("")).toBe(false);
  });
});
