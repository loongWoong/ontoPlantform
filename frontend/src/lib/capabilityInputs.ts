import type { CapabilityInput } from "../api";

export const INPUT_TYPES = ["string", "number", "integer", "boolean", "date", "object_ref"];
export const INPUT_TYPE_LABEL: Record<string, string> = {
  string: "文本", number: "数值", integer: "整数", boolean: "布尔",
  date: "日期", object_ref: "对象引用",
};

export interface InputDraft {
  name: string;
  type: string;
  description: string;
  required: boolean;
  enumText: string;
  minimum: string;
  maximum: string;
  objectType: string;
}

export function emptyInputDraft(type = "string"): InputDraft {
  return {
    name: "", type, description: "", required: true,
    enumText: "", minimum: "", maximum: "", objectType: "",
  };
}

export function inputToDraft(input: CapabilityInput): InputDraft {
  return {
    name: input.name || "",
    type: input.type || "string",
    description: input.description || "",
    required: input.required !== false,
    enumText: Array.isArray(input.enum) ? JSON.stringify(input.enum) : "",
    minimum: input.minimum == null ? "" : String(input.minimum),
    maximum: input.maximum == null ? "" : String(input.maximum),
    objectType: input.object_type || "",
  };
}

export function isIsoDate(value: string): boolean {
  const match = /^(\d{4})-(\d{2})-(\d{2})$/.exec(value);
  if (!match) return false;
  const year = Number(match[1]), month = Number(match[2]), day = Number(match[3]);
  const parsed = new Date(Date.UTC(year, month - 1, day));
  return parsed.getUTCFullYear() === year && parsed.getUTCMonth() === month - 1
    && parsed.getUTCDate() === day;
}

/** 把可视化参数行转换成发布前校验的输入契约。 */
export function parseInputDrafts(rows: InputDraft[]):
  { inputs?: CapabilityInput[]; error?: string } {
  const inputs: CapabilityInput[] = [];
  const seen = new Set<string>();
  for (const row of rows) {
    const name = row.name.trim();
    if (!name) continue;
    if (seen.has(name)) return { error: `参数名 ${name} 不能重复` };
    seen.add(name);
    const type = row.type || "string";
    const input: CapabilityInput = {
      name, type, description: row.description.trim(), required: row.required,
    };
    if (row.enumText.trim()) {
      try {
        const parsed = JSON.parse(row.enumText);
        if (!Array.isArray(parsed) || !parsed.length)
          return { error: `参数 ${name} 的枚举值必须是非空 JSON 数组` };
        input.enum = parsed;
      } catch {
        return { error: `参数 ${name} 的枚举值不是合法 JSON 数组` };
      }
    }
    if (type === "number" || type === "integer") {
      for (const [label, text] of [["最小值", row.minimum], ["最大值", row.maximum]] as const) {
        if (!text.trim()) continue;
        const value = Number(text);
        if (!Number.isFinite(value))
          return { error: `参数 ${name} 的${label}必须是数字` };
        input[label === "最小值" ? "minimum" : "maximum"] = value;
      }
      if (typeof input.minimum === "number" && typeof input.maximum === "number"
          && input.minimum > input.maximum)
        return { error: `参数 ${name} 的最小值不能大于最大值` };
    } else if (type === "date") {
      for (const [label, text] of [["最小值", row.minimum], ["最大值", row.maximum]] as const) {
        if (!text.trim()) continue;
        if (!isIsoDate(text))
          return { error: `参数 ${name} 的${label}必须是 YYYY-MM-DD` };
        input[label === "最小值" ? "minimum" : "maximum"] = text;
      }
      if (typeof input.minimum === "string" && typeof input.maximum === "string"
          && input.minimum > input.maximum)
        return { error: `参数 ${name} 的最小日期不能晚于最大日期` };
    }
    if (type === "object_ref" && row.objectType)
      input.object_type = row.objectType;
    inputs.push(input);
  }
  return { inputs };
}

/** 按输入定义把表单字符串转换并校验；未填写的可选参数不会出现在载荷中。 */
export function buildArgumentPayload(inputs: CapabilityInput[],
                                     values: Record<string, string>):
  { payload: Record<string, unknown>; error?: string } {
  const payload: Record<string, unknown> = {};
  for (const input of inputs || []) {
    const raw = values[input.name];
    if (raw === undefined || raw === null || raw === "") {
      if (input.required !== false)
        return { payload, error: `请填写必填参数 ${input.name}` };
      continue;
    }
    const type = input.type || "string";
    let value: unknown = raw;
    if (Array.isArray(input.enum) && input.enum.length) {
      try { value = JSON.parse(raw); }
      catch {
        if (type !== "string") return { payload, error: `参数 ${input.name} 必须是可选值之一` };
      }
      if (!input.enum.some(v => JSON.stringify(v) === JSON.stringify(value)))
        return { payload, error: `参数 ${input.name} 必须是可选值之一` };
    } else if (type === "number" || type === "integer") {
      const numeric = Number(raw);
      if (!Number.isFinite(numeric))
        return { payload, error: `参数 ${input.name} 必须是数字` };
      if (type === "integer" && !Number.isSafeInteger(numeric))
        return { payload, error: `参数 ${input.name} 必须是安全整数` };
      value = numeric;
    } else if (type === "boolean") {
      if (raw !== "true" && raw !== "false")
        return { payload, error: `参数 ${input.name} 必须选择是或否` };
      value = raw === "true";
    } else if (type === "date") {
      if (!isIsoDate(raw))
        return { payload, error: `参数 ${input.name} 必须是 YYYY-MM-DD 日期` };
      value = raw;
    } else if (type === "object_ref") {
      const parts = raw.split("/");
      if (parts.length !== 2 || !parts[0] || !parts[1])
        return { payload, error: `参数 ${input.name} 必须是 对象类型/对象标识` };
      if (input.object_type && parts[0] !== input.object_type)
        return { payload, error: `参数 ${input.name} 必须引用 ${input.object_type} 对象` };
      value = raw;
    } else {
      value = raw;
    }
    if (type === "number" || type === "integer") {
      if (typeof input.minimum === "number" && Number(value) < input.minimum)
        return { payload, error: `参数 ${input.name} 不能小于 ${input.minimum}` };
      if (typeof input.maximum === "number" && Number(value) > input.maximum)
        return { payload, error: `参数 ${input.name} 不能大于 ${input.maximum}` };
    } else if (type === "date") {
      if (typeof input.minimum === "string" && String(value) < input.minimum)
        return { payload, error: `参数 ${input.name} 不能早于 ${input.minimum}` };
      if (typeof input.maximum === "string" && String(value) > input.maximum)
        return { payload, error: `参数 ${input.name} 不能晚于 ${input.maximum}` };
    }
    payload[input.name] = value;
  }
  return { payload };
}
