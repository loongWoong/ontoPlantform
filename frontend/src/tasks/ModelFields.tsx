import { Plus, Trash } from "@phosphor-icons/react";
import { Btn, Field, Select, TextInput } from "../ui";
import { EnumSelect, ValueInput } from "./Controls";
import type { Catalog, Inputs, Property } from "./api";
import { asList, displayProperty, toggle } from "./logic";

type ObjectDraft = { name: string; description: string; identity: string[]; properties: Property[] };
type Relation = { name: string; source: string; target: string; cardinality: string; description: string };
type Mapping = { source_field: string; target_property: string; transform: string; null_policy: string; default?: unknown };

export const blankObject = (): ObjectDraft => ({ name: "", description: "", identity: [],
  properties: [{ name: "", type: "string", required: true }] });
const blankRelation = (): Relation => ({ name: "", source: "", target: "", cardinality: "", description: "" });
const replaceAt = <T,>(rows: T[], i: number, patch: Partial<T>) =>
  rows.map((row, index) => index === i ? { ...row, ...patch } : row);

function Remove({ label, remove }: { label: string; remove: () => void }) {
  return <Btn aria-label={label} title={label} variant="subtle" size="sm" onClick={remove}><Trash size={15}/></Btn>;
}

export function ModelFields({ catalog, values, set }: { catalog: Catalog; values: Inputs; set: (v: Inputs) => void }) {
  const objects = asList<ObjectDraft>(values.objects);
  const relations = asList<Relation>(values.relations);
  const names = objects.map(o => o.name).filter(Boolean);
  const rename = (rel: Relation, old: string, next: string) => ({
    ...rel, source: rel.source === old ? next : rel.source, target: rel.target === old ? next : rel.target,
  });
  return <>
    <div className="tc-section-title"><h3>对象与属性</h3><Btn variant="subtle" size="sm"
      onClick={() => set({objects: [...objects, blankObject()]})}><Plus/>添加对象</Btn></div>
    <p className="muted small">对象、属性和关系的名称使用字母、数字和下划线，以字母或下划线开头。业务说明可填写中文。</p>
    {objects.map((obj, index) => {
      const num = index + 1;
      const edit = (patch: Partial<ObjectDraft>) => set({objects: replaceAt(objects, index, patch)});
      const props = obj.properties;
      const identity = obj.identity ?? [];
      return <fieldset key={index} className="tc-block">
        <legend>对象 {num}</legend>
        <div className="tc-line">
          <Field label="对象名称"><TextInput required autoComplete="off" placeholder="如 Device"
            value={obj.name} onChange={e => {
              const name = e.target.value;
              set({ objects: replaceAt(objects, index, { name }),
                relations: obj.name ? relations.map(r => rename(r, obj.name, name)) : relations });
            }}/></Field>
          <Field label="对象说明"><TextInput placeholder="如 设备" value={obj.description || ""}
            onChange={e => edit({description: e.target.value})}/></Field>
          {objects.length > 1 && <Remove label={"删除对象 " + num} remove={() => set({
            objects: objects.filter((_, i) => i !== index),
            relations: relations.filter(r => r.source !== obj.name && r.target !== obj.name),
          })}/>}
        </div>
        {props.map((prop, i) => {
          const identifier = "对象 " + num + " 属性 " + (i + 1);
          const update = (v: Partial<Property>) => edit({ properties: replaceAt(props, i, v) });
          const isId = !!prop.name && identity.includes(prop.name);
          return <div className="tc-attribute" key={i}>
            <TextInput required placeholder="属性名" aria-label={identifier + " 名称"} value={prop.name}
              onChange={e => {
                const name = e.target.value;
                edit({ properties: replaceAt(props, i, { name }),
                  identity: identity.map(k => k === prop.name ? name : k).filter(Boolean) });
              }}/>
            <EnumSelect title={identifier + " 类型"} value={prop.type} items={catalog.property_types}
              set={type => update({type})}/>
            <label><input type="checkbox" checked={!!prop.required} disabled={isId}
              onChange={e => update({required: e.target.checked})}/>必填</label>
            <label><input type="checkbox" checked={isId} disabled={!prop.name}
              onChange={e => edit({ identity: toggle(identity, prop.name),
                properties: replaceAt(props, i, { required: e.target.checked || !!prop.required }) })}/>主键</label>
            {props.length > 1 && <Remove label={"删除" + identifier} remove={() => edit({
              properties: props.filter((_, n) => n !== i), identity: identity.filter(name => name !== prop.name),
            })}/>}
          </div>;
        })}
        <Btn variant="link" size="sm" onClick={() => edit({ properties: [...props,
          { name: "", type: "string", required: false }] })}><Plus/>添加属性</Btn>
      </fieldset>;
    })}
    <div className="tc-section-title"><h3>对象关系</h3><Btn variant="subtle" size="sm" disabled={!names.length}
      onClick={() => set({ relations: [...relations, blankRelation()] })}><Plus/>添加关系</Btn></div>
    {relations.map((rel, index) => {
      const edit = (patch: Partial<Relation>) => set({ relations: replaceAt(relations, index, patch) });
      return <fieldset className="tc-block" key={index}>
        <legend>关系 {index + 1}</legend>
        <div className="tc-line">
          <Field label="关系名称"><TextInput required value={rel.name} onChange={e => edit({name: e.target.value})}/></Field>
          <Field label="关系说明"><TextInput value={rel.description} onChange={e => edit({description: e.target.value})}/></Field>
          <Remove label={"删除关系 " + (index + 1)} remove={() =>
            set({ relations: relations.filter((_, i) => i !== index) })}/>
        </div>
        <div className="tc-line">
          <EnumSelect title="起点对象" value={rel.source} items={names} names={{}} placeholder="选择起点" set={source => edit({source})}/>
          <EnumSelect title="终点对象" value={rel.target} items={names} names={{}} placeholder="选择终点" set={target => edit({target})}/>
          <EnumSelect title="关系基数" value={rel.cardinality} items={catalog.cardinalities}
            placeholder="未指定基数" set={cardinality => edit({cardinality})}/>
        </div>
      </fieldset>;
    })}
  </>;
}

