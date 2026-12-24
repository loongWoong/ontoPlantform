# OntoPlatform MCP tool contract (v1)

Implemented in `src/onto_platform/interfaces/mcp.py`. Discover the actual list
with the MCP client (`list_tools`); `platform_describe` is authoritative for the
current workspace's scopes and whether write tools are enabled.

## 1. Connection and response

- One server connection is bound to **one workspace and one actor**. Neither is
  a tool argument. The operator chooses them at launch (`--actor`,
  `--workspace`, or `ONTO_MCP_ACTOR`).
- **Read-only by default.** `platform_manage`, `capability_invoke` and
  `agent_run` are registered only with `--enable-write`; they are still subject
  to the actor role and their contracts.
- A tool returns MCP `CallToolResult` with `structuredContent`:
  `{ok, data, evidence, page, warnings, error}`. Decode it (or parse the text
  JSON content) before answering. `isError=true` whenever `ok=false`.
- `evidence` has at least `workspace_id`, `actor`, `read_at`; specific tools add
  `execution_id` and other provenance.
- `page` is `null` or `{limit, offset, total, truncated, next_offset, next_cursor}`.
  For `objects_query`, `rules_evaluate`, `object_related` and `app_query_run`
  inspect its actual keys; `truncated`/`next_offset` or `next_cursor` mean the
  current page is not the whole result.
- Error object: `{code, message, retryable, hint}`. Codes come from
  `onto_platform.errors.classify`: `validation`, `not_found`, `access_denied`,
  `conflict`, `lifecycle`, `query_not_configured`, `query_binding_changed`,
  `query_field_mismatch`, `query_source_timeout`, `execution_in_progress`,
  `rate_limited`, `runtime_unavailable`, `connector`, `gate_failed`, `invariant`,
  `compilation`, `internal`. `capability_invoke` may add `execution_unknown`
  (`status=unknown`) or `execution_failed`; `platform_manage` adds
  `confirmation_required` and `idempotency_key_required`.
- Do not read an empty result as "no data" until you distinguish
  `query_not_configured`, `access_denied`, timeout and field mismatch from a real
  empty answer. Do not retry when `retryable=false`.

## 2. Implemented read tools (26 names include compatibility aliases)

### Discovery

| Tool | Arguments | Returns |
|---|---|---|
| `platform_describe` | none | workspace, actor, actor_roles, ontology/package version, features, `write_enabled`, `tool_scopes`, resource URIs |
| `ontology_describe` | none | `ontology_version`, `schema_version`, lifecycle, name/description, objects, relations, vocabulary, published capability summaries |
| `object_type_describe` | `object_type` | type spec/properties, identity, relations touching the type, published capabilities for the type |

### Objects / evidence / analysis

| Tool | Arguments | Returns / evidence |
|---|---|---|
| `objects_query` | `object_type`, `filters?`, `paths?`, `limit=50`, `offset=0` | unified object result: `records` (each with object/business_key/paths/selection/conflicts), `read_paths`, `total`, `returned`, `has_more`, `next_offset`, `conflict_count`. Filters use `prop__op`. Paths are `{"kind":"runtime"}` or `{"kind":"virtual","app_id":...,"alias":...,"params":{...}}`. |
| `object_get` | `ref` | `{object}` or `{object:null, missing_reason:"not_found_or_not_visible"}`; actor row scope/field mask applied |
| `object_related` | `ref`, `relation`, `direction="out"`, `depth=1` (1–3), `limit=100` | visible `objects`, `edges`, `missing`, `truncated`; actor-filtered |
| `state_history` | `ref`, `seq?`, `at?`, `limit=50` | event history (no seq/at), point-in-time by seq, or by RFC3339 time; pass at most one of seq/at |
| `evidence_get` | `ref` | object + `evaluations` (ruleId/version/inputs/condition/hit), `rule_order`, `conflicts`, `recommendations`, `rule_graph` |
| `rules_evaluate` | `object_type?` or `refs?`, `include_drafts=false`, `limit=50`, `offset=0` | violations, rule order, severity, missing, pagination |
| `rules_recommend` | `ref` | triggered_by, recommended_actions, blocked_actions+reason, permission |
| `diagnostics_get` | `window_seconds?` | windowed query/rule/action latency, failures, source freshness; an empty window is not proof of health |
| `lineage_get` | `kind="property"` + `object_type`,`property` OR `kind="metric"` + `key`, optional `version`,`at` | source fields/assets/conditions/read times |

### Applications, metrics and deterministic ask

| Tool | Arguments | Returns |
|---|---|---|
| `applications_list` | `lifecycle?` | summaries with id/name/lifecycle/lineage_id and view/query/agent/page/capability counts |
| `app_query_run` | `app_id`, `alias`, `params?`, `cursor?`, `explain?` | application query result `{query,objects,expand,...}`; external read plans may add `meta.plan/steps/complete/next_cursor` |
| `app_page_preview` | `app_id`, `page_id`, `params?` | page components with filtered objects, `as_actor`, `published`, links |
| `metric_evaluate` | `key`, `version?`, `at?` | value/groups, counts (included/null/outside/missing time), version, window/read_at |
| `ask` | `question` | deterministic vocabulary/object/related evidence; **not** a rule or metric result |

