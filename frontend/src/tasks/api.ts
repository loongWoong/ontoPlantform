import { workspaceApi } from "../api";

export type Inputs = Record<string, unknown>;
export type TemplateId = "connect_data" | "create_ontology" | "configure_mapping" | "publish_ontology" |
  "query_objects" | "analyze_anomaly" | "build_dashboard" | "create_rule" | "execute_action" | "diagnose_repair";
export type StepSpec = { id: string; title: string; effect: "check" | "draft" | "confirm" | "execute"; delegable: boolean };
export type Template = {
  id: TemplateId; title: string; category: string; risk: "R1" | "R2" | "R3" | "R4";
  impact: string; route: string; enabled: boolean;
  fields: { key: string; label: string; required: boolean; kind: string; description: string }[];
  steps: StepSpec[];
};
export type Catalog = {
  actor: string; templates: Template[]; has_ontology: boolean; has_published: boolean;
  property_types: string[]; cardinalities: string[]; severities: string[]; transforms: string[]; null_policies: string[];
  model_available?: boolean;
};
export type Selection = {
  candidates: TemplateId[]; object_types: string[]; suggested_inputs: Inputs; needs_choice: boolean;
  source?: string; notice?: string; next_action?: "choose_template" | "choose_object" | "complete_inputs" | "clarify" | "validate";
  missing?:string[]; question?:string; clarifications?:{field:string;message:string}[];
};
export type Property = { name: string; type: string; description?: string; required?: boolean; unit?: string;
  enum?: (string | number)[]; minimum?: number; maximum?: number };
export type ReadPath = {kind:"runtime"} | {
  kind:"virtual"; app_id:string; alias:string; revision:string; params: Inputs;
};
export type Choice = {
  start?:string; end?:string; app_id?: string; alias?: string; revision?: string; window_days?: number;
  inputs?: {name: string; property: string; op: string; type: string}[];
  id: string; label: string; kind?: string; current?: boolean; unavailable?: boolean; version?: number;
  role?: string; created_at?: string; target_type?: string; object_type?: string; schema_version?: number;
  properties?: Property[]; identity?: string[]; columns?: string[]; affected_fields?: string[];
  params_schema?: Record<string, Omit<Property, "name">>; description?: string;
};
export type Problem = { field: string; code: string; message: string };
export type Preview = { valid: boolean; issues: Problem[]; preview_digest: string | null; impact: string; risk: string };
export type Page<T> = { items: T[]; total: number; offset: number; next_offset: number | null };
export type Summary = { id: string; template_id: TemplateId; title: string; status: string; owner: string;
  steps_total: number; steps_done: number; current?: { id: string; title: string }; updated_at: string; subject?: string };
export type Grant = { grant_ref: string; task_id: string; task: Summary; delegate_ref: string; delegator: string;
  scope: string[]; expires_at: string; constraints: { steps?: string[] } };
export type ReviewStub = { approval_ref: string; action: string; target: string; requester: string; expires_at: string };
export type Review = ReviewStub & { status: string; params: Inputs; before: Inputs; affected_fields: string[];
  can_review: boolean; restricted: boolean; stale: boolean; comment: string; approver?: string; receipt_ref?: string };
export type Step = { id: string; title: string; status: string; error?: string; attempts: number;
  requires_approval: boolean; result?: Inputs; finished_at?: string };
export type PracticeEvent = "select" | "hint" | "human" | "assistant" | "answer" | "stop";
export type Practice = {
  practice_id: string; practice_version: number; task_id: string | null; attempt: number;
  status: "choosing" | "active" | "stopped" | "completed"; object_type?: string;
  started_at: string; finished_at?: string; elapsed_ms: number; within_15_minutes: boolean | null;
  help: { hint: number; assistant: number; human: number }; help_at: Record<string, number>;
  help_count: number; wrong_answers: number; empty_result?: boolean;
};
export type PracticeSummary = { enabled: boolean; attempts: number; first: Practice | null; latest: Practice | null };
export type Run = {
  practice?: Practice;
  id: string; owner: string; template_id: TemplateId; plan_ref: string; status: string; plan_stale?: boolean;
  checkpoint_version: number; steps: Step[]; inputs: Inputs; results: Record<string, Inputs>; updated_at: string;
  revision_mode?: "revise" | "repair_mapping" | "request_again" | null;
  created_at: string; replaced_by?: string; replaces?: string;
  history: { actor: string; event: string; at: string; step_id?: string; outcome?: string }[];
};
export type Progress = {
  task_id: string; title: string; template_id: TemplateId; steps_done: number; step: string | null; step_title?: string;
  status: string; steps: Step[]; read_only?: boolean; can_resume: boolean; can_run_checks: boolean; next_action: string; checkpoint_version: number;
  error?: string; checks_completed?:string[]; pending_inputs: Inputs; proposal_by?: string; missing: string[];
};
export type TaskUpdate = { task_id: string; step_id?: string; status: string; checkpoint_version: number;
  error?: string; reconciliation?: string };
export type TableData = { title?: string; rows: Inputs[]; total: number; has_more?: boolean; query_ref?: string;
  evidence_ref?: string; unit?: string };
export type TaskResult =
  | { kind: "objects"; columns?: {name:string;type?:string;description?:string;unit?:string}[]; merged_duplicates:number; conflict_count:number; identity_masked:boolean;
      sources: {kind:string; alias?:string; revision?:string; returned:number; pages?:number; read_at?:string}[];
      differences: Inputs[]; lineage: {source:string; paths:string[]; conflicts:number}[]; total: number; has_more: boolean; rows: { id: string; type: string; properties: Inputs }[] }
  | { kind: "dashboard"; artifact_ref: string; tables: TableData[] }
  | { kind: "receipt"; receipt_ref: string; changes: { field: string; before: unknown; after: unknown }[] }
  | { kind: "rule" | "inventory"; tables: TableData[] };
