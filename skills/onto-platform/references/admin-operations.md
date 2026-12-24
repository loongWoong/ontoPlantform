# OntoPlatform MCP administration operations

Use this reference when a task goes beyond object analysis into platform
administration: changing ontology/data definitions, applications, rules,
metrics, security, releases or integrations.

## Discover first

`platform_schema()` is the authoritative live catalogue. It returns domains
with `read_actions` and `write_actions`; `platform_schema(domain="ontologies")`
adds each action's arguments, required flags and defaults. Read the schema
rather than guessing a method name.

The admin surface is **only registered when the server starts with
`--enable-write` and an explicit actor**. `platform_schema` and `platform_read`
also exist in read-only servers.

| Tool | Use |
|---|---|
| `platform_schema(domain?)` | list management domains/actions; inspect payload arguments |
| `platform_read(domain, action, payload?)` | invoke a read-only action only |
| `platform_manage(domain, action, payload?, confirm=false, idempotency_key="")` | any action; writes need confirmation + idempotency key |

`platform_manage` accepts the same `read_only` actions without confirmation and
without a key. It is a dispatcher over **explicit platform use cases** (not an
arbitrary HTTP proxy): workspace/actor are bound on the connection, method
arguments are validated against the signature, role checks in each use case
still apply, and blocked/internal methods are not listed.

## Safe write sequence

1. Call `platform_schema(domain="<domain>")`; choose an action and read its
   argument spec. Do not guess or pass extra keys (unknown arguments fail).
2. For a read-only action, call `platform_read` (preferred) or
   `platform_manage` without confirmation.
3. For a mutation, describe to the user: domain/action, target ids, exact
   payload, what will change, reversibility/risk. **Wait for an explicit yes.**
4. Call `platform_manage(..., confirm=true, idempotency_key="<new key>")`.
   A new intent gets a new key; a retry of the same intent reuses it. The same
   key with a different payload is rejected. A replay returns the prior result
   with `evidence.idempotent_replay=true` and `warnings`.
5. If the result is an error, inspect `error.code`: `confirmation_required`,
   `idempotency_key_required`, `validation`, `access_denied`, `not_found`, etc.
   A failure is not success. Use the returned data/ids for follow-up GETs.
6. Prefer optimistic arguments where the API exposes them (`expected_version`).
   Never blind-retry a timeout; re-read state to see if the change landed.

Do not set `confirm=true` on your own initiative. `confirm` records that the
user approved the concrete change; it does not grant authority the actor lacks.
`actor` and `workspace_id` are never accepted in `payload`.

## Domain/action catalogue (live schema may add more)