### Capability discovery (read-only, always present)

| Tool | Arguments | Returns |
|---|---|---|
| `capability_list` | `target_type?` | published capabilities: id, function, name, target_type, description, risk, requires_confirmation |
| `capability_describe` | `function` | inputs, contract (preconditions/postconditions/effects), risk, `requires_confirmation`, `idempotency_required`; never implementation source |

### Administration discovery/read (always present)

| Tool | Arguments | Returns |
|---|---|---|
| `platform_schema` | `domain?` | no domain: each admin domain's `read_actions`/`write_actions`; a domain: per-action `read_only` + argument names, required flags, defaults |
| `platform_read` | `domain`, `action`, `payload?` | result of one `read_only` admin action; mutating actions are rejected |

`platform_schema` is a live catalogue of public platform use cases. It covers
workspaces, ontology, data, capabilities (excluding invoke), applications,
rules, metrics, events, releases, state, objectives, workflow, standards,
eval sets, digital twin, security, organization, LLM config, exports,
webhooks, event schemas/bridges, async tasks and plugin sandbox. Domain
actions/signatures are authoritative over prose ever becoming stale.

### `platform_manage` (write-enabled server only)

Arguments: `domain`, `action`, `payload?` (dict matching the schema),
`confirm=false`, `idempotency_key=""`. It dispatches **only** to listed
use-case actions; unknown domains/actions/arguments are rejected. Workspace and
actor are injected from the connection; putting them in payload fails.

Read-only actions work without `confirm`/key. Mutating actions return
`confirmation_required` until called with `confirm=true`, and
`idempotency_key_required` until a non-empty key is supplied. Same actor+domain+
action+key with the same payload returns the stored result
(`evidence.idempotent_replay=true`, warning) instead of running it twice; the
same key with a different payload is rejected. Only set `confirm=true` after
explicit user approval of this exact mutation, and never reuse a key for a new
intent. `capabilities.invoke` and `applications.run_agent` remain blocked here:
use the dedicated `capability_invoke` / `agent_run` tools.

See [admin-operations.md](admin-operations.md) for the current domain/action
catalogue and safe sequence.

## 3. Write tools (only with `--enable-write`)

### `capability_invoke`

Arguments: `function` (e.g. `Vehicle.recharge`), `target?`, `args`, required
`idempotency_key`.

*Before calling:* `capability_describe`, then show the user the exact target,
args, preconditions, risk and expected change; get explicit confirmation. A new
intent gets a new key. Retrying the same intent reuses the same key.

Success data includes `ok`, `status`, `output`, `changes`, `verification`,
`execution_id`, `retryable`. The envelope is `ok=true` only when the platform
reports success. A failed/refused/unknown platform result is returned as
`ok=false` with `isError=true` and the platform data still visible. For
`status=unknown`, inspect the execution state; never replay. `execution_in_progress`
means the same key is already running.

### `agent_run`

Arguments: `goal`, `max_steps=8`, optional `context`:
`{refs:["Type/Id"], sets:[{app_id,alias,params}]}`. Returns the platform agent
run (`ok`, `answer`, `steps`, `tool_calls`, `context`, `verification`, `run_id`).
Needs a configured workspace model; without one the result explains the
deterministic `ask`/rule-pack alternatives. It can use capabilities, so it is a
write-scoped tool.

## 4. Compatibility aliases (read-only, implemented through the same safe path)

`workspace_describe` → ontology description with a deprecation warning;
`workspace_find(object_type, filters?, limit=50, offset=0)` → `objects_query`;
`workspace_get(ref)` → `object_get`; `workspace_related(ref, relation,
direction)` → `object_related`; `workspace_ask(question)` → `ask`.
All return the same envelope and are actor-filtered. They are not privileged
paths.

## 5. Resources

| URI | Content |
|---|---|
| `onto://workspace` | bound workspace/actor/roles/ontology version/write flag snapshot |
| `onto://workspace/ontology` | published ontology summary |
| `onto://workspace/ontology/{object_type}` | one type's schema, relations, capabilities |
| `onto://workspace/applications` | application summaries/index |
| `onto://workspace/capabilities` | published capability summaries |

Resource content is JSON text with the same `ok/data/evidence/error` envelope
(or an `ok:false` error envelope). Resources are read-only and do not support a
workspace/actor override.

## 6. Prompts

- `investigate_object(ref)` — ontology → object → rule evidence → relations →
  diagnostics/lineage; **do not invoke any capability**.
- `suggest_actions(ref)` — evidence + recommendations + capability contracts;
  **no execution**.
- `compare_metric(key, start, end)` — evaluate at both times, same version.
- `explain_failure(window_seconds=3600)` — diagnostics-window failure analysis.

Prompts suggest a method, never authorization. A write still needs the normal
confirmation and platform checks.
