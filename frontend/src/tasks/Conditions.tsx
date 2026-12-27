import { Plus, Trash } from "@phosphor-icons/react";
import { Btn, Select } from "../ui";
import type { Property } from "./api";
import { EnumSelect, ValueInput } from "./Controls";
import { displayProperty, labels, type Clause } from "./logic";

export const emptyClause = (): Clause => ({field: "", op: "eq"});
export function Conditions({ clauses, set, properties, rule = false }: {
  clauses: Clause[]; set: (rows: Clause[]) => void; properties: Property[]; rule?: boolean;
}) {
  const fields = [...properties, {name:"$id", type:"string", description:"对象标识"}];
  return <fieldset className="tc-choice">
    <legend>{rule ? "违规条件" : "筛选条件"}</legend>
    {clauses.length > 1 && <p className="small muted">以下条件需同时满足。</p>}
    {clauses.map((row, i) => {
      const prop = fields.find(p => p.name === row.field);
      const ops = ["eq", "ne"];
      if (["number", "integer"].includes(prop?.type || "")) ops.push("gt","gte","lt","lte");
      if (prop?.type === "string") ops.push("contains");
      if (!["object", "array"].includes(prop?.type || "")) ops.push("in");
      if (rule) ops.push("is_null", "not_null");
      const update = (patch: Partial<Clause>) => set(clauses.map((r, j) => i === j ? {...r,...patch} : r));
      const name = (rule ? "违规条件" : "筛选条件") + " " + (i + 1);
      return <div key={i} className="tc-line tc-filter">
        <Select aria-label={name + " 属性"} value={row.field} onChange={e =>
          update({field:e.target.value, op:"eq", value:undefined})}>
          <option value="">选择属性</option>
          {fields.map(f => <option key={f.name} value={f.name}>{displayProperty(f)}</option>)}
        </Select>
        <EnumSelect title={name + " 比较"} items={ops} value={row.op}
          names={{ ...labels, is_null: "为空", not_null: "非空" }}
          set={op => update({op, value:undefined})}/>
        {!["is_null","not_null"].includes(row.op) && <ValueInput prop={prop} label={name + " 值"}
          value={row.value} multi={row.op === "in"} set={value => update({value})}/>}
        {(!rule || clauses.length > 1) && <Btn variant="subtle" size="sm" aria-label={"删除" + name}
          onClick={() => set(clauses.filter((_, j) => i !== j))}><Trash size={16}/></Btn>}
      </div>;
    })}
    <Btn variant="link" size="sm" disabled={clauses.length >= 32} onClick={() => set([...clauses, emptyClause()])}>
      <Plus size={14}/>{rule ? "添加违规条件" : "添加筛选条件"}</Btn>
  </fieldset>;
}

