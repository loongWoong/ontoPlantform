import type { Application, Capability, PlanSummary, Projection, QueryCatalog } from "../api";

export function connections(relations: QueryCatalog["relations"], type: string) {
  return Object.entries(relations).flatMap(([relation, r]) => [
    ...(r.source === type ? [{ relation, direction: "out", target: r.target }] : []),
    ...(r.target === type ? [{ relation, direction: "in", target: r.source }] : []),
  ]);
}

export function objectFlow(type: string, catalog: QueryCatalog, apps: Application[], caps: Capability[], projections: Projection[]) {
  const queries = apps.flatMap(app => Object.values(app.queries || {}).flatMap(q => {
    const plan = catalog.plans.find(p => p.app_id === app.id && p.alias === q.alias);
    return q.object_type === type || plan?.targets.includes(type) ? [{ app, q, plan }] : [];
  }));
  const actions = caps.filter(c => c.target_type === type);
  const views = apps.flatMap(app => Object.values(app.views || {}).filter(v =>
    (v.query_alias ? app.queries[v.query_alias]?.object_type : v.object_type) === type
  ).map(view => ({ app, view })));
  return {
    queries, actions, views, edges: connections(catalog.relations, type),
    mappings: projections.filter(p => p.object_mappings.some(m => m.object_type === type)),
    external: queries.filter(item => item.plan?.allowed),
  };
}

export function parameterValues(plan: PlanSummary, values: Record<string,string>) {
  return Object.fromEntries(plan.inputs.map(input => {
    const value = values[input.name] ?? "";
    if (value.trim() === "") throw new Error("请填写参数 " + input.name);
    if (input.type === "number" || input.type === "integer") {
      const n = Number(value);
      if (!Number.isFinite(n) || (input.type === "integer" && !Number.isSafeInteger(n)))
        throw new Error(input.name + " 的数字格式不正确");
      return [input.name, n];
    }
    return [input.name, input.type === "boolean" ? value === "true" : value];
  }));
}