export function MappingFields({ columns, properties, values, set, catalog }: {
  columns: string[]; properties: Property[]; values: Inputs; set: (v: Inputs) => void; catalog: Catalog;
}) {
  const rows = asList<Mapping>(values.mappings);
  const keys = asList<string>(values.key_fields);
  const mapped = rows.filter(row => !!row.source_field).length;
  const blank = (prop: Property): Mapping => ({ source_field: "", target_property: prop.name,
    transform: "raw", null_policy: prop.required ? "error" : "nullable" });
  return <>
    <div className="tc-section-title"><h3>字段对应关系 <small>{mapped} / {properties.length}</small></h3>
      <Btn variant="subtle" size="sm" disabled={!columns.length} onClick={() => {
        const additional = properties.filter(p => columns.includes(p.name) &&
          !rows.some(r => r.target_property === p.name)).map(p => ({...blank(p), source_field: p.name}));
        set({ mappings: [...rows, ...additional] });
      }}>匹配同名字段</Btn>
    </div>
    <p className="muted small">先选择数据列，再勾选主键。联合主键按转换后的值检查唯一性。</p>
    {properties.map(prop => {
      const row = rows.find(r => r.target_property === prop.name) ?? blank(prop);
      const update = (v: Partial<Mapping>) => {
        const item = { ...row, ...v };
        set({ mappings: [...rows.filter(r => r.target_property !== prop.name), ...(item.source_field ? [item] : [])],
          key_fields: item.source_field ? keys : keys.filter(k => k !== prop.name) });
      };
      const prefix = prop.name + " ";
      return <fieldset className="tc-block" key={prop.name}>
        <legend>{displayProperty(prop)}{prop.required && " · 必填"}</legend>
        <div className="tc-line tc-map">
          {columns.length ? <Select aria-label={prefix + "源字段"} value={row.source_field}
            onChange={e => update({ source_field: e.target.value })}>
            <option value="">选择数据列</option>{columns.map(name => <option key={name}>{name}</option>)}
          </Select> : <TextInput placeholder="填写数据列名" value={row.source_field} aria-label={prefix + "源字段"}
            onChange={e => update({source_field: e.target.value})}/>}
          <EnumSelect title={prefix + "转换"} value={row.transform} items={catalog.transforms} set={transform => update({transform})}/>
          <EnumSelect title={prefix + "空值处理"} value={row.null_policy}
            items={catalog.null_policies.filter(k => !prop.required || k !== "nullable")}
            names={{error:"空值报错", nullable:"允许空值", default:"填默认值"}}
            set={null_policy => update({null_policy, default: undefined})}/>
          <label><input type="checkbox" aria-label={prefix + "主键"} disabled={!row.source_field}
            checked={keys.includes(prop.name)} onChange={() => set({key_fields: toggle(keys, prop.name)})}/>主键</label>
        </div>
        {row.null_policy === "default" && <Field label="默认值">
          <ValueInput prop={prop} label={prefix + "默认值"} value={row.default} set={v => update({default: v})}/>
        </Field>}
      </fieldset>;
    })}
  </>;
}

