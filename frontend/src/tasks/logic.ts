import type { Inputs, Progress, Property, Run, StepSpec, Template, TemplateId } from "./api";

export const groups: { name: string; ids: TemplateId[] }[] = [
  { name: "数据与建模", ids: ["connect_data", "create_ontology", "configure_mapping", "publish_ontology"] },
  { name: "探索与展示", ids: ["query_objects", "analyze_anomaly", "build_dashboard"] },
  { name: "规则与处置", ids: ["create_rule", "execute_action", "diagnose_repair"] },
];
export const riskText = { R1: "只读", R2: "保存草稿", R3: "变更生效", R4: "独立审批" };
export const effects = { check: "检查", draft: "保存", confirm: "确认", execute: "执行" };
export const statusText: Record<string, string> = {
  active: "进行中", ready: "待处理", waiting_approval: "待确认", running: "执行中", succeeded: "已完成",
  failed: "未通过", cancelled: "已取消", manual_required: "待补充", reconciliation_required: "待对账",
  pending: "待审批", approved: "已批准", rejected: "已拒绝", expired: "已过期", consumed: "已使用", revoked: "已撤销",
};
export const labels: Record<string, string> = {
  string: "文本", number: "数值", integer: "整数", boolean: "布尔值", array: "列表", object: "对象",
  datetime: "日期时间", date: "日期", object_ref: "对象引用",
  "one-to-one": "一对一", "one-to-many": "一对多", "many-to-one": "多对一", "many-to-many": "多对多",
  info: "提示", warning: "警告", warn: "警告", error: "错误", critical: "严重",
  raw: "原值", trim: "清除首尾空格", upper: "转大写", lower: "转小写", int: "转整数",
  float: "转数值", decimal: "转小数", bool: "转布尔值", nullable: "允许空值", default: "填默认值",
  eq: "等于", ne: "不等于", gt: "大于", gte: "大于等于", lt: "小于", lte: "小于等于", contains: "包含", in: "属于",
};
export const desc: Record<string, string> = {
  paths: "读取路径", alias: "虚拟查询", app_id: "应用", params: "参数", revision: "读取计划版本",
  conflict_count: "冲突对象", merged_duplicates: "合并重复记录", identity_masked: "使用对象标识匹配",
  object_type: "对象类型", key_fields: "主键属性", object_refs: "检查对象", fields: "字段", condition: "违规条件",
  source_field: "数据列", target_property: "目标属性", transform: "转换", null_policy: "空值处理",
  source: "起点", target: "终点", description: "说明", type: "类型", name: "名称", properties: "属性",
  identity: "主键", cardinality: "关系基数", default: "默认值", required: "必填", field: "属性", op: "比较", value: "值",
  start: "开始时间", end: "结束时间", verified: "复验通过", validated: "模型已校验", version: "版本",
  object_count: "对象类型", property_count: "属性数", relation_count: "关系数", relation: "关系", count: "记录数",
  full_scope: "已覆盖全部数据", checked_rows: "已检查行数", total_rows: "源表行数", sample_rows: "快照样本行数",
  sample_size: "样本数", asset: "数据表", hit_count: "命中数", hits: "命中数", rule_version: "规则版本",
  change_count: "发生变化的字段数", affected_fields: "影响字段", mode: "检查方式", lifecycle: "生命周期",
  schema_changed: "结构发生变化", published: "已发布", total: "记录总数", columns: "列", key_candidates: "候选主键",
  missing_identity: "缺少主键的对象", sample_count: "脱敏样本行数", column_count: "列数", release_id: "发布快照",
  baseline: "原版本", from: "切换前", to: "切换后", relations: "关系", coverage: "校验范围", next: "建议",
  confirmed_at: "确认时间", actor: "执行人", status: "状态", failed: "失败数", timeouts: "超时数",
  code: "问题代码", issue_count: "阻断项数", field_checks: "字段检查", mapping_version: "映射版本",
  first_error: "首次错误", errors: "错误数", index: "记录索引", message: "说明", complete: "已完整检查",
  filters: "筛选条件", limit: "返回上限", tested_at: "检查时间", ok: "通过", kind: "类型", blockers: "待处理",
  receipt_ref: "回执", report_ref: "校验报告", evidence_ref: "证据", query_refs: "保存查询", artifact_ref: "视图草稿",
  snapshot_ref: "数据快照", draft_ref: "建模草稿", snapshot: "快照", preview_ref: "预览", approval_ref: "审批",
  ontology_id: "本体", version_ref: "版本", action_ref: "动作", rule_id: "规则", generated_at: "生成时间",
};
export const asString = (value: unknown) => typeof value === "string" ? value : "";
export const isObject = (value: unknown): value is Inputs => !!value && typeof value === "object" && !Array.isArray(value);
export const asObject = (value: unknown) => isObject(value) ? value : {};
export const asList = <T,>(value: unknown): T[] => Array.isArray(value) ? value : [];
export const toggle = (values: string[], key: string) =>
  values.includes(key) ? values.filter(v => v !== key) : [...values, key];
