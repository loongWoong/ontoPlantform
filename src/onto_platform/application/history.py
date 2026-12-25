"""Point-in-time read-back (plan-v2 1.9: console as-of).

The runtime keeps an append-only change log with the previous value of every
property.  Within the retained window we can therefore reconstruct the state
of one object *as of* a change sequence by replaying the log backwards from
the current state:

    current props --(reverse changes with seq > N)--> props at seq N

``create_object``/``delete_object`` reconstruct existence; ``link``/``unlink``
are ignored for property state (relations are navigated live).  Requests older
than ``oldest_change_seq()`` must do a full resync instead: we refuse rather
than silently returning a wrong answer.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from ..errors import AccessDeniedError, ValidationError
from .common import ApplicationContext


def _parse_time(value: str) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ValidationError(
            f"invalid RFC3339 timestamp {value!r}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


class StateHistory:
    def __init__(self, ctx: ApplicationContext) -> None:
        self._ctx = ctx

    def changes_for(self, workspace_id: str, actor: str, ref: str,
                    limit: int = 50) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        gateway = self._ctx.gateway_for(workspace_id)
        # Filter the large workspace stream down to entries that touch this
        # object before applying row-scope/field-mask redaction.  Redaction
        # calls the policy engine for every property change, so doing it for
        # the whole retained stream made opening one object's drawer slow
        # (a few thousand unrelated changes caused the request to time out).
        matching = []
        for entry in gateway.observe_changes(0):
            touches = [
                change for change in entry.get("changes") or []
                if isinstance(change, dict)
                and ref in (change.get("object"), change.get("source"),
                            change.get("target"))
            ]
            if touches:
                matching.append({**entry, "changes": touches})
        entries = self.redact_changes(workspace_id, actor, matching)
        head = entries[-1]["seq"] if entries else 0
        return {"ref": ref, "changes": entries[-limit:] if limit else entries,
                "head_seq": head, "oldest_seq": gateway.oldest_change_seq()}

    def visible_changes(self, workspace_id: str, actor: str,
                        after: int = 0, limit: int = 0) -> list[dict]:
        """Workspace change stream after the same read policy as object reads.

        Property values in changes are history too: a reader who cannot see
        an object (row scope) or a masked field must not read them through the
        change log.  Unknown change kinds fail closed.
        """
        self._ctx.require(actor, workspace_id, "viewer")
        gateway = self._ctx.gateway_for(workspace_id)
        return self.redact_changes(
            workspace_id, actor, gateway.observe_changes(after, limit))

    def visible_properties(self, workspace_id: str, actor: str, ref: str,
                            properties: dict) -> dict | None:
        security = self._ctx.security
        if security is None:
            return dict(properties)
        object_type, _, object_id = str(ref).partition("/")
        obj = {"type": object_type, "id": object_id,
               "properties": dict(properties or {})}
        try:
            kept = security.filter_objects(
                workspace_id, actor, [obj], resource_type=object_type)
        except AccessDeniedError:
            return None
        if not kept:
            return None
        return dict(kept[0].get("properties") or {})

    def redact_changes(self, workspace_id: str, actor: str,
                        entries: list[dict]) -> list[dict]:
        security = self._ctx.security
        if security is None:
            return entries
        gateway = self._ctx.gateway_for(workspace_id)
        result: list[dict] = []
        visible_cache: dict[tuple[str, str], dict | None] = {}
        current_cache: dict[str, dict | None] = {}

        def visible(ref: str, props: dict) -> dict | None:
            # The same object appears in many initial create/link changes.
            # Reuse one policy decision per (ref, property snapshot) for this
            # redaction pass instead of re-running the PDP for every mention.
            key = (str(ref), json.dumps(
                props or {}, ensure_ascii=False, sort_keys=True, default=str))
            if key not in visible_cache:
                visible_cache[key] = self.visible_properties(
                    workspace_id, actor, str(ref), props or {})
            return visible_cache[key]

        def current(ref: str) -> dict | None:
            if ref not in current_cache:
                current_cache[ref] = gateway.get_object(ref)
            return current_cache[ref]

        def redact(change: dict) -> dict | None:
            kind = change.get("kind")
            if kind == "create_object":
                props = visible(
                    str(change.get("object", "")), change.get("properties") or {})
                if props is None:
                    return None
                return {**change, "properties": props}
            if kind == "set_property":
                ref = str(change.get("object") or "")
                prop = str(change.get("property") or "")
                current_obj = current(ref) or {}
                base = dict(current_obj.get("properties") or {})
                old_props = dict(base)
                new_props = dict(base)
                old_props[prop] = change.get("old")
                new_props[prop] = change.get("new")
                visible_old = visible(ref, old_props)
                visible_new = visible(ref, new_props)
                if visible_old is None or visible_new is None:
                    return None
                out = {**change}
                has_old = "old" in change
                has_new = "new" in change
                if ((has_old and prop not in visible_old)
                        or (has_new and prop not in visible_new)):
                    out.pop("old", None)
                    out.pop("new", None)
                    out["masked"] = True
                else:
                    if has_old:
                        out["old"] = visible_old.get(prop)
                    if has_new:
                        out["new"] = visible_new.get(prop)
                return out
            if kind in {"link", "unlink"}:
                for endpoint in ("source", "target"):
                    ref = str(change.get(endpoint) or "")
                    current_obj = current(ref)
                    if current_obj is None:
                        return None
                    if visible(ref, current_obj.get("properties") or {}) is None:
                        return None
                return dict(change)
            if kind == "delete_object":
                if "properties" in change:
                    props = visible(
                        str(change.get("object", "")),
                        change.get("properties") or {})
                    if props is None:
                        return None
                    return {**change, "properties": props}
                return dict(change)
            return None

        for entry in entries:
            changes = []
            for change in entry.get("changes") or []:
                if isinstance(change, dict):
                    kept = redact(change)
                    if kept is not None:
                        changes.append(kept)
            if changes:
                result.append({**entry, "changes": changes})
        return result

    def redact_audit_entries(self, workspace_id: str, actor: str,
                             entries: list[dict]) -> list[dict]:
        """Apply object-read row scope/field masks to audit detail values.

        Audit remains the immutable forensic record; this is only a read
        projection for a particular caller.  State-update property values and
        capability action diffs are the two detail shapes that embed runtime
        values.  Other audit details are counts/ids/decisions and stay intact.
        """
        self._ctx.require(actor, workspace_id, "viewer")
        gateway = self._ctx.gateway_for(workspace_id)
        result: list[dict] = []
        for entry in entries:
            detail = dict(entry.get("detail") or {})
            action = entry.get("action")
            if action == "state.object.update":
                ref = str(entry.get("target") or "")
                props = detail.get("properties")
                if isinstance(props, dict):
                    current = gateway.get_object(ref) or {}
                    base = {**(current.get("properties") or {}), **props}
                    visible = self.visible_properties(
                        workspace_id, actor, ref, base)
                    if visible is None:
                        detail.pop("properties", None)
                        detail["masked"] = True
                    else:
                        shown = {key: visible.get(key) for key in props
                                 if key in visible}
                        if shown != props:
                            detail["masked"] = True
                        detail["properties"] = shown
            elif action == "capability.invoke" and isinstance(
                    detail.get("changes"), list):
                redacted = self.redact_changes(
                    workspace_id, actor,
                    [{"changes": detail.get("changes") or []}])
                detail["changes"] = (
                    redacted[0]["changes"] if redacted else [])
            result.append({**entry, "detail": detail})
        return result

    def object_as_of(self, workspace_id: str, actor: str, ref: str,
                     seq: int) -> dict:
        """Reconstruct ``ref`` at ``seq`` (state after applying change seq)."""
        self._ctx.require(actor, workspace_id, "viewer")
        gateway = self._ctx.gateway_for(workspace_id)
        oldest = gateway.oldest_change_seq()
        if seq > 0 and oldest and seq < oldest:
            raise ValidationError(
                f"history window starts at seq {oldest}; re-request with "
                f"seq >= {oldest} or rebuild from a snapshot")
        result = self._replay(gateway, ref,
                              lambda entry: int(entry["seq"]) > seq)
        head = gateway.observe_changes(0)
        head_seq = int(head[-1]["seq"]) if head else 0
        if result["exists"]:
            visible = self.visible_properties(
                workspace_id, actor, ref, result["properties"])
            if visible is None:
                return None
            result["properties"] = visible
        return {
            "ref": ref,
            "as_of_seq": seq,
            "head_seq": head_seq,
            "oldest_seq": oldest,
            "exists": result["exists"],
            "properties": result["properties"],
            "changes_replayed": result["replayed"],
        }

    def object_at_time(self, workspace_id: str, actor: str, ref: str,
                       at: str) -> dict:
        """Point-in-time (valid time) read-back: state as of a wall-clock
        timestamp (plan-v2 1.11 temporal effectivity query).

        The change log's transaction timestamps are the effectivity boundary:
        a value written at ``t0`` is the state for every request ``t >= t0``
        until the next write.  Requests older than the retained window are
        refused instead of silently returning today's state.
        """
        self._ctx.require(actor, workspace_id, "viewer")
        cutoff = _parse_time(at)
        gateway = self._ctx.gateway_for(workspace_id)
        entries = gateway.observe_changes(0)
        if entries:
            oldest_ts = _parse_time(entries[0]["ts"])
            if cutoff < oldest_ts:
                raise ValidationError(
                    f"history window starts at {entries[0]['ts']}; re-request "
                    "with a later timestamp or rebuild from a snapshot")
        result = self._replay(
            gateway, ref, lambda entry: _parse_time(entry["ts"]) > cutoff)
        head = entries[-1]["seq"] if entries else 0
        if result["exists"]:
            visible = self.visible_properties(
                workspace_id, actor, ref, result["properties"])
            if visible is None:
                return None
            result["properties"] = visible
        return {
            "ref": ref,
            "as_of": at,
            "as_of_seq": result["seq"],
            "head_seq": head,
            "oldest_seq": gateway.oldest_change_seq(),
            "exists": result["exists"],
            "properties": result["properties"],
            "changes_replayed": result["replayed"],
        }

    def _replay(self, gateway, ref: str, after) -> dict:
        """Reverse-replay changes while ``after(entry)`` is true."""
        current = gateway.get_object(ref)
        props = dict((current or {}).get("properties") or {})
        exists = current is not None
        replayed = 0
        boundary_seq = 0
        entries = gateway.observe_changes(0)
        head_seq = int(entries[-1]["seq"]) if entries else 0
        for entry in reversed(entries):
            if not after(entry):
                boundary_seq = max(boundary_seq, int(entry["seq"]))
                break
            for change in reversed(entry.get("changes") or []):
                if change.get("object") != ref:
                    continue
                kind = change.get("kind")
                if kind == "set_property":
                    replayed += 1
                    prop = change["property"]
                    if change.get("old") is None:
                        props.pop(prop, None)
                    else:
                        props[prop] = change["old"]
                elif kind == "create_object":
                    exists = False
                    props = {}
                    replayed += 1
                elif kind == "delete_object":
                    exists = True
                    props = dict(change.get("properties") or {})
                    replayed += 1
        return {"exists": exists, "properties": props if exists else {},
                "replayed": replayed, "seq": boundary_seq or head_seq}
