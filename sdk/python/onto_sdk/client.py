"""Dependency-free Python SDK for the OntoPlatform HTTP API (M03.2)."""

from __future__ import annotations

from dataclasses import dataclass
import json
from http.client import HTTPException
import time
from typing import Any, Iterator
import urllib.error
import urllib.parse
import urllib.request


class OntoError(Exception):
    def __init__(self, message: str, *, code: str = "error",
                 status: int = 0, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.status = status
        self.retryable = retryable


class OntoValidationError(OntoError):
    pass


class OntoAccessDeniedError(OntoError):
    pass


class OntoNotFoundError(OntoError):
    pass


class OntoConflictError(OntoError):
    pass


class OntoConnectionError(OntoError):
    pass


class OntoTimeoutError(OntoError):
    pass


_ERRORS = {
    "validation": OntoValidationError,
    "access_denied": OntoAccessDeniedError,
    "not_found": OntoNotFoundError,
    "conflict": OntoConflictError,
    "execution_in_progress": OntoConflictError,
}


class OntoClient:
    """HTTP client.  Pass an actor for loopback development or a bearer token.

    The actor/workspace are never accepted from the request payload by the
    server; they are attached here as transport context only.
    """

    def __init__(self, base_url: str, *, actor: str | None = "admin",
                 token: str | None = None, timeout: float = 30.0,
                 opener: Any = None):
        self.base_url = base_url.rstrip("/")
        self.actor = actor
        self.token = token
        self.timeout = timeout
        self._opener = opener or urllib.request.urlopen

    def __enter__(self):
        return self

    def __exit__(self, *_exc):
        return None

    def _url(self, path: str, query: dict[str, Any] | None = None) -> str:
        params = {}
        if self.token is None and self.actor:
            params["user"] = self.actor
        params.update({key: value for key, value in (query or {}).items()
                       if value is not None})
        return self.base_url + path + ("?" + urllib.parse.urlencode(params) if params else "")

    def request(self, method: str, path: str, body: dict | None = None,
                query: dict | None = None) -> Any:
        payload = dict(body) if isinstance(body, dict) else body
        if self.token is None and self.actor and isinstance(payload, dict):
            # Loopback local mode accepts the declared user in a JSON POST
            # body; the server pops it before business handlers run.
            payload["user"] = self.actor
        data = None if payload is None else json.dumps(payload).encode("utf-8")
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if self.token:
            headers["Authorization"] = "Bearer " + self.token
        req = urllib.request.Request(self._url(path, query), data=data,
                                     headers=headers, method=method)
        task_endpoint = any(fragment in path for fragment in ("/task/", "/task-run/", "/task-guide/"))
        may_retry = method == "GET" or not task_endpoint
        try:
            with self._opener(req, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
                result = json.loads(raw) if raw else None
                if task_endpoint and (not isinstance(result, dict) or not result):
                    raise ValueError("missing task response")
                if ("/task/" in path and path.endswith(("/progress", "/checks", "/resume"))
                        and (not result.get("task_id") or not result.get("status")
                             or type(result.get("version")) is not int)):
                    raise ValueError("missing task checkpoint")
                return result
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", "replace")
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            cls = _ERRORS.get(str(payload.get("code")), OntoError)
            raise cls(str(payload.get("error") or raw or exc),
                      code=str(payload.get("code") or "http_error"),
                      status=exc.code,
                      retryable=bool(payload.get("retryable", False))) from None
        except (ValueError, HTTPException) as exc:
            raise OntoConnectionError("Invalid response. Check current state before continuing.",
                                      code="invalid_response", retryable=may_retry) from exc
        except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
            reason = getattr(exc, "reason", exc)
            if isinstance(reason, TimeoutError):
                raise OntoTimeoutError(str(reason), code="timeout",
                                       retryable=may_retry) from None
            raise OntoConnectionError(str(reason), code="connection_error",
                                      retryable=may_retry) from None

    # ---- first-class SDK surfaces ------------------------------------
    def health(self) -> dict:
        return self.request("GET", "/api/health")

    def context_resolve(self, workspace_id: str, task_id: str, *,
                        focus_refs: list[Any] | None = None,
                        filters: dict | None = None,
                        selection: list[Any] | None = None,
                        timezone: str | None = None) -> dict:
        return self.request("POST", f"/api/workspaces/{workspace_id}/context/resolve", {
            "task_id": task_id, "focus_refs": focus_refs, "filters": filters,
            "selection": selection, "timezone": timezone})

    def start_task(self, workspace_id: str, task_id: str, **kwargs: Any) -> "TaskReference":
        self.context_resolve(workspace_id, task_id, **kwargs)
        return TaskReference(self, workspace_id, task_id)

    def guide(self, workspace_id: str) -> "TaskGuide":
        """Workspace task catalog, validation, start, approvals and grants."""
        return TaskGuide(self, workspace_id)

    def task(self, workspace_id: str, task_id: str) -> "TaskReference":
        return TaskReference(self, workspace_id, task_id)

    def handoff(self, workspace_id: str, task_id: str, delegate_ref: str,
                scope: list[str] | str | dict, expires_at: str | None = None) -> str:
        result = self.request("POST", f"/api/workspaces/{workspace_id}/task/handoff", {
            "task_id": task_id, "delegate_ref": delegate_ref,
            "scope": scope, "expires_at": expires_at})
        return str(result["grant_ref"])

    def get_grant(self, workspace_id: str, grant_ref: str) -> dict:
        return self.request("GET", f"/api/workspaces/{workspace_id}/task/grant/{grant_ref}")

    def revoke_handoff(self, workspace_id: str, grant_ref: str) -> dict:
        return self.request("POST", f"/api/workspaces/{workspace_id}/task/revoke",
                            {"grant_ref": grant_ref})

    def invoke(self, workspace_id: str, capability_id: str, payload: dict | None = None,
               *, preview_ref: str | None = None, write: bool = False) -> dict:
        return self.request("POST", f"/api/workspaces/{workspace_id}/channel/invoke", {
            "capability_id": capability_id, "payload": payload or {},
            "preview_ref": preview_ref, "write": bool(write)})

    def validate_capability(self, workspace_id: str, capability_id: str,
                            input: dict | None = None, *,
                            resource_version: str | None = None,
                            target: str | None = None) -> dict:
        return self.request("POST",
            f"/api/workspaces/{workspace_id}/capabilities/{capability_id}/validate",
            {"input": input or {}, "resource_version": resource_version,
             "target": target})

    def inspect_execution(self, workspace_id: str, execution_id: str) -> dict:
        return self.request("GET",
            f"/api/workspaces/{workspace_id}/executions/{execution_id}/inspect")

    def wait_execution(self, workspace_id: str, execution_id: str, *,
                       timeout: float = 30.0, interval: float = 0.25) -> dict:
        deadline = time.monotonic() + timeout
        while True:
            result = self.inspect_execution(workspace_id, execution_id)
            if result.get("status") not in ("running", "claimed"):
                return result
            if time.monotonic() >= deadline:
                raise OntoTimeoutError(
                    f"execution {execution_id!r} still {result.get('status')!r}",
                    code="timeout", retryable=True)
            time.sleep(interval)

    def iter_context_evidence(self, workspace_id: str, context_ref: str, *,
                              limit: int = 20) -> Iterator[dict]:
        return PageIterator(self,
            f"/api/workspaces/{workspace_id}/context/read",
            {"context_ref": context_ref, "limit": limit},
            method="POST", items_key="items", cursor_key="next_cursor")


class PageIterator:
    """Iterator over ``items`` using the server's opaque next_cursor."""

    def __init__(self, client: OntoClient, path: str, params: dict | None = None,
                 *, method: str = "GET", body_key: str | None = None,
                 items_key: str = "items", cursor_key: str = "next_cursor"):
        self.client = client
        self.path = path
        self.params = dict(params or {})
        self.method = method
        self.body_key = body_key
        self.items_key = items_key
        self.cursor_key = cursor_key
        self._cursor = None
        self._done = False
        self._buffer: list[dict] = []
        self._index = 0

    def __iter__(self) -> "PageIterator":
        return self

    def __next__(self) -> dict:
        while True:
            if self._index < len(self._buffer):
                item = self._buffer[self._index]
                self._index += 1
                return item
            if self._done:
                raise StopIteration
            query = dict(self.params)
            if self._cursor is not None:
                query["cursor"] = self._cursor
            if self.method == "POST":
                page = self.client.request("POST", self.path, query)
            else:
                page = self.client.request("GET", self.path, query=query)
            self._buffer = page.get(self.items_key) or []
            self._index = 0
            self._cursor = page.get(self.cursor_key)
            if self._cursor is None:
                self._done = True


@dataclass
class TaskReference:
    client: OntoClient
    workspace_id: str
    task_id: str

    @property
    def _path_id(self) -> str:
        return urllib.parse.quote(self.task_id, safe="")

    def progress(self, grant_ref: str | None = None) -> dict:
        return self.client.request("GET",
            f"/api/workspaces/{self.workspace_id}/task/{self._path_id}/progress",
            query={"grant_ref": grant_ref})

    def evidence(self, grant_ref: str | None = None, *, cursor: int = 0,
                 limit: int = 20) -> dict:
        return self.client.request("GET",
            f"/api/workspaces/{self.workspace_id}/task/{self._path_id}/evidence",
            query={"grant_ref": grant_ref, "cursor": cursor, "limit": limit})

    def submit_input(self, patch: dict, grant_ref: str | None = None) -> dict:
        return self.client.request("POST",
            f"/api/workspaces/{self.workspace_id}/task/{self._path_id}/input",
            {"grant_ref": grant_ref, "patch": patch})

    def resume(self, checkpoint_version: int, patch: dict | None = None,
               grant_ref: str | None = None) -> dict:
        return self.client.request("POST",
            f"/api/workspaces/{self.workspace_id}/task/{self._path_id}/resume",
            {"grant_ref": grant_ref, "checkpoint_version": checkpoint_version,
             "patch": patch or {}})

    def run_checks(self, checkpoint_version: int, grant_ref: str | None = None, *, limit: int = 10) -> dict:
        """Advance only checks allowed by this grant. A write always returns control."""
        return self.client.request("POST",
            f"/api/workspaces/{self.workspace_id}/task/{self._path_id}/checks",
            {"checkpoint_version": checkpoint_version, "grant_ref": grant_ref, "limit": limit})

    def get(self) -> dict:
        return self.client.request("GET", f"/api/workspaces/{self.workspace_id}/task-run/{self._path_id}")

    def result(self) -> dict:
        return self.client.request("GET", f"/api/workspaces/{self.workspace_id}/task-guide/results/{self._path_id}")

    def save_query(self, checkpoint_version: int) -> dict:
        """Save this verified object query once as a dashboard data source."""
        return self.client.request("POST", f"/api/workspaces/{self.workspace_id}/task-guide/save-query",
                                   {"task_id": self.task_id, "checkpoint_version": checkpoint_version})

    def cancel(self, checkpoint_version: int) -> dict:
        return self.client.request("POST", f"/api/workspaces/{self.workspace_id}/task-run/{self._path_id}/cancel",
                                   {"checkpoint_version": checkpoint_version})

    def reconcile(self, checkpoint_version: int) -> dict:
        """Check the underlying receipt without issuing a new operation."""
        return self.client.request("POST", f"/api/workspaces/{self.workspace_id}/task-run/{self._path_id}/reconcile",
                                   {"checkpoint_version": checkpoint_version})

    def revise(self, checkpoint_version: int, inputs: dict, preview_digest: str, replacement_id: str) -> dict:
        return self.client.request("POST", f"/api/workspaces/{self.workspace_id}/task-guide/revise",
            {"task_id": self.task_id, "checkpoint_version": checkpoint_version, "inputs": inputs,
             "preview_digest": preview_digest, "replacement_id": replacement_id})

    def handoff(self, delegate_ref: str, scope: list[str] | str | dict,
                expires_at: str | None = None) -> str:
        return self.client.handoff(self.workspace_id, self.task_id, delegate_ref,
                                   scope, expires_at)

    def revoke(self, grant_ref: str) -> dict:
        return self.client.revoke_handoff(self.workspace_id, grant_ref)


@dataclass(frozen=True)
class TaskGuide:
    """Read-only discovery first. Supply a stable task_id and a checked preview to start."""

    client: OntoClient
    workspace_id: str

    def _path(self, name: str) -> str:
        return f"/api/workspaces/{self.workspace_id}/task-guide/{name}"

    def catalog(self) -> dict:
        return self.client.request("GET", self._path("catalog"))

    def practice(self) -> dict:
        return self.client.request("GET", self._path("practice"))

    def start_practice(self, previous_attempts: int) -> dict:
        return self.client.request("POST", self._path("practice/start"), {"previous_attempts": previous_attempts})

    def record_practice(self, practice_id: str, practice_version: int, event: str, value: str | None = None) -> dict:
        return self.client.request("POST", self._path("practice/record"), {
            "practice_id": practice_id, "practice_version": practice_version, "event": event, "value": value})

    def recommend(self, intent: str, *, model: bool = False) -> dict:
        return self.client.request("POST", self._path("recommend"), {"intent": intent, "model": model})

    def options(self, resource: str, *, parent: str = "", search: str = "",
                offset: int = 0, limit: int = 25) -> dict:
        return self.client.request("GET", self._path("options"), query={
            "resource": resource, "parent": parent, "search": search, "offset": offset, "limit": limit})

    def validate(self, template_id: str, inputs: dict) -> dict:
        return self.client.request("POST", self._path("validate"), {"template_id": template_id, "inputs": inputs})

    def begin(self, task_id: str, template_id: str, inputs: dict, preview_digest: str) -> dict:
        return self.client.request("POST", self._path("begin"), {"task_id": task_id, "template_id": template_id,
                                                                 "inputs": inputs, "preview_digest": preview_digest})

    def tasks(self, status: str = "", *, offset: int = 0, limit: int = 25) -> dict:
        return self.client.request("GET", self._path("tasks"),
                                   query={"status": status, "offset": offset, "limit": limit})

    def grants(self, task_id: str = "", *, offset: int = 0, limit: int = 25, direction: str = "all") -> dict:
        return self.client.request("GET", self._path("grants"),
                                   query={"task_id": task_id, "offset": offset, "limit": limit,
                                          "direction": direction})

    def reviews(self, *, offset: int = 0, limit: int = 25) -> dict:
        return self.client.request("GET", self._path("reviews"), query={"offset": offset, "limit": limit})

    def review(self, approval_ref: str) -> dict:
        return self.client.request("GET", self._path("reviews/" + urllib.parse.quote(approval_ref, safe="")))

    def decide(self, approval_ref: str, *, approved: bool, comment: str = "") -> dict:
        return self.client.request("POST", f"/api/workspaces/{self.workspace_id}/action/approve",
                                   {"approval_ref": approval_ref, "approved": approved, "comment": comment})

