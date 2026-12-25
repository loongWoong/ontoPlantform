/** Dependency-free TypeScript SDK for the OntoPlatform HTTP API (M03.2). */

export type Json = string | number | boolean | null | Json[] | { [key: string]: Json };

export class OntoError extends Error {
  readonly code: string;
  readonly status: number;
  readonly retryable: boolean;
  constructor(message: string, opts: { code?: string; status?: number; retryable?: boolean } = {}) {
    super(message);
    this.name = "OntoError";
    this.code = opts.code ?? "error";
    this.status = opts.status ?? 0;
    this.retryable = opts.retryable ?? false;
  }
}
export class OntoValidationError extends OntoError {}
export class OntoAccessDeniedError extends OntoError {}
export class OntoNotFoundError extends OntoError {}
export class OntoConflictError extends OntoError {}
export class OntoConnectionError extends OntoError {}

const ERROR_TYPES: Record<string, typeof OntoError> = {
  validation: OntoValidationError,
  access_denied: OntoAccessDeniedError,
  not_found: OntoNotFoundError,
  conflict: OntoConflictError,
  execution_in_progress: OntoConflictError,
};

export interface ClientOptions {
  baseUrl: string;
  actor?: string;
  token?: string;
  timeoutMs?: number;
  fetchImpl?: typeof fetch;
}

export interface Grant {
  grant_ref: string;
  workspace_id: string;
  task_id: string;
  delegate_ref: string;
  scope: string[];
  status: "active" | "revoked";
  expires_at: string;
  created_at: string;
  revoked_at?: string | null;
}

export interface TaskProgress {
  task_id: string;
  workspace_id: string;
  status: string;
  state: string;
  version: number;
  context_ref: string;
  pending_inputs: Record<string, Json>;
  focus: Json[];
  choices: Json[];
  filters: Record<string, Json>;
  delegation?: { grant_ref: string; scope: string[]; expires_at: string } | null;
}

type Query = Record<string, string | number | boolean | undefined | null>;

export class OntoClient {
  readonly baseUrl: string;
  private readonly actor?: string;
  private readonly token?: string;
  private readonly timeoutMs: number;
  private readonly fetchImpl: typeof fetch;

  constructor(options: ClientOptions) {
    this.baseUrl = options.baseUrl.replace(/\/+$/, "");
    this.actor = options.actor ?? "admin";
    this.token = options.token;
    this.timeoutMs = options.timeoutMs ?? 30_000;
    this.fetchImpl = options.fetchImpl ?? fetch;
  }

  private url(path: string, query: Query = {}): string {
    const params = new URLSearchParams();
    if (this.token === undefined && this.actor) params.set("user", this.actor);
    for (const [key, value] of Object.entries(query)) {
      if (value !== undefined && value !== null) params.set(key, String(value));
    }
    const q = params.toString();
    return `${this.baseUrl}${path}${q ? `?${q}` : ""}`;
  }

  async request<T = unknown>(method: string, path: string, body?: Json,
                             query: Query = {}): Promise<T> {
    const controller = new AbortController();
    const timer = setTimeout(() => controller.abort(), this.timeoutMs);
    const headers: Record<string, string> = {};
    if (this.token !== undefined) headers.Authorization = `Bearer ${this.token}`;
    let payload = body;
    if (this.token === undefined && this.actor && body !== null &&
        typeof body === "object" && !Array.isArray(body)) {
      // Loopback local mode accepts the declared user in a JSON POST body.
      payload = { ...(body as Record<string, Json>), user: this.actor };
    }
    if (payload !== undefined) headers["Content-Type"] = "application/json";
    try {
      const response = await this.fetchImpl(this.url(path, query), {
        method, headers, signal: controller.signal,
        body: payload === undefined ? undefined : JSON.stringify(payload),
      });
      const text = await response.text();
      let parsed: any = null;
      try { parsed = text ? JSON.parse(text) : null; } catch { parsed = { error: text }; }
      if (!response.ok) {
        const code = String(parsed?.code ?? "http_error");
        const ErrorType = ERROR_TYPES[code] ?? OntoError;
        throw new ErrorType(String(parsed?.error ?? text ?? response.status), {
          code, status: response.status, retryable: Boolean(parsed?.retryable),
        });
      }
      return parsed as T;
    } catch (error) {
      if (error instanceof OntoError) throw error;
      if ((error as Error)?.name === "AbortError")
        throw new OntoConnectionError("request timed out", { code: "timeout", retryable: true });
      throw new OntoConnectionError(String((error as Error)?.message ?? error),
                                    { code: "connection_error", retryable: true });
    } finally {
      clearTimeout(timer);
    }
  }

  health(): Promise<Json> { return this.request("GET", "/api/health"); }

  async contextResolve(workspaceId: string, taskId: string,
                       opts: { focusRefs?: Json[]; filters?: Record<string, Json>;
                               selection?: Json[]; timezone?: string } = {}): Promise<Json> {
    return this.request("POST", `/api/workspaces/${workspaceId}/context/resolve`, {
      task_id: taskId, focus_refs: opts.focusRefs ?? null, filters: opts.filters ?? null,
      selection: opts.selection ?? null, timezone: opts.timezone ?? null,
    });
  }

  async startTask(workspaceId: string, taskId: string,
                  opts: Parameters<OntoClient["contextResolve"]>[2] = {}): Promise<TaskReference> {
    await this.contextResolve(workspaceId, taskId, opts);
    return this.task(workspaceId, taskId);
  }

  task(workspaceId: string, taskId: string): TaskReference {
    return new TaskReference(this, workspaceId, taskId);
  }