export const displayProperty = (p: Property) =>
  [p.description && p.description !== p.name ? p.description + " · " + p.name : p.name, labels[p.type] ?? p.type,
    p.unit].filter(Boolean).join(" / ");
export const canReset = (run: Run, t: Template) => !run.plan_stale && (run.revision_mode !== undefined ?
  !!run.revision_mode :
  ["manual_required", "active", "failed", "waiting_approval"].includes(run.status) &&
  run.steps.every(step => !step.attempts || t.steps.find(s => s.id === step.id)?.effect === "check"));
export const isFinal = (s: string) => ["failed", "succeeded", "cancelled"].includes(s);
export const checkStep = (spec?: StepSpec) => spec?.effect === "check";
export const nextStep = (run: Run) => run.steps.find(step => !["succeeded", "cancelled"].includes(step.status));
export function taskId() {
  if (typeof crypto.randomUUID === "function") return crypto.randomUUID();
  return Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, "0")).join("");
}

export function allowedInputs(template: Template, values: Inputs): Inputs {
  const visible = new Set(template.fields.map(f => f.key));
  return Object.fromEntries(Object.entries(values).filter(([key, value]) =>
    visible.has(key) && value !== undefined && value !== "" && value !== null &&
    !(Array.isArray(value) && !value.length) && !(isObject(value) && !Object.keys(value).length)));
}

export function changeInputs(current: Inputs, key: string, value: unknown): Inputs {
  const reset: Record<string, string[]> = {
    source: ["dataset", "asset", "mappings", "key_fields"], asset: ["mappings", "key_fields"],
    draft_ref: ["object_type", "mappings", "key_fields"],
    object_type: ["object_refs", "object_ref", "target", "rule_version", "action_ref", "capability_id",
      "condition", "filters", "paths", "time_range", "args", "key_fields", "mappings"], capability_id: ["args"], action_ref: ["args"],
  };
  const next = { ...current };
  for (const dependent of reset[key] || []) delete next[dependent];
  next[key] = value;
  return next;
}

export function parseValue(text: string, type?: string) {
  if (text === "") return undefined;
  if (type === "boolean") return text === "true" ? true : text === "false" ? false : text;
  if (["number", "integer"].includes(type || "")) {
    const n = Number(text);
    return /^[+-]?(?:\d+\.?\d*|\.\d+)(?:[eE][+-]?\d+)?$/.test(text.trim()) &&
      Number.isFinite(n) && (type !== "integer" || Number.isSafeInteger(n)) ? n : text;
  }
  if (type === "array") return text.split(/[,，]/).map(t => t.trim()).filter(Boolean);
  if (type === "object") {
    try { return JSON.parse(text) as unknown; } catch { return text; }
  }
  return text;
}

export type Clause = { field: string; op: string; value?: unknown };
export function queryClauses(filters: unknown): Clause[] {
  return Object.entries(asObject(filters)).map(([name, value]) => {
    const [field, op] = name.split("__");
    return { field, op: op || "eq", value };
  });
}
export function encodeClauses(clauses: Clause[]): Inputs {
  const out: Inputs = Object.create(null);
  for (const { field, op, value } of clauses) {
    const key = op === "eq" ? field : field + "__" + op;
    if (!field || !op || value == null || value === "") throw new Error("请补全每条筛选条件，或删除空条件。");
    if (key in out) throw new Error("同一属性的相同比较方式只能添加一次。");
    out[key] = value;
  }
  return out;
}


