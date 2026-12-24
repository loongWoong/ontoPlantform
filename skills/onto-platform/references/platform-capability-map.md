# OntoPlatform capability map for an AI operator

Read this when you need to know **what the platform can do** and which surface
to call. It describes the platform, not only the MCP adapter.

Conventions:

- `BASE` = `ONTO_PLATFORM_URL` or `http://127.0.0.1:8000`.
- `W` = workspace id. Resolve it from `GET /api/workspaces` or the MCP context;
  do not guess it.
- HTTP examples use the local-development actor convention (`user` in the
  query for GET, `user` in the JSON body for POST/PATCH). In a deployed
  identity setup use the credential you were given. **Never become `admin` to
  bypass a denial.**
- The MCP adapter v1 implements the tools in [mcp-tool-contract.md](mcp-tool-contract.md).
  It is read-only by default; `platform_describe` is authoritative for the
  current connection's actual scopes and `write_enabled` flag. HTTP remains the
  fallback when MCP is not connected.

## 1. Discover the world

| Need | Platform capability | HTTP surface |
|---|---|---|
| Is the server alive / version | health | `GET /api/health` |
| Which workspaces exist | workspace list | `GET /api/workspaces` |
| Current ontology, object types, properties, relations, vocabulary | ontology | `GET /api/workspaces/{W}/ontology` |
| Runtime object counts / object type index | runtime describe | `GET /api/workspaces/{W}/runtime` |
| Can I use this app / query? | application list and spec | `GET /api/workspaces/{W}/applications`; `GET .../applications/{aid}/spec` |
| Query parameters and allowed read plans | query catalog | `GET /api/workspaces/{W}/query-catalog` |
| Security policy status (not object rows) | security roles/policies/decisions | `GET .../security/policies`, `/security/roles`, `/security/decisions` |

There is also `POST /api/workspaces/{W}/ask` for deterministic vocabulary/object
retrieval. It returns concept/object/related evidence; it is **not** a rule or
metric evaluator.

## 2. Read objects and relations (authorized)

| Need | HTTP surface | Notes |
|---|---|---|
| Filter a type | `GET /api/workspaces/{W}/state/find?type=Vehicle&balance__lt=50` | query keys are `property__op`; supported ops include `eq`, `ne`, `gt`, `gte`, `lt`, `lte`, `contains`, `in`. Use `limit`/`offset` and check `total`. |
| One object | `GET /api/workspaces/{W}/state/get?ref=Vehicle%2FV002` | a missing/unauthorized object can be `null`; do not invent details. |
| Traverse one relation | `GET /api/workspaces/{W}/state/related?ref=...&relation=...&direction=out` | direction `out` or `in`; returned ids/objects are already filtered by policy where supported. |
| Merge materialized + virtual reads | `POST /api/workspaces/{W}/objects/query` | body: `object_type`, `filters`, optional `paths`, `limit`, `offset`. Returns `records` with per-record `selection`/`conflicts`, plus `read_paths`, `total` and page fields. |
| Unified filtered protocol | same `POST .../objects/query` | filter keys use `prop__op`, same as find. Paths are `{"kind":"runtime"}` or a virtual `{"kind":"virtual","app_id":...,"alias":...,"params":{...}}` descriptor; `kind` is required. |
| Historical state | `GET /api/workspaces/{W}/state/history?ref=...&limit=...`; `GET .../state/as-of?ref=...&seq=...` (or `&at=...`) | history is append-only. |
| Change feed | `GET /api/workspaces/{W}/changes?after=<seq>` | use a checkpoint; do not assume all changes fit one page. |

**Evidence detail:** `GET /api/workspaces/{W}/state/evidence?ref=...` returns the
filtered `object`, `evaluations` (rule version/input/hit), `rule_order`,
`conflicts`, `recommendations` and `rule_graph`. That is the first choice for
“why is this object in this state?”.

The MCP v1 `objects_query`/`workspace_find`, `object_get`/`workspace_get` and
`object_related`/`workspace_related` paths now apply the current actor's
`security.filter_objects`. The legacy names are aliases, not a privileged
channel. If you are talking to an older install, prefer these HTTP routes.

## 3. Rules, business metrics, lineage and diagnostics

