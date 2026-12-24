import { describe, expect, it } from "vitest";
import {
  describeQueryError,
  EMPTY_QUERY_DETAIL,
  EMPTY_QUERY_TITLE,
  queryErrorCode,
} from "./queryFeedback";

describe("外部查询失败先分类再恢复", () => {
  it("稳定错误码分别给出不同的说明和恢复动作", () => {
    const timeout = describeQueryError({ code: "query_source_timeout", message: "timed out" });
    expect(timeout.title).toContain("超时");
    expect(timeout.recoveries).toEqual(["retry"]);

    const drift = describeQueryError({ code: "query_field_mismatch" });
    expect(drift.title).toContain("字段");
    expect(drift.recoveries).toEqual(["refresh", "edit-binding"]);

    expect(describeQueryError({ code: "access_denied" }).recoveries).toEqual(["refresh"]);
    expect(describeQueryError({ code: "query_not_configured" }).recoveries)
      .toEqual(["refresh", "edit-binding"]);
    expect(describeQueryError({ code: "query_binding_changed" }).recoveries)
      .toEqual(["refresh"]);
  });

  it("缺少新 code 的旧响应仍能识别权限、绑定、漂移和超时", () => {
    expect(queryErrorCode({
      type: "AccessDeniedError", message: "external query not authorized",
    })).toBe("access_denied");
    expect(queryErrorCode({ message: "binding changed; republish the plan" }))
      .toBe("query_binding_changed");
    expect(queryErrorCode({ message: "source column drift: missing fee" }))
      .toBe("query_field_mismatch");
    expect(queryErrorCode({ message: "external read timed out" }))
      .toBe("query_source_timeout");
  });

  it("网络失败可重试，参数校验失败不提供同条件重试", () => {
    expect(describeQueryError({ type: "Network", status: 0 }).recoveries).toEqual(["retry"]);
    expect(describeQueryError({
      type: "ValidationError", message: "expected YYYY-MM-DD dates",
    }).recoveries).toEqual([]);
  });

  it("真实空结果有独立文案，不混入错误态", () => {
    expect(EMPTY_QUERY_TITLE).toContain("没有符合条件");
    expect(EMPTY_QUERY_DETAIL).toContain("真实空结果");
    expect(EMPTY_QUERY_DETAIL).toContain("不代表未配置");
  });
});