export type Evidence = { evidence: { title: string; finished_at: string; summary: Inputs }[] };
export type Resource = "history" | "paths" | "sources" | "assets" | "drafts" | "objects" | "instances" | "releases" |
  "queries" | "rules" | "actions" | "members" | "capabilities";

const { get, post } = workspaceApi;
const key = encodeURIComponent;
const path = (name: string) => "/task-guide/" + name;
const page = <T,>(wid: string, name: string, params: Record<string, string>) =>
  get<Page<T>>(wid, path(name) + "?" + new URLSearchParams(params));

export const taskApi = {
  practice: (w: string) => get<PracticeSummary>(w, path("practice")),
  startPractice: (w: string, previous_attempts: number) =>
    post<Practice>(w, path("practice/start"), {previous_attempts}),
  recordPractice: (w: string, s: Practice, event: PracticeEvent, value?: string) =>
    post<Practice>(w, path("practice/record"), {practice_id:s.practice_id, practice_version:s.practice_version, event, value}),
  catalog: (w: string) => get<Catalog>(w, path("catalog")),
  recommend: (w: string, intent: string, model = false) =>
    post<Selection>(w, path("recommend"), { intent, model }, 35000),
  options: (w: string, resource: Resource, parent = "", offset = 0, search = "") =>
    page<Choice>(w, "options", { resource, parent, offset: String(offset), limit: "100", search }),
  tasks: (w: string, offset = 0, status = "") =>
    page<Summary>(w, "tasks", { offset: String(offset), limit: "12", status }),
  grants: (w: string, task_id = "", offset = 0, direction: "all" | "incoming" | "issued" = "all") =>
    page<Grant>(w, "grants", { task_id, offset: String(offset), direction }),
  reviews: (w: string, offset = 0) => page<ReviewStub>(w, "reviews", { offset: String(offset) }),
  review: (w: string, id: string) => get<Review>(w, path("reviews/" + key(id))),
  decide: (w: string, approval_ref: string, approved: boolean, comment: string) =>
    post(w, "/action/approve", { approval_ref, approved, comment }),
  validate: (w: string, template_id: string, inputs: Inputs) =>
    post<Preview>(w, path("validate"), { template_id, inputs }),
  begin: (w: string, task_id: string, template_id: string, inputs: Inputs, preview_digest: string, original?: Run) =>
    original ? post<Run>(w, path("revise"), { task_id: original.id, replacement_id: task_id, inputs,
      checkpoint_version: original.checkpoint_version, preview_digest }) :
      post<Run>(w, path("begin"), { task_id, template_id, inputs, preview_digest }),
  get: (w: string, id: string) => get<Run>(w, "/task-run/" + key(id)),
  saveVerifiedQuery: (w: string, run: Run) => post<{query_ref:string; object_type:string}>(w, path("save-query"),
    { task_id:run.id, checkpoint_version:run.checkpoint_version }, 90000),
  result: (w: string, id: string) => get<TaskResult>(w, path("results/" + key(id))),
  checks: (w: string, id: string, checkpoint_version: number, grant_ref?: string) =>
    post<Progress>(w, "/task/" + key(id) + "/checks", { checkpoint_version, grant_ref }, 90000),
  resume: (w: string, id: string, checkpoint_version: number, approve_step?: string, grant_ref?: string) =>
    post<TaskUpdate>(w, "/task/" + key(id) + "/resume",
      { checkpoint_version, grant_ref, patch: approve_step ? { approve_step } : {} }, 90000),
  cancel: (w: string, run: Run) =>
    post<Run>(w, "/task-run/" + key(run.id) + "/cancel", { checkpoint_version: run.checkpoint_version }),
  reconcile: (w: string, run: Run) =>
    post<TaskUpdate>(w, "/task-run/" + key(run.id) + "/reconcile", { checkpoint_version: run.checkpoint_version }),
  grant: (w: string, task_id: string, user: string, minutes: number, steps: string[], propose: boolean) =>
    post<{ grant_ref: string }>(w, "/task/handoff", {
      task_id, delegate_ref: "user:" + user, expires_at: new Date(Date.now() + minutes * 60000).toISOString(),
      scope: { operations: ["task.read", "evidence.read", ...(steps.length ? ["task.resume"] : []),
        ...(propose ? ["input.write"] : [])], steps },
    }),
  revoke: (w: string, grant_ref: string) => post(w, "/task/revoke", { grant_ref }),
  progress: (w: string, id: string, grant?: string) => get<Progress>(w, "/task/" + key(id) +
    "/progress" + (grant ? "?grant_ref=" + key(grant) : "")),
  evidence: (w: string, g: Grant) => get<Evidence>(w, "/task/" + key(g.task_id) + "/evidence?grant_ref=" + key(g.grant_ref)),
  propose: (w: string, g: Grant, patch: Inputs) =>
    post(w, "/task/" + key(g.task_id) + "/input", { grant_ref: g.grant_ref, patch }),
  draft: (w: string) => post<{draft_ref: string}>(w, "/ontology/drafts", {}),
  saveQuery: (w: string, type_ref: string) =>
    post<{ query_ref: string }>(w, "/query-refine/create", { kind: "object", type_ref, limit: 50 }),
  bindAction: (w: string, cap: Choice, affected_fields: string[]) =>
    post<{action_ref: string}>(w, "/action/register", { name: cap.label, target_type: cap.target_type,
      capability_id: cap.id, affected_fields, requires_approval: true }),
};