| Need | HTTP surface |
|---|---|
| List rule definitions | `GET /api/workspaces/{W}/rules?lifecycle=` |
| Rule graph (order, cycles, conflicts) | `GET /api/workspaces/{W}/rules/graph` |
| Evaluate rules for refs or a type | `POST /api/workspaces/{W}/rules/evaluate` with `{refs:[...]}` or `{object_type:"Vehicle"}` |
| Simulate hypothetical values | `POST /api/workspaces/{W}/rules/simulate` with `{ref, changes}` |
| Recommended actions / blocked reasons | `POST /api/workspaces/{W}/rules/recommend` with `{ref}` |
| Business metric definitions | `GET /api/workspaces/{W}/business-metrics`; `GET .../business-metrics/{key}` |
| Evaluate a metric (version, at) | `POST .../business-metrics/{key}/evaluate` with `{version?, at?}` |
| Flow/data lineage | `GET .../lineage/property?object_type=&property=`; `GET .../lineage/metric?key=&version=&at=` |
| Diagnostics window | `GET .../diagnostics?window_seconds=`; also `/metrics` and `/slo` |

Results are facts with a window/version. Always repeat the version/time and the
covered window when quoting them. A metric result is not a rule hit; a rule
`hit` must come from `evaluations`. Query latency/failure samples cover only
the returned window and may be absent (`no_data`, not “healthy”).

## 4. Applications, pages and agents

| Need | HTTP surface |
|---|---|
| Read application spec | `GET .../applications/{aid}/spec` |
| Run an application named query | `POST .../applications/{aid}/query` with `{alias, params?, cursor?, explain?}` |
| Preview a page as caller | `POST .../applications/{aid}/pages/{pid}/preview` with `{params}` |
| Application version snapshots | `GET .../applications/{aid}/versions` |
| Ask inside an application agent | `POST .../applications/{aid}/agents/{alias}/agent` |
| Platform deterministic ask | `POST .../ask` with `{question}` |
| Autonomous agent (optional, needs model) | `POST .../agent` with `{goal, max_steps?, context?}` |

`context` for `/agent` is `{refs:[Type/Id...], sets:[{app_id,alias,params?}]}`.
The platform injects only actor-visible context and returns `tool_calls` and
`context` status. `app_query_run`/`query` returns `meta.plan` and `meta.steps`:
source, read time, cache hit, truncation and completeness are authoritative.

## 5. Capabilities and actions (write surface)

| Need | HTTP surface |
|---|---|
| List capability definitions | `GET .../capabilities` |
| Read a capability's input contract | read the matching capability from the list; fields include `inputs`, `contract`, `risk`, `target_type`, lifecycle |
| Invoke a published capability | `POST .../invoke` with `{function, target?, args, idempotency_key}` |
| Inspect execution / resolution | execution/ledger routes and audit; use the returned `execution_id` |
| Build/modify a capability | CRUD endpoints under `/capabilities` (only when asked and allowed; publishing is a separate step) |

An `invoke` result is `ok`, `status` (`succeeded|failed|unknown|refused`),
`output`, `changes`, `verification`, `execution_id`, and
`idempotent_replay`. Reusing one `idempotency_key` for the same intent is safe;
it is not safe to make up a new key blindly after an `unknown`.

## 6. Governance and release (read first; write only if asked)

| Capability | Surfaces |
|---|---|
| Audit trail | `GET .../audit?limit=` (often requires `security.read`) |
| Security policies and decisions | `/security/policies`, `/security/decisions` |
| Release health / releases | `/releases`, `/releases/canary/check` |
| Object set queries | saved as application queries with `set_` aliases; use app query execution |
| Ontology change safety | `POST .../ontology/validate`, `/ontology/lint`; `GET .../ontology/...impact` if present; publish is separate and explicit |
| Data source diagnostics | `GET .../datasources`, `POST .../datasources/{sid}/test` |

Do not publish, roll back, delete, change security policy or edit ontology
unless the user explicitly asked for that change and their role allows it.

## 7. Reading a response without over-claiming

- `ok:false` means the platform says the operation failed. Inspect `error.code`
  and `retryable`; do not turn it into “no data”.
- `truncated:true` or `has_more:true` means the current page is not the whole
  answer. Fetch the next page before summarising a total.
- Empty objects with a successful, complete answer = true empty in the queried
  population. Empty with `query_not_configured`, `access_denied`,
  `query_source_timeout` or `query_field_mismatch` = not evidence of absence.
- `evidence` timestamps and `ontology_version` identify the snapshot; say so
  when the user asks why results may differ over time.
