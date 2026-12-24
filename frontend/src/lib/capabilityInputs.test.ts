import { describe, expect, it } from "vitest";
import type { CapabilityInput } from "../api";
import {
  buildArgumentPayload, emptyInputDraft, inputToDraft, parseInputDrafts,
} from "./capabilityInputs";

const CONTRACT: CapabilityInput[] = [
  { name: "amount", type: "number", required: true, minimum: 1, maximum: 1000 },
  { name: "day", type: "date", required: true,
    minimum: "2026-01-01", maximum: "2026-12-31" },
  { name: "reason", type: "string", required: true, enum: ["维护", "测试"] },
  { name: "approver", type: "object_ref", required: true, object_type: "Vehicle" },
  { name: "memo", type: "string", required: false },
];

describe("能力参数契约编辑", () => {
  it("参数草稿保留必填、枚举、范围和对象引用类型", () => {
    const rows = CONTRACT.map(inputToDraft);
    const parsed = parseInputDrafts(rows);
    expect(parsed.error).toBeUndefined();
    expect(parsed.inputs).toEqual(
      CONTRACT.map(input => ({ ...input, description: input.description ?? "" })));
  });

  it("定义校验不放过重复名、坏枚举、倒置范围与非法日期", () => {
    const base = { ...emptyInputDraft("number"), name: "amount" };
    expect(parseInputDrafts([base, base]).error).toContain("不能重复");
    expect(parseInputDrafts([{ ...base, enumText: "[1," }]).error).toContain("JSON");
    expect(parseInputDrafts([{ ...base, minimum: "10", maximum: "1" }]).error)
      .toContain("最小值不能大于最大值");
    expect(parseInputDrafts([{ ...base, type: "date", minimum: "2026-02-31" }]).error)
      .toContain("YYYY-MM-DD");
  });
});

describe("动作参数表单按定义校验后提交", () => {
  it("未填写必填项不提交，可选占位不会进入载荷", () => {
    expect(buildArgumentPayload(CONTRACT, {}).error).toContain("必填参数 amount");
    const optional = buildArgumentPayload(CONTRACT, {
      ...VALID_VALUES, memo: "",
    });
    expect(optional.error).toBeUndefined();
    expect(optional.payload).not.toHaveProperty("memo");
  });

  it("日期、数字、对象引用和枚举按类型提交", () => {
    const result = buildArgumentPayload(CONTRACT, VALID_VALUES);
    expect(result.error).toBeUndefined();
    expect(result.payload).toEqual({
      amount: 30, day: "2026-12-24", reason: "维护",
      approver: "Vehicle/V001", memo: "备注",
    });
  });

  it("范围、枚举、对象引用类型与日期都有客户端拦截", () => {
    expect(buildArgumentPayload(CONTRACT, { ...VALID_VALUES, amount: "0" }).error)
      .toContain("不能小于 1");
    expect(buildArgumentPayload(CONTRACT, { ...VALID_VALUES, amount: "1001" }).error)
      .toContain("不能大于 1000");
    expect(buildArgumentPayload(CONTRACT, { ...VALID_VALUES, reason: '"其他"' }).error)
      .toContain("可选值");
    expect(buildArgumentPayload(CONTRACT, { ...VALID_VALUES, approver: "TollStation/ST001" }).error)
      .toContain("必须引用 Vehicle");
    expect(buildArgumentPayload(CONTRACT, { ...VALID_VALUES, day: "2026-02-31" }).error)
      .toContain("YYYY-MM-DD");
  });
});

const VALID_VALUES = {
  amount: "30", day: "2026-12-24", reason: '"维护"',
  approver: "Vehicle/V001", memo: "备注",
};
