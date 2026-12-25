import { describe, expect, it } from "vitest";
import { auditActionLabel, eventTypeLabel } from "./auditLabels";

describe("audit/event labels", () => {
  it("translates the common audit actions shown in the console", () => {
    expect(auditActionLabel("smart_ui.generate")).toBe("生成智能视图");
    expect(auditActionLabel("ontology.discard_draft")).toBe("丢弃本体草稿");
    expect(auditActionLabel("intelligence.ask")).toBe("本体问答");
    expect(auditActionLabel("controller.cycle")).toBe("调度周期检查");
  });

  it("translates event types and keeps unknown codes searchable", () => {
    expect(eventTypeLabel("capability.invoked")).toBe("能力已调用");
    expect(eventTypeLabel("deployment.pending")).toBe("等待部署");
    expect(eventTypeLabel("some.future.event")).toBe("some.future.event");
    expect(auditActionLabel("some.future.action")).toBe("some.future.action");
  });
});
