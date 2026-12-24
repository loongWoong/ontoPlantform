# OntoPlatform interaction playbooks

`BASE`, `W` and `ACTOR` mean the platform URL, workspace id and authorized
actor. HTTP examples use the local `user` convention; replace it with your
deployed credential where applicable. Use MCP tools when your server exposes
them; paths below are the HTTP fallback and the source of truth for what each
tool should do.

## 1. Diagnose one object

Purpose: answer “why is this vehicle/toll-station in this state?” from facts.

1. Describe: get the ontology type (properties, identity, relations) and
   `platform_describe` / `workspace_describe` for versions and actor role.
2. Read the object:

   ```bash
   curl -s "$BASE/api/workspaces/$W/state/get?ref=Vehicle%2FV002&user=$ACTOR"
   ```

3. Read evidence:

   ```bash
   curl -s "$BASE/api/workspaces/$W/state/evidence?ref=Vehicle%2FV002&user=$ACTOR"
   ```

   Use `evaluations[].hit` only where true, quote `ruleId`/version/input/condition
   and timestamp. `conflicts` means two rules fired with a declared conflict;
   ask a human to decide — do not pick one silently.
4. Follow relations with `/state/related`; inspect `missing`, `truncated` or
   access errors rather than filling gaps.
5. Answer in this shape: **observed object → rule evidence → related context →
   recommendations / unknowns**. Never turn a recommendation into an execution
   without the next playbook and explicit permission.

## 2. Explain rules / recommend an action

```bash
curl -s "$BASE/api/workspaces/$W/rules?user=$ACTOR"
curl -s "$BASE/api/workspaces/$W/rules/graph?user=$ACTOR"
curl -s -X POST "$BASE/api/workspaces/$W/rules/evaluate" \
  -H 'content-type: application/json' \
  -d '{"user":"'"$ACTOR"'","refs":["Vehicle/V002"]}'
curl -s -X POST "$BASE/api/workspaces/$W/rules/recommend" \
  -H 'content-type: application/json' \
  -d '{"user":"'"$ACTOR"'","ref":"Vehicle/V002"}'
```

- `recommendations.recommended_actions` survived object-type, precondition and
  actor-permission checks. `blocked_actions[].reason` explains why an action is
  not available (`precondition_not_met`, `permission_required`, ...).
- Still read `capability_describe` before invoking; a recommendation is not a
  confirmation.
- `conflicts` means multiple rules hit and require human adjudication.
- `rule_order` is derivation order; dependencies do not change independent
  condition evaluation in the current implementation.

## 3. Execute one business capability safely

1. Read the capability list and the selected capability's input schema,
   preconditions, postconditions, risk and approval expectations:

   ```bash
   curl -s "$BASE/api/workspaces/$W/capabilities?user=$ACTOR"
   ```

2. Confirm the exact target exists with `object_get`, then show the user:
   function, target, args, precondition, expected effect, risk. Ask a direct
   yes/no question. A user asking “what would happen?” is not confirmation.
3. Generate a fresh client-side idempotency key for this intent and invoke:

   ```bash
   curl -s -X POST "$BASE/api/workspaces/$W/invoke" \
     -H 'content-type: application/json' \
     -d '{"user":"'"$ACTOR"'","function":"Vehicle.recharge",
          "target":"Vehicle/V001","args":{"amount":50},
          "idempotency_key":"my-intent-uuid"}'
   ```

   Never set `idempotency_key` to another actor's key or reuse it for a different
   argument set.
4. Parse the whole result: `ok`, `status`, `output`, `changes`,
   `verification`, `execution_id`, `idempotent_replay`.
   `status=failed` or `unknown` is not success. Render only what the result
   reports.
5. Verify by reading the target again and calling `evidence_get`; mention any
   postcondition failure. Reusing the same key for the same intent is safe;
   for `unknown` read the execution/ledger state before asking the user whether
   to retry. No blind retry.

For the legacy MCP `capability_invoke`, remember it has no idempotency input
and uses `admin`: use HTTP `/invoke` with a real `idempotency_key` for a real
write.

## 4. Evaluate a metric and prove its source

```bash
curl -s "$BASE/api/workspaces/$W/business-metrics?user=$ACTOR"
curl -s -X POST "$BASE/api/workspaces/$W/business-metrics/average_fee/evaluate" \
  -H 'content-type: application/json' \
  -d '{"user":"'"$ACTOR"'","at":"2026-12-24T10:00:00Z"}'
curl -s "$BASE/api/workspaces/$W/lineage/metric?key=average_fee&user=$ACTOR"
```

Report the metric version, time/window, inclusion/null/outside-window counts,
and the lineage source/time. If the result is missing a field or the query
failed, do not present it as zero. A business metric is not a rule verdict.

## 5. Run an application query or preview a page

1. `GET .../applications` → pick `app_id`, `query alias` or page id; inspect the
   application spec if labels are ambiguous.
2. Named query:

   ```bash
   curl -s -X POST "$BASE/api/workspaces/$W/applications/$AID/query" \
     -H 'content-type: application/json' \
     -d '{"user":"'"$ACTOR"'","alias":"set_low","params":{"limit":50}}'
   ```

   Read `meta.plan`, `meta.steps`, `meta.complete`, `next_cursor`. A partial
   page is not a total. External source errors have their own codes — do not
   call them empty.
3. Page preview:

   ```bash
   curl -s -X POST "$BASE/api/workspaces/$W/applications/$AID/pages/vehicles/preview" \
     -H 'content-type: application/json' \
     -d '{"user":"'"$ACTOR"'","params":{"max_balance":200}}'
   ```

   The response contains components, applied filters, `as_actor`, and links
   carrying typed parameter values. It was evaluated under this actor's
   row/field policy. Do not claim a page is viewer-safe without checking
   `as_actor` and not attempting a viewer-only call.

## 6. Interpret failure and unknown data

| Situation | Do this |
|---|---|
| `access_denied` | Stop. Ask an owner for access; do not retry as admin. |
| `query_not_configured` / no external read plan | Say configured mapping is missing; use another declared path if applicable. |
| `query_source_timeout` | Report source timeout; retry only if `retryable` and the user permits. |
| `query_field_mismatch` | Source field changed; report mapping drift and ask to fix, not return zero rows. |
| `validation` | Read the field/message, correct the request or ask the user. |
| `execution_in_progress` | Same key already running; wait/read result using the record, do not create a second key. |
| `unknown` | Effect uncertain; do not mark success or auto-retry. Use execution record and ask. |
| `truncated` / `has_more` | Fetch next page with cursor/offset before totals or sweeping claims. |
| No model on `agent_run` | Tell the user they can configure a workspace model, or use deterministic `ask` / rule-pack templates. |

Every failure answer should include: code, what failed, whether retry is safe,
and the next concrete read. Unless the platform returns evidence, don't convert
an error into “there are no matching objects”.

## 7. Before changing ontology, rules or policy

Read first with `/ontology`, `/runtime`, `/rules`, `/security/policies`. Use
validate/lint/simulate/preview dry runs where available. Any publish, rollback,
delete, membership or policy mutation is an explicit user-requested change, not
an inference from “please improve”. State what will change, that it creates a
new version (or draft), and who can approve it.