| Domain | Read-only actions (examples) | Write actions (may require confirmation) |
|---|---|---|
| `workspaces` | `get`, `list`, `list_members` | `create`, `add_member`, `remove_member`, `delete`, `reset` |
| `ontologies` | `get`, `describe_runtime`, `impact`, `lint` | `create`, `revise`, `update_meta`, `upsert_object`, `upsert_relation`, `add_term`, `remove_*`, `validate`, `publish`, `discard_draft`, `draft` |
| `data` | `list_sources`, `list_projections`, `preview_source`, `diagnose_source`, `get_projection_run` | `connect_source`, `update_source`, `delete_source`, `test_source`, `create_projection`, `update_projection`, `run_projection`, `delete_projection` |
| `capabilities` | `list` | `create`, `update`, `clone`, `publish`, `delete` (**`invoke` is dedicated `capability_invoke` only**) |
| `applications` | `get`, `get_spec`, `list`, `versions`, `preview_page` (run query via `app_query_run`) | `create`, `update`, `clone`, `publish`, `delete`, `add_view`, `update_view`, `remove_view`, `add_query`, `update_query`, `remove_query`, `add_agent`, `remove_agent`, `attach_capability`, `detach_capability`, `add_interaction`, `remove_interaction`, `attach_ui_artifact`, `set_pages`, `rollback_version` |
| `rules` | `list`, `analyze`, `recommend`, `simulate` (evaluation via `rules_evaluate`) | `create`, `update`, `publish`, `disable`, `delete` |
| `business_metrics` | `list`, `get`, `versions` (evaluation via `metric_evaluate`) | `create`, `update`, `evaluate` |
| `business_events` | `list_contracts`, `list_subscriptions` | `create_contract`, `publish_contract`, `subscribe`, `delete_subscription`, `emit` |
| `releases` | `list`, `canary_check`, `check_canary` | `cut`, `deploy`, `canary`, `promote_canary`, `rollback` |
| `state` | — (use `object_get`/`objects_query`) | `update_object`, `delete_objects` |
| `objectives` | `get`, `list_todos` | `set`, `evaluate`, `resolve_todo` |
| `workflow` | `overview`, `detail`, `report`, `trace_matrix`, `preview_cq`, `publish_check`, `export_cqs` | `create_round`, `update_round`, `add_cq`, `add_reuse`, `add_sample`, `check`, `bind_round`, `next_round`, `run_acceptance`, `submit_review`, `publish`, `import_cqs`, … |
| `standards` | `list_adapters`, `export` | — |
| `eval_sets` | `list`, `get` | `create`, `delete`, `replay` |
| `digital_twin` | `list_policies`, `simulate`, `snapshot` | `set_policy`, `delete_policy`, `scenarios` |
| `security` | `policies`, `policy`, `roles`, `scopes`, `bindings`, `groups`, `get_group`, `relations`, `decisions`, `decision`, `diff_policy`, `dry_run`, `filter_objects`, `query_objects`, `validate_blueprint` | `create_policy`, `update_policy`, `validate_policy`, `approve_policy`, `publish_policy`, `rollback_policy`, `create_binding`, `delete_binding`, `create_group`, `update_group`, `set_group_members`, `delete_group`, `create_relation`, `delete_relation`, `authorize` |
| `organization` | `tree`, `list_units`, `get_unit`, `attributes_for` | `create_unit`, `delete_unit`, `set_members` |
| `llm_config` | `get`, `status` | `put`, `check`, `validate` |
| `exports` | `export_decisions`, `export_objects` | — |
| `webhooks` | `list_webhooks`, `get_webhook`, `list_deliveries` | `create_webhook`, `update_webhook`, `delete_webhook`, `replay_delivery`, `dead_letters` |
| `event_schemas` | `list`, `get` | `register`, `compatibility` |
| `event_bridges` | `list`, `get` | `create`, `update`, `delete` |
| `async_tasks` | `list_tasks` | `enqueue`, `run_now` |
| `plugin_sandbox` | — | `run_package` |

The action classification above comes from the actual `platform_schema()`
output and is conservative: some read-shaped methods (for example
`rules.evaluate`, `data.test_source`, `objectives.evaluate`) are classified as
write and require confirmation; where a dedicated read tool exists
(`rules_evaluate`, `metric_evaluate`, `app_query_run`) use that instead.

## Guardrails and boundaries

- `platform_manage`/`platform_read` call the same permission-checked use cases
  as HTTP. A viewer still gets `access_denied` for editor/owner actions.
- For a few domains the HTTP adapter owns small extra guards (organization
  reads, async task listing); the MCP dispatcher applies the same guard.
- Blocked actions are absent from `platform_schema`: `capabilities.invoke`
  (use `capability_invoke`), `applications.run_agent` (use `agent_run`),
  internal event-bridge/Webhook transport helpers and sandbox scheduler internals.
- `platform_manage` is **not** an arbitrary HTTP/SQL execution escape hatch.
  Only explicitly whitelisted public use-case domains and methods appear.
- `platform_schema` is dynamic: if the platform gains an action, it appears
  there. If a required action is absent, fall back to the documented HTTP API
  rather than inventing an action name.
