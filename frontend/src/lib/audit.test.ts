import { describe, expect, it } from "vitest";
import { auditFocusKey } from "./audit";

describe("审计定位键", () => {
  it("同一秒内的不同动作不会错误地一起高亮", () => {
    const ts = "2026-12-24T07:24:31+00:00";
    const first = { ts, action: "capability.create", target: "c1" };
    const second = { ts, action: "capability.publish", target: "c2" };
    expect(auditFocusKey(first)).not.toBe(auditFocusKey(second));
    expect(auditFocusKey(first)).toBe(auditFocusKey({ ...first }));
  });
});
