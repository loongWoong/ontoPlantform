"""Point-in-time digital-twin replay with isolated simulations (M06.2)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
import hashlib
import json

from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext, published_ontology_row

TWIN_REPLAY_SCHEMA = "onto.twin-replay/1"
EVENT_KIND = "twin_event"
SIMULATION_KIND = "twin_simulation"


def twin_replay_contract() -> dict:
    return {
        "schema": TWIN_REPLAY_SCHEMA,
        "replay": "twin.replay(object_ref, as_of, scenario?) -> state, event_refs[], simulation_ref?",
        "event_fields": "object_ref, effective_at, captured_at, source, sequence, properties",
        "ordering": "effective_at ascending, then event sequence; unresolved same-time/sequence conflicts mark uncertain",
        "history": "runtime change log plus twin observation events; source and both timestamps are visible",
        "simulation": "counterfactual simulation is persisted in its own twin_simulation record; live state and action ledger are untouched",
        "permission": "viewer replay/read; editor record_event",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _parse_time(value, field: str = "time") -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"invalid RFC3339 {field} {value!r}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat(timespec="seconds")


def _digest(value) -> str:
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str,
                     separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _split_ref(ref: str) -> tuple[str, str]:
    if not isinstance(ref, str) or "/" not in ref:
        raise ValidationError("object_ref must be 'Type/Id'")
    object_type, _, object_id = ref.partition("/")
    if not object_type or not object_id:
        raise ValidationError("object_ref must be 'Type/Id'")
    return object_type, object_id


class TwinReplayService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return twin_replay_contract()

    def _gateway(self, workspace_id: str):
        return self._ctx.gateway_for(workspace_id)

    def _published_spec(self, workspace_id: str, object_type: str) -> dict:
        ontology = published_ontology_row(self._ctx, workspace_id)
        if ontology is None:
            raise ValidationError("workspace has no published ontology")
        spec = (ontology.get("objects") or {}).get(object_type)
        if not isinstance(spec, dict):
            raise ValidationError(f"object type {object_type!r} is not defined")
        return spec

    def record_event(self, workspace_id: str, actor: str, object_ref: str,
                     effective_at: str, properties: dict, *,
                     source: str = "observation", captured_at: str | None = None,
                     event_seq: int | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        object_type, object_id = _split_ref(object_ref)
        spec = self._published_spec(workspace_id, object_type)
        gateway = self._gateway(workspace_id)
        if gateway.get_object(object_ref) is None:
            raise NotFoundError(f"object not found: {object_ref!r}")
        if not isinstance(properties, dict) or not properties:
            raise ValidationError("properties must be a non-empty object")
        unknown = sorted(set(properties) - set((spec.get("properties") or {}).keys()))
        if unknown:
            raise ValidationError(f"unknown object properties: {', '.join(unknown)}")
        effective = _parse_time(effective_at, "effective_at")
        captured = _parse_time(captured_at or self._ctx.clock(), "captured_at")
        if event_seq is not None and (type(event_seq) is not int or event_seq < 0):
            raise ValidationError("event_seq must be a non-negative integer")
        existing = [row for row in self._ctx.repo.list(EVENT_KIND, workspace_id)
                    if row.get("object_ref") == object_ref]
        seq = event_seq if event_seq is not None else (len(existing) + 1)
        event_ref = "twin_event_" + self._ctx.id_factory()
        event = {"id": event_ref, "event_ref": event_ref,
                 "kind": "twin_event",
                 "workspace_id": workspace_id, "object_ref": object_ref,
                 "type": object_type, "object_id": object_id,
                 "effective_at": _iso(effective), "captured_at": _iso(captured),
                 "source": str(source or "observation"), "event_seq": seq,
                 "properties": deepcopy(properties), "recorded_at": self._ctx.clock(),
                 "recorded_by": actor}
        self._ctx.repo.put(EVENT_KIND, workspace_id, event_ref, event)
        self._ctx.audit_event(actor, workspace_id, "twin.event_recorded", event_ref,
                              {"object_ref": object_ref, "effective_at": event["effective_at"],
                               "source": event["source"]})
        return event

    def _runtime_entries(self, workspace_id: str, actor: str,
                         object_ref: str) -> list[dict]:
        visible = self._platform.history.visible_changes(workspace_id, actor, 0)
        result = []
        for entry in visible:
            changes = [change for change in entry.get("changes") or []
                       if object_ref in (change.get("object"), change.get("source"),
                                         change.get("target"))]
            if not changes:
                continue
            ts = entry.get("ts") or ""
            result.append({"event_ref": f"history:{entry.get('seq')}",
                           "kind": "runtime_change",
                           "object_ref": object_ref,
                           "effective_at": ts, "captured_at": ts,
                           "source": entry.get("source") or "runtime",
                           "event_seq": int(entry.get("seq") or 0),
                           "changes": changes,
                           "history_seq": int(entry.get("seq") or 0)})
        return result

    def _twin_events(self, workspace_id: str, object_ref: str) -> list[dict]:
        return [row for row in self._ctx.repo.list(EVENT_KIND, workspace_id)
                if row.get("object_ref") == object_ref]

    @staticmethod
    def _sort_key(event: dict) -> tuple:
        return (_parse_time(event["effective_at"]), int(event.get("event_seq") or 0),
                _parse_time(event.get("captured_at") or event["effective_at"]),
                str(event.get("event_ref") or event.get("id") or ""))

    def _current_state(self, workspace_id: str, actor: str, object_ref: str) -> dict:
        obj = self._gateway(workspace_id).get_object(object_ref)
        if obj is None:
            return {"ref": object_ref, "exists": False, "properties": {},
                    "version": None, "updated_at": None}
        properties = self._platform.history.visible_properties(
            workspace_id, actor, object_ref, obj.get("properties") or {})
        if properties is None:
            raise NotFoundError(f"object not visible: {object_ref!r}")
        return {"ref": object_ref, "exists": True, "properties": properties,
                "version": obj.get("version", 1), "updated_at": obj.get("updated_at")}

    def _state_at(self, workspace_id: str, actor: str, object_ref: str,
                  as_of: datetime) -> dict:
        result = self._platform.history.object_at_time(
            workspace_id, actor, object_ref, _iso(as_of))
        return {"ref": object_ref, "exists": bool(result.get("exists")),
                "properties": deepcopy(result.get("properties") or {}),
                "version": None, "updated_at": result.get("as_of")}

    def replay(self, workspace_id: str, actor: str, object_ref: str,
               as_of: str | None = None, scenario: dict | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        object_type, object_id = _split_ref(object_ref)
        self._published_spec(workspace_id, object_type)
        cutoff = _parse_time(as_of, "as_of") if as_of else _parse_time(self._ctx.clock())
        current = self._current_state(workspace_id, actor, object_ref)
        if not current["exists"]:
            raise NotFoundError(f"object not found: {object_ref!r}")
        runtime_events = self._runtime_entries(workspace_id, actor, object_ref)
        twin_events = self._twin_events(workspace_id, object_ref)
        all_events = sorted(runtime_events + twin_events, key=self._sort_key)
        if as_of:
            base = self._state_at(workspace_id, actor, object_ref, cutoff)
            visible_events = [event for event in all_events
                              if _parse_time(event["effective_at"]) <= cutoff]
        else:
            base = current
            visible_events = [event for event in all_events
                              if _parse_time(event["effective_at"]) <= cutoff]
        state_props = deepcopy(base.get("properties") or {})
        exists = bool(base.get("exists"))
        # Detect unresolved conflicts where effective time AND event sequence
        # are both identical but property values disagree.
        grouped: dict[tuple, list[dict]] = {}
        for event in visible_events:
            if event.get("kind") != "twin_event" and "properties" not in event:
                continue
            key = (_parse_time(event["effective_at"]), int(event.get("event_seq") or 0))
            grouped.setdefault(key, []).append(event)
        conflicts, uncertainty = [], []
        for key, events in grouped.items():
            fields = sorted({field for event in events for field in
                             (event.get("properties") or {})})
            for field in fields:
                values = [((event.get("properties") or {}).get(field), event.get("event_ref"))
                          for event in events if field in (event.get("properties") or {})]
                distinct = {json.dumps(value, sort_keys=True, default=str, ensure_ascii=False)
                            for value, _ in values}
                if len(distinct) > 1:
                    conflict = {"effective_at": _iso(key[0]), "event_seq": key[1],
                                "field": field, "values": [value for value, _ in values],
                                "event_refs": [ref for _, ref in values]}
                    conflicts.append(conflict)
                    uncertainty.append(f"same effective_at/event_seq conflict on {field}")
        # Apply twin observation events in effective-time + event-sequence order.
        for event in visible_events:
            if event.get("kind") != "twin_event":
                continue
            state_props.update(deepcopy(event.get("properties") or {}))
        # Re-apply field visibility to the resulting materialized state.
        visible_props = self._platform.history.visible_properties(
            workspace_id, actor, object_ref, state_props)
        if visible_props is None:
            raise NotFoundError(f"object not visible: {object_ref!r}")
        state_props = visible_props
        state = {"ref": object_ref, "type": object_type, "id": object_id,
                 "exists": exists, "properties": state_props,
                 "state_hash": _digest({"exists": exists, "properties": state_props}),
                 "version": base.get("version"),
                 "updated_at": base.get("updated_at")}
        changed_fields = []
        if current["exists"]:
            keys = set(current.get("properties") or {}) | set(state_props)
            for key in sorted(keys):
                before, after = (current.get("properties") or {}).get(key), state_props.get(key)
                if before != after:
                    changed_fields.append({"field": key, "before": before, "after": after})
        state_diff = {"comparable": True, "fields": changed_fields,
                      "changed_count": len(changed_fields),
                      "from": "replay", "to": "current",
                      "same_state": not changed_fields}
        # Persist an isolated counterfactual simulation when asked.  It copies
        # replay state, calls the existing copy-only twin engine, and never
        # writes the live object or executes an action.
        simulation_ref = None
        simulated_state = None
        simulation = None
        if scenario is not None:
            if not isinstance(scenario, dict):
                raise ValidationError("scenario must be an object")
            changes = scenario.get("changes") if "changes" in scenario else scenario
            if not isinstance(changes, dict) or not changes:
                raise ValidationError("scenario changes must be a non-empty object")
            changes = deepcopy(changes)
            simulation = self._platform.digital_twin.simulate(
                workspace_id, actor, object_ref, changes)
            simulated_props = deepcopy(state_props)
            simulated_props.update(changes)
            simulated_state = {"ref": object_ref, "type": object_type, "id": object_id,
                               "properties": simulated_props,
                               "state_hash": _digest({"properties": simulated_props}),
                               "inherited_from_replay": state["state_hash"]}
            simulation_ref = "twin_simulation_" + self._ctx.id_factory()
            record = {"id": simulation_ref, "simulation_ref": simulation_ref,
                      "schema": TWIN_REPLAY_SCHEMA, "workspace_id": workspace_id,
                      "object_ref": object_ref, "as_of": as_of,
                      "scenario": {"name": scenario.get("name") if isinstance(scenario, dict) else None,
                                   "changes": changes},
                      "state": simulated_state, "simulate": simulation,
                      "no_side_effects": True, "isolated": True,
                      "created_at": self._ctx.clock(), "actor": actor}
            self._ctx.repo.put(SIMULATION_KIND, workspace_id, simulation_ref, record)
            self._ctx.audit_event(actor, workspace_id, "twin.replay_simulation",
                                  simulation_ref, {"object_ref": object_ref,
                                                   "no_side_effects": True})
        event_view = []
        for event in visible_events:
            event_view.append({"event_ref": event.get("event_ref") or event.get("id"),
                               "kind": event.get("kind") or "twin_event",
                               "effective_at": event.get("effective_at"),
                               "captured_at": event.get("captured_at"),
                               "source": event.get("source"),
                               "event_seq": event.get("event_seq"),
                               "properties": deepcopy(event.get("properties") or {}),
                               "changes": deepcopy(event.get("changes") or [])})
        return {"schema": TWIN_REPLAY_SCHEMA, "object_ref": object_ref,
                "as_of": _iso(cutoff) if as_of else None,
                "state": state, "current_state": current,
                "state_diff": state_diff, "event_refs": [e["event_ref"] for e in event_view],
                "events": event_view, "simulation_ref": simulation_ref,
                "simulated_state": simulated_state, "simulation": simulation,
                "uncertain": bool(uncertainty), "uncertainty": uncertainty,
                "conflicts": conflicts,
                "evidence": {"state_hash": state["state_hash"],
                             "event_count": len(event_view),
                             "effective_at_ordering": "effective_at,event_seq",
                             "simulation_isolated": simulation_ref is not None}}

    def diff(self, workspace_id: str, actor: str, object_ref: str,
             from_time: str, to_time: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        before = self.replay(workspace_id, actor, object_ref, from_time)
        after = self.replay(workspace_id, actor, object_ref, to_time)
        fields = []
        all_keys = set((before["state"].get("properties") or {})) | set(
            after["state"].get("properties") or {})
        for key in sorted(all_keys):
            old = (before["state"].get("properties") or {}).get(key)
            new = (after["state"].get("properties") or {}).get(key)
            if old != new:
                fields.append({"field": key, "before": old, "after": new})
        return {"schema": TWIN_REPLAY_SCHEMA, "object_ref": object_ref,
                "from_time": from_time, "to_time": to_time,
                "before": before["state"], "after": after["state"],
                "fields": fields, "changed_count": len(fields),
                "uncertain": before["uncertain"] or after["uncertain"]}

    def events(self, workspace_id: str, actor: str, object_ref: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        _split_ref(object_ref)
        runtime_events = self._runtime_entries(workspace_id, actor, object_ref)
        twin_events = self._twin_events(workspace_id, object_ref)
        return sorted(runtime_events + twin_events, key=self._sort_key)

    def get_simulation(self, workspace_id: str, actor: str, simulation_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(SIMULATION_KIND, workspace_id, simulation_ref)
        if row is None:
            raise NotFoundError(f"simulation not found: {simulation_ref!r}")
        return row


__all__ = ["TwinReplayService", "twin_replay_contract", "TWIN_REPLAY_SCHEMA",
           "EVENT_KIND", "SIMULATION_KIND"]