export function normalizeClauses(rows: Clause[], properties: Property[]): Clause[] {
  return rows.map(({field, op, value}) => {
    if (!field || !op) throw new Error("请选择属性和比较方式。");
    if (["is_null", "not_null"].includes(op)) return {field, op};
    const type = properties.find(p => p.name === field)?.type;
    if (value == null || value === "") throw new Error("请填写条件值，或删除空条件。");
    if (op === "in" && typeof value === "string") {
      const items = value.split(/[,，]/).map(s => s.trim()).filter(Boolean);
      if (!items.length || type === "boolean" && items.some(s => !["true", "false"].includes(s)))
        throw new Error("请检查多值条件，布尔值应填写 true 或 false。");
      value = items.map(s => parseValue(s, type));
    } else if (type === "array" && typeof value === "string" && op !== "contains")
      value = parseValue(value, type);
    return {field, op, value};
  });
}

export const errorMessage = (e: unknown) => e instanceof Error ? e.message : "请求未完成，请刷新后查看进度。";


export function nextInstruction(progress: Progress): string {
  if (progress.read_only) return "当前权限只允许查看进度，继续处理需要编辑权限。";
  switch (progress.next_action) {
    case "resume": return "只推进可连续检查的步骤。保存、审批或执行前会停下。";
    case "confirm": return "下一步会保存或执行变更，请在任务详情核对影响。";
    case "review": return "请打开任务核对确认项和审批状态。";
    case "refresh": return "已有步骤执行中。请刷新进度，不要重复执行。";
    case "reconcile": return "执行结果待查证。请在任务详情核对回执。";
    case "replan": return "计划已变更，请从任务详情核对新版本。";
    case "stop": return progress.status === "succeeded" ? "检查已完成，可以回看业务结果。" : "任务已停止，请检查记录。";
    case "return_to_owner": return "请交回发起人处理。";
    default: return "请核对缺少的输入和可用权限。";
  }
}

/** Only accept navigation hints. All business parameters still go through preflight. */
export function routeInputs(id: TemplateId, params: Record<string,string>): Inputs {
  const type = params.type || params.ref?.split("/")[0];
  if (!type) return {};
  const ref = params.ref?.startsWith(type + "/") && params.ref.length > type.length + 1 ? params.ref : "";
  switch (id) {
    case "query_objects": return {object_type:type};
    case "create_rule":
    case "analyze_anomaly": return ref ? {object_type:type,object_refs:[ref]} : {object_type:type};
    case "execute_action": return ref ? {target:ref} : {object_type:type};
    case "diagnose_repair": return ref ? {object_ref:ref} : {object_type:type};
    default: return {};
  }
}

/** A property called "constructor" or "对象标识" is still a data column. */
export function own<T>(row:Record<string,T>, key:string):T | undefined {
  return Object.prototype.hasOwnProperty.call(row,key) ? row[key] : undefined;
}

export function displayObjectRows(rows:{id:string;properties:Inputs}[],
  columns:{name:string;description?:string;unit?:string}[] = [],
  lineage?:{source:string;paths:string[];conflicts:number}[]) {
  const descriptions = new Map(columns.map(c=>[c.name,c]));
  const used = new Set(["对象标识","操作",...(lineage ? ["采用来源","冲突数"] : [])]);
  const headers = new Map<string,string>();
  for (const {properties} of rows) for (const key of Object.keys(properties)) {
    if (headers.has(key)) continue;
    const column = descriptions.get(key);
    const title = column?.description?.trim();
    let label = title && title.length <= 24 && title !== key ? title + " · " + key : key;
    if (column?.unit) label += "（" + column.unit + "）";
    while (used.has(label)) label = "属性 · " + label;
    headers.set(key,label);
    used.add(label);
  }
  return rows.map((r,i) => {
    const path = lineage?.[i];
    return {"对象标识":r.id,...Object.fromEntries(Object.entries(r.properties).map(([k,v])=>[headers.get(k)!,v])),
      ...(path ? {"采用来源":path.source === "runtime" ? "当前运行时" : path.paths[0]?.split("/").pop(),
        "冲突数":path.conflicts} : {})};
  });
}