  async handoff(workspaceId: string, taskId: string, delegateRef: string,
                scope: string[] | string, expiresAt?: string): Promise<string> {
    const result = await this.request<{ grant_ref: string }>(
      "POST", `/api/workspaces/${workspaceId}/task/handoff`,
      { task_id: taskId, delegate_ref: delegateRef, scope, expires_at: expiresAt ?? null });
    return result.grant_ref;
  }

  getGrant(workspaceId: string, grantRef: string): Promise<Grant> {
    return this.request("GET", `/api/workspaces/${workspaceId}/task/grant/${grantRef}`);
  }

  revokeHandoff(workspaceId: string, grantRef: string): Promise<Grant> {
    return this.request("POST", `/api/workspaces/${workspaceId}/task/revoke`,
                        { grant_ref: grantRef });
  }

  invokeChannel(workspaceId: string, capabilityId: string, payload: Json = {},
                opts: { previewRef?: string; write?: boolean } = {}): Promise<Json> {
    return this.request("POST", `/api/workspaces/${workspaceId}/channel/invoke`, {
      capability_id: capabilityId, payload, preview_ref: opts.previewRef ?? null,
      write: opts.write ?? false,
    });
  }

  validateCapability(workspaceId: string, capabilityId: string, input: Json = {},
                     opts: { resourceVersion?: string; target?: string } = {}): Promise<Json> {
    return this.request("POST", `/api/workspaces/${workspaceId}/capabilities/${capabilityId}/validate`, {
      input, resource_version: opts.resourceVersion ?? null, target: opts.target ?? null,
    });
  }

  inspectExecution(workspaceId: string, executionId: string): Promise<Json> {
    return this.request("GET", `/api/workspaces/${workspaceId}/executions/${executionId}/inspect`);
  }

  async waitExecution(workspaceId: string, executionId: string,
                      opts: { timeoutMs?: number; intervalMs?: number } = {}): Promise<Json> {
    const deadline = Date.now() + (opts.timeoutMs ?? 30_000);
    for (;;) {
      const result = await this.inspectExecution(workspaceId, executionId) as any;
      if (!["running", "claimed"].includes(String(result?.status))) return result;
      if (Date.now() >= deadline)
        throw new OntoConnectionError(`execution ${executionId} still ${result?.status}`,
                                      { code: "timeout", retryable: true });
      await new Promise(resolve => setTimeout(resolve, opts.intervalMs ?? 250));
    }
  }

  iterContextRead(workspaceId: string, contextRef: string, limit = 20):
      PageIterator<Json> {
    return new PageIterator<Json>(this, `/api/workspaces/${workspaceId}/context/read`,
      { context_ref: contextRef, limit }, "POST", "items", "next_cursor");
  }
}

export class PageIterator<T> implements AsyncIterableIterator<T> {
  private readonly client: OntoClient;
  private readonly path: string;
  private readonly params: Record<string, Json>;
  private readonly method: "GET" | "POST";
  private readonly itemsKey: string;
  private readonly cursorKey: string;
  private cursor: Json | null = null;
  private done = false;
  private buffer: T[] = [];
  private index = 0;

  constructor(client: OntoClient, path: string, params: Record<string, Json>,
              method: "GET" | "POST" = "GET", itemsKey = "items", cursorKey = "next_cursor") {
    this.client = client;
    this.path = path;
    this.params = params;
    this.method = method;
    this.itemsKey = itemsKey;
    this.cursorKey = cursorKey;
  }

  [Symbol.asyncIterator](): AsyncIterableIterator<T> { return this; }

  async next(): Promise<IteratorResult<T>> {
    for (;;) {
      if (this.index < this.buffer.length)
        return { value: this.buffer[this.index++], done: false };
      if (this.done) return { value: undefined as T, done: true };
      const body = { ...this.params, ...(this.cursor === null ? {} : { cursor: this.cursor }) };
      const page = this.method === "POST"
        ? await this.client.request("POST", this.path, body) as any
        : await this.client.request("GET", this.path, undefined, body as Query) as any;
      this.buffer = (page?.[this.itemsKey] ?? []) as T[];
      this.index = 0;
      this.cursor = (page?.[this.cursorKey] ?? null) as Json | null;
      if (this.cursor === null) this.done = true;
    }
  }
}

export class TaskReference {
  constructor(private readonly client: OntoClient,
              readonly workspaceId: string, readonly taskId: string) {}

  progress(grantRef?: string): Promise<TaskProgress> {
    return this.client.request("GET",
      `/api/workspaces/${this.workspaceId}/task/${this.taskId}/progress`, undefined,
      { grant_ref: grantRef });
  }

  evidence(grantRef?: string, cursor = 0, limit = 20): Promise<Json> {
    return this.client.request("GET",
      `/api/workspaces/${this.workspaceId}/task/${this.taskId}/evidence`, undefined,
      { grant_ref: grantRef, cursor, limit });
  }

  submitInput(patch: Record<string, Json>, grantRef?: string): Promise<Json> {
    return this.client.request("POST",
      `/api/workspaces/${this.workspaceId}/task/${this.taskId}/input`,
      { grant_ref: grantRef ?? null, patch });
  }

  resume(checkpointVersion: number, patch: Json = {}, grantRef?: string): Promise<Json> {
    return this.client.request("POST",
      `/api/workspaces/${this.workspaceId}/task/${this.taskId}/resume`,
      { grant_ref: grantRef ?? null, checkpoint_version: checkpointVersion, patch });
  }

  handoff(delegateRef: string, scope: string[] | string, expiresAt?: string): Promise<string> {
    return this.client.handoff(this.workspaceId, this.taskId, delegateRef, scope, expiresAt);
  }

  revoke(grantRef: string): Promise<Grant> {
    return this.client.revokeHandoff(this.workspaceId, grantRef);
  }
}
