import { describe, expect, it } from "vitest";
import {
  CONTRACT_EXAMPLE, contractExampleFor, contractExampleText, parseContract,
} from "./contract";

describe("能力执行契约示例", () => {
  it("形状与计划一致", () => {
    expect(CONTRACT_EXAMPLE).toEqual({
      preconditions: [{ property: "status", op: "eq", value: "active" }],
      postconditions: [{ property: "balance", op: "eq_prev_plus", value: { args: "amount" } }],
      effects: ["balance"],
      idempotent: true,
      compensate: "",
    });
    expect(Object.keys(CONTRACT_EXAMPLE)).toEqual([
      "preconditions", "postconditions", "effects", "idempotent", "compensate",
    ]);
  });

  it("示例 JSON 可以原样解析", () => {
    const parsed = parseContract(contractExampleText());
    expect(parsed.error).toBeUndefined();
    expect(parsed.value).toEqual(CONTRACT_EXAMPLE);
  });

  it("不认识的顶层键与错误类型会被拒绝", () => {
    expect(parseContract('{"required":["amount"]}').error).toContain("不认识的契约顶层键");
    expect(parseContract('{"preconditions":{}}').error).toContain("preconditions");
    expect(parseContract("[]").error).toContain("JSON 对象");
    expect(parseContract("{oops").error).toContain("合法 JSON");
  });

  it("空契约允许，表示不声明执行约束", () => {
    expect(parseContract("  ")).toEqual({});
  });

  it("按当前对象的字段生成契约示例", () => {
    const numeric = parseContract(contractExampleFor("length_km", true)).value as Record<string, any>;
    expect(numeric.preconditions[0].property).toBe("length_km");
    expect(numeric.postconditions[0]).toEqual({
      property: "length_km", op: "eq_prev_plus", value: { args: "amount" },
    });
    expect(numeric.effects).toEqual(["length_km"]);

    const text = parseContract(contractExampleFor("name", false)).value as Record<string, any>;
    expect(text.postconditions[0]).toEqual({ property: "name", op: "unchanged" });
    expect(text.effects).toEqual([]);

    const empty = parseContract(contractExampleFor(null)).value as Record<string, any>;
    expect(empty.preconditions).toEqual([]);
    expect(empty.postconditions).toEqual([]);
  });
});
