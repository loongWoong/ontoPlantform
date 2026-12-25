"""Inbound event acceptance, dedupe, subscription delivery and replay (M07.2)."""

from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timedelta, timezone
import hashlib
import json

from ..domain.event.model import EventContract
from ..errors import NotFoundError, ValidationError
from .common import ApplicationContext
from .security.distribution import _validate_url

EVENT_TRANSPORT_SCHEMA = "onto.event-transport/1"
SOURCE_KIND = "event_source"
RECEIPT_KIND = "event_receipt"
INBOUND_KIND = "inbound_event"
QUARANTINE_KIND = "event_quarantine"
SUBSCRIPTION_KIND = "event_transport_subscription"
DELIVERY_KIND = "event_transport_delivery"


def event_transport_contract() -> dict:
    return {
        "schema": EVENT_TRANSPORT_SCHEMA,
        "accept": "event.accept(source_ref, event_id, schema_version, body) -> receipt_ref, delivery_status",
        "dedupe": "workspace + source_ref + event_id; same digest idempotent, different digest quarantined as conflict",
        "schema_check": "event_type + schema_version resolved against event_schema registry; body validated by EventContract payload schema; unknown version -> quarantine",
        "metadata": "event_type, object_key/object_ref, occurred_at, dedupe_key, source_ref",
        "delivery": "matching active subscriptions only; per subscription delivery record; retry bounded then dead-letter; revoked subscriptions never send",
        "replay": "manual replay creates pending delivery again while preserving original event_id",
        "permission": "viewer read; editor accept/replay/dispatch; security.manage subscribe/revoke",
        "errors": ["validation", "not_found", "access_denied"],
    }


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_time(value: str | None) -> str | None:
    if value in (None, ""):
        return None
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        raise ValidationError(f"invalid RFC3339 timestamp {value!r}") from None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc).isoformat(timespec="seconds")


class EventTransportService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return event_transport_contract()

    # ---- source registry -------------------------------------------------
    def register_source(self, workspace_id: str, actor: str, name: str,
                        event_type: str, *, schema_version: int = 1,
                        source_ref: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(name, str) or not name.strip():
            raise ValidationError("source name is required")
        if not isinstance(event_type, str) or not event_type.strip():
            raise ValidationError("event_type is required")
        if type(schema_version) is not int or schema_version < 1:
            raise ValidationError("schema_version must be a positive integer")
        ref = str(source_ref or ("event_source_" + self._ctx.id_factory()))
        row = {"id": ref, "source_ref": ref, "workspace_id": workspace_id,
               "name": name.strip(), "event_type": event_type.strip(),
               "schema_version": schema_version, "created_at": self._ctx.clock(),
               "created_by": actor, "active": True}
        self._ctx.repo.put(SOURCE_KIND, workspace_id, ref, row)
        return row

    def _source(self, workspace_id: str, source_ref: str) -> dict | None:
        return self._ctx.repo.get(SOURCE_KIND, workspace_id, source_ref)

    # ---- subscriptions ---------------------------------------------------
    def subscribe(self, workspace_id: str, actor: str, name: str,
                  event_types: list[str], url: str, secret: str = "", *,
                  kind: str = "webhook", field_map: dict | None = None,
                  include_envelope: bool = True, max_attempts: int = 3,
                  backoff_seconds: int = 0, active: bool = True) -> dict:
        self._ctx.require_action(actor, workspace_id, "security.manage")
        if kind not in ("webhook", "bridge"):
            raise ValidationError("subscription kind must be webhook or bridge")
        if not isinstance(event_types, list) or not event_types or any(
                not isinstance(item, str) or not item.strip() for item in event_types):
            raise ValidationError("event_types must be a non-empty list of names")
        if type(max_attempts) is not int or max_attempts < 1:
            raise ValidationError("max_attempts must be a positive integer")
        if type(backoff_seconds) is not int or backoff_seconds < 0:
            raise ValidationError("backoff_seconds must be a non-negative integer")
        if not isinstance(include_envelope, bool):
            raise ValidationError("include_envelope must be a boolean")
        safe_url = _validate_url(str(url))
        field_map = dict(field_map or {})
        sub_ref = "event_sub_" + self._ctx.id_factory()
        row = {"id": sub_ref, "subscription_ref": sub_ref, "workspace_id": workspace_id,
               "name": str(name or "").strip(), "kind": kind,
               "event_types": list(dict.fromkeys(item.strip() for item in event_types)),
               "url": safe_url, "secret": str(secret or ""),
               "field_map": field_map, "include_envelope": include_envelope,
               "max_attempts": max_attempts, "backoff_seconds": backoff_seconds,
               "active": bool(active), "created_at": self._ctx.clock(),
               "created_by": actor}
        self._ctx.repo.put(SUBSCRIPTION_KIND, workspace_id, sub_ref, row)
        self._ctx.audit_event(actor, workspace_id, "event.subscription_created",
                              sub_ref, {"event_types": row["event_types"],
                                        "kind": kind, "active": row["active"]})
        return deepcopy(row)

    def revoke_subscription(self, workspace_id: str, actor: str,
                            subscription_ref: str) -> dict:
        self._ctx.require_action(actor, workspace_id, "security.manage")
        row = self._ctx.repo.get(SUBSCRIPTION_KIND, workspace_id, subscription_ref)
        if row is None:
            raise NotFoundError(f"event subscription not found: {subscription_ref!r}")
        row = deepcopy(row)
        row["active"] = False
        row["revoked_at"] = self._ctx.clock()
        row["revoked_by"] = actor
        self._ctx.repo.put(SUBSCRIPTION_KIND, workspace_id, subscription_ref, row)
        self._ctx.audit_event(actor, workspace_id, "event.subscription_revoked",
                              subscription_ref, {})
        return row

    def list_subscriptions(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require_action(actor, workspace_id, "security.manage")
        result = []
        for row in self._ctx.repo.list(SUBSCRIPTION_KIND, workspace_id):
            item = deepcopy(row)
            item["secret"] = "***" if item.get("secret") else ""
            result.append(item)
        return result

    # ---- accept ----------------------------------------------------------
    def _event_identity(self, body: dict, schema_version, source: dict | None):
        event_type = body.get("event_type") or body.get("type")
        version = schema_version
        if isinstance(version, dict):
            event_type = event_type or version.get("event_type") or version.get("type")
            version = version.get("version")
        elif isinstance(version, str) and ("@v" in version or ":" in version):
            for marker in ("@v", ":"):
                if marker in version:
                    left, right = version.rsplit(marker, 1)
                    if right.isdigit():
                        event_type = event_type or left
                        version = int(right)
                        break
        if isinstance(version, str) and version.isdigit():
            version = int(version)
        if event_type is None and source:
            event_type = source.get("event_type")
        if version is None and source:
            version = source.get("schema_version")
        if not event_type or type(version) is not int or version < 1:
            raise ValidationError("event_type and positive schema_version are required")
        return str(event_type), int(version)

    def accept(self, workspace_id: str, actor: str, source_ref: str,
               event_id: str, schema_version, body: dict, *,
               auto_dispatch: bool = True) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(source_ref, str) or not source_ref.strip():
            raise ValidationError("source_ref is required")
        if not isinstance(event_id, str) or not event_id.strip():
            raise ValidationError("event_id is required")
        if not isinstance(body, dict):
            raise ValidationError("body must be an object")
        source_ref = source_ref.strip(); event_id = event_id.strip()
        source = self._source(workspace_id, source_ref)
        event_type, version = self._event_identity(body, schema_version, source)
        reserved = {"event_type", "type", "object_key", "object_ref", "occurred_at",
                    "occurredAt", "dedupe_key", "dedupeKey", "payload"}
        # Try schema registry first.  Unknown schema/version goes to quarantine,
        # never silently accepted as a current schema.
        schema_row = None
        try:
            schema_row = self._platform.event_schemas.get(
                workspace_id, actor, event_type, version)
        except NotFoundError:
            schema_row = None
        try:
            payload_schema = (schema_row or {}).get("payload_schema") or {}
            payload = body.get("payload") if isinstance(body.get("payload"), dict) else None
            if payload is None:
                payload = {key: value for key, value in body.items()
                           if key not in reserved or key in payload_schema}
            occurred_at = (body.get("occurred_at") or body.get("occurredAt")
                           or body.get("ts") or self._ctx.clock())
            occurred_at = _parse_time(occurred_at)
        except ValidationError:
            raise
        dedupe_key = (body.get("dedupe_key") or body.get("dedupeKey")
                      or f"{workspace_id}:{source_ref}:{event_id}")
        object_key = (body.get("object_key") or body.get("object_ref")
                      or body.get("entity_ref") or body.get("aggregate_id"))
        event_digest = _digest({"event_type": event_type, "schema_version": version,
                                "payload": payload, "object_key": object_key,
                                "occurred_at": occurred_at})
        receipt_ref = "event_receipt_" + _digest(
            {"workspace_id": workspace_id, "source_ref": source_ref,
             "event_id": event_id})[:24]
        existing = self._ctx.repo.get(RECEIPT_KIND, workspace_id, receipt_ref)
        if existing is not None:
            if existing.get("event_digest") == event_digest:
                row = deepcopy(existing)
                row["duplicate_count"] = int(row.get("duplicate_count") or 0) + 1
                self._ctx.repo.put(RECEIPT_KIND, workspace_id, receipt_ref, row)
                return {"receipt_ref": receipt_ref,
                        "delivery_status": row.get("delivery_status") or "duplicate",
                        "duplicate": True, "quarantined": bool(row.get("quarantined")),
                        "event_ref": row.get("event_ref")}
            quarantine_ref = "event_quarantine_" + self._ctx.id_factory()
            quarantine = {"id": quarantine_ref, "quarantine_ref": quarantine_ref,
                          "workspace_id": workspace_id, "reason": "dedupe_conflict",
                          "source_ref": source_ref, "event_id": event_id,
                          "event_type": event_type, "schema_version": version,
                          "existing_receipt_ref": receipt_ref,
                          "existing_digest": existing.get("event_digest"),
                          "incoming_digest": event_digest,
                          "status": "open", "created_at": self._ctx.clock()}
            self._ctx.repo.put(QUARANTINE_KIND, workspace_id, quarantine_ref, quarantine)
            return {"receipt_ref": receipt_ref, "delivery_status": "quarantined",
                    "duplicate": False, "quarantined": True,
                    "quarantine_ref": quarantine_ref, "reason": "dedupe_conflict"}
        if schema_row is None:
            receipt = {"id": receipt_ref, "receipt_ref": receipt_ref,
                       "workspace_id": workspace_id, "source_ref": source_ref,
                       "event_id": event_id, "event_type": event_type,
                       "schema_version": version, "event_digest": event_digest,
                       "object_key": object_key, "occurred_at": occurred_at,
                       "dedupe_key": dedupe_key, "received_at": self._ctx.clock(),
                       "delivery_status": "quarantined", "quarantined": True,
                       "event_ref": None, "delivery_refs": []}
            self._ctx.repo.put(RECEIPT_KIND, workspace_id, receipt_ref, receipt)
            quarantine_ref = "event_quarantine_" + self._ctx.id_factory()
            quarantine = {"id": quarantine_ref, "quarantine_ref": quarantine_ref,
                          "workspace_id": workspace_id, "reason": "unknown_schema_version",
                          "source_ref": source_ref, "event_id": event_id,
                          "event_type": event_type, "schema_version": version,
                          "receipt_ref": receipt_ref, "body": deepcopy(body),
                          "status": "open", "created_at": self._ctx.clock()}
            self._ctx.repo.put(QUARANTINE_KIND, workspace_id, quarantine_ref, quarantine)
            receipt["quarantine_ref"] = quarantine_ref
            self._ctx.repo.put(RECEIPT_KIND, workspace_id, receipt_ref, receipt)
            return {"receipt_ref": receipt_ref, "delivery_status": "quarantined",
                    "duplicate": False, "quarantined": True,
                    "quarantine_ref": quarantine_ref,
                    "reason": "unknown_schema_version"}
        contract = EventContract(name=event_type, version=version,
                                 aggregate_kind="event",
                                 payload_schema=payload_schema or {})
        problems = contract.validate_payload(payload)
        if problems:
            raise ValidationError("event payload invalid: " + "; ".join(problems))
        event_ref = "inbound_event_" + self._ctx.id_factory()
        event = {"id": event_ref, "event_ref": event_ref, "workspace_id": workspace_id,
                 "source_ref": source_ref, "event_id": event_id,
                 "type": event_type, "event_type": event_type,
                 "event_version": version, "schema_version": version,
                 "aggregate_kind": "event", "aggregate_id": object_key,
                 "object_key": object_key, "occurred_at": occurred_at,
                 "ts": occurred_at, "payload": deepcopy(payload),
                 "dedupe_key": dedupe_key, "event_digest": event_digest,
                 "received_at": self._ctx.clock(), "actor": actor,
                 "event_ref": event_ref, "receipt_ref": receipt_ref,
                 "dispatched_at": self._ctx.clock()}
        self._ctx.repo.put(INBOUND_KIND, workspace_id, event_ref, event)
        matching = []
        for sub in self._ctx.repo.list(SUBSCRIPTION_KIND, workspace_id):
            if sub.get("active") and not sub.get("revoked_at") \
                    and event_type in (sub.get("event_types") or []):
                matching.append(sub)
        delivery_refs = []
        for sub in matching:
            delivery_ref = "event_delivery_" + _digest(
                {"event_ref": event_ref, "subscription_ref": sub.get("id")})[:24]
            delivery = {"id": delivery_ref, "delivery_ref": delivery_ref,
                        "workspace_id": workspace_id, "receipt_ref": receipt_ref,
                        "event_ref": event_ref, "event_id": event_id,
                        "event_type": event_type, "subscription_ref": sub.get("id"),
                        "status": "pending", "attempts": 0,
                        "max_attempts": int(sub.get("max_attempts") or 3),
                        "created_at": self._ctx.clock(), "updated_at": self._ctx.clock()}
            self._ctx.repo.put(DELIVERY_KIND, workspace_id, delivery_ref, delivery)
            delivery_refs.append(delivery_ref)
        delivery_status = "queued" if delivery_refs else "accepted_no_subscription"
        receipt = {"id": receipt_ref, "receipt_ref": receipt_ref,
                   "workspace_id": workspace_id, "source_ref": source_ref,
                   "event_id": event_id, "event_type": event_type,
                   "schema_version": version, "event_digest": event_digest,
                   "object_key": object_key, "occurred_at": occurred_at,
                   "dedupe_key": dedupe_key, "received_at": self._ctx.clock(),
                   "delivery_status": delivery_status, "quarantined": False,
                   "event_ref": event_ref, "delivery_refs": delivery_refs,
                   "duplicate_count": 0}
        self._ctx.repo.put(RECEIPT_KIND, workspace_id, receipt_ref, receipt)
        if auto_dispatch and delivery_refs:
            result = self._dispatch(workspace_id, actor, receipt_ref=receipt_ref)
            receipt = self._ctx.repo.get(RECEIPT_KIND, workspace_id, receipt_ref)
            delivery_status = receipt.get("delivery_status") or delivery_status
        self._ctx.audit_event(actor, workspace_id, "event.accepted", receipt_ref,
                              {"source_ref": source_ref, "event_id": event_id,
                               "event_type": event_type, "schema_version": version,
                               "deliveries": len(delivery_refs)})
        return {"receipt_ref": receipt_ref, "delivery_status": delivery_status,
                "duplicate": False, "quarantined": False,
                "event_ref": event_ref, "delivery_refs": delivery_refs,
                "delivery_statuses": [d.get("status") for d in
                    self._ctx.repo.list(DELIVERY_KIND, workspace_id)
                    if d.get("receipt_ref") == receipt_ref]}

    # ---- dispatch / delivery --------------------------------------------
    def _subscription_authorized(self, workspace_id: str, sub: dict) -> bool:
        if not sub.get("active") or sub.get("revoked_at"):
            return False
        actor = str(sub.get("created_by") or "")
        if not actor:
            return True
        try:
            self._ctx.require_action(actor, workspace_id, "security.manage")
            return True
        except Exception:
            return False

    def _aggregate_status(self, deliveries: list[dict]) -> str:
        if not deliveries:
            return "accepted_no_subscription"
        statuses = {row.get("status") for row in deliveries}
        if statuses <= {"delivered"}:
            return "delivered"
        if statuses <= {"revoked"}:
            return "revoked"
        if statuses <= {"dead"}:
            return "dead_letter"
        if "failed" in statuses:
            return "failed"
        if "pending" in statuses:
            return "queued"
        if "delivered" in statuses:
            return "partial"
        return "pending"

    def _dispatch(self, workspace_id: str, actor: str | None = None,
                  *, receipt_ref: str | None = None) -> dict:
        deliveries = [deepcopy(row) for row in
                      self._ctx.repo.list(DELIVERY_KIND, workspace_id)]
        if receipt_ref:
            deliveries = [row for row in deliveries if row.get("receipt_ref") == receipt_ref]
        counts = {"processed": 0, "delivered": 0, "failed": 0,
                  "dead": 0, "revoked": 0, "skipped": 0}
        results = []
        for row in deliveries:
            if row.get("status") in ("delivered", "dead", "revoked"):
                continue
            sub = self._ctx.repo.get(SUBSCRIPTION_KIND, workspace_id,
                                     str(row.get("subscription_ref") or ""))
            event = self._ctx.repo.get(INBOUND_KIND, workspace_id,
                                       str(row.get("event_ref") or ""))
            if event is None:
                row["status"] = "failed"; row["last_error"] = "inbound event missing"
                row["updated_at"] = self._ctx.clock()
                self._ctx.repo.put(DELIVERY_KIND, workspace_id, row["id"], row)
                counts["failed"] += 1; results.append(deepcopy(row)); continue
            if sub is None or not self._subscription_authorized(workspace_id, sub):
                row["status"] = "revoked"; row["last_error"] = "subscription revoked or authorization removed"
                row["updated_at"] = self._ctx.clock()
                self._ctx.repo.put(DELIVERY_KIND, workspace_id, row["id"], row)
                counts["revoked"] += 1; results.append(deepcopy(row)); continue
            now = datetime.fromisoformat(self._ctx.clock().replace("Z", "+00:00"))
            if now.tzinfo is None:
                now = now.replace(tzinfo=timezone.utc)
            next_attempt = row.get("next_attempt_at")
            if next_attempt:
                due = datetime.fromisoformat(str(next_attempt).replace("Z", "+00:00"))
                if due.tzinfo is None:
                    due = due.replace(tzinfo=timezone.utc)
                if now < due:
                    counts["skipped"] += 1; results.append(deepcopy(row)); continue
            if int(row.get("attempts") or 0) >= int(row.get("max_attempts") or 3):
                row["status"] = "dead"; row["updated_at"] = self._ctx.clock()
                self._ctx.repo.put(DELIVERY_KIND, workspace_id, row["id"], row)
                counts["dead"] += 1; results.append(deepcopy(row)); continue
            counts["processed"] += 1
            row["attempts"] = int(row.get("attempts") or 0) + 1
            row["last_attempt_at"] = self._ctx.clock()
            try:
                envelope = {"id": event.get("event_id"), "event_id": event.get("event_id"),
                            "type": event.get("event_type"),
                            "event_version": event.get("schema_version"),
                            "ts": event.get("occurred_at"),
                            "workspace_id": workspace_id, "payload": event.get("payload")}
                bridge_row = {"field_map": sub.get("field_map") or {},
                              "include_envelope": sub.get("include_envelope", True)}
                body_obj = self._platform.event_bridges.transform(envelope, bridge_row)
                body = json.dumps(body_obj, ensure_ascii=False, sort_keys=True,
                                  default=str).encode("utf-8")
                status = self._platform.webhooks._deliver(
                    {"url": sub.get("url"), "secret": sub.get("secret") or ""},
                    str(event.get("event_type") or ""), str(event.get("event_id") or ""), body)
                if status >= 400:
                    raise RuntimeError(f"HTTP {status}")
                row["status"] = "delivered"; row["last_status_code"] = status
                row["delivered_at"] = self._ctx.clock(); row["last_error"] = None
                counts["delivered"] += 1
            except Exception as exc:
                row["last_status_code"] = None
                row["last_error"] = str(exc)[:500]
                max_attempts = int(row.get("max_attempts") or 3)
                if int(row.get("attempts") or 0) >= max_attempts:
                    row["status"] = "dead"; counts["dead"] += 1
                else:
                    row["status"] = "failed"; counts["failed"] += 1
                    backoff = int(sub.get("backoff_seconds") or 0)
                    if backoff:
                        row["next_attempt_at"] = (now + timedelta(seconds=backoff)).isoformat(timespec="seconds")
            row["updated_at"] = self._ctx.clock()
            self._ctx.repo.put(DELIVERY_KIND, workspace_id, row["id"], row)
            results.append(deepcopy(row))
        # Update affected receipt aggregate delivery_status.
        refs = {row.get("receipt_ref") for row in results if row.get("receipt_ref")}
        if receipt_ref:
            refs.add(receipt_ref)
        for ref in refs:
            receipt = self._ctx.repo.get(RECEIPT_KIND, workspace_id, str(ref))
            if not receipt:
                continue
            all_deliveries = [row for row in self._ctx.repo.list(DELIVERY_KIND, workspace_id)
                              if row.get("receipt_ref") == ref]
            receipt = deepcopy(receipt)
            receipt["delivery_status"] = self._aggregate_status(all_deliveries)
            receipt["last_dispatch_at"] = self._ctx.clock()
            self._ctx.repo.put(RECEIPT_KIND, workspace_id, str(ref), receipt)
        if actor:
            self._ctx.audit_event(actor, workspace_id, "event.dispatched",
                                  receipt_ref or "all", counts)
        return {**counts, "deliveries": results}

    def dispatch(self, workspace_id: str, actor: str, *,
                 receipt_ref: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        return self._dispatch(workspace_id, actor, receipt_ref=receipt_ref)

    # ---- replay / read ---------------------------------------------------
    def replay(self, workspace_id: str, actor: str, receipt_ref: str,
               *, subscription_ref: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        receipt = self._ctx.repo.get(RECEIPT_KIND, workspace_id, receipt_ref)
        if receipt is None:
            raise NotFoundError(f"event receipt not found: {receipt_ref!r}")
        event = self._ctx.repo.get(INBOUND_KIND, workspace_id,
                                   str(receipt.get("event_ref") or ""))
        if event is None:
            raise NotFoundError("inbound event not found for receipt")
        rows = [row for row in self._ctx.repo.list(DELIVERY_KIND, workspace_id)
                if row.get("receipt_ref") == receipt_ref
                and (subscription_ref is None or row.get("subscription_ref") == subscription_ref)]
        if not rows:
            # Reconstruct a pending delivery for active matching subscriptions.
            for sub in self._ctx.repo.list(SUBSCRIPTION_KIND, workspace_id):
                if not sub.get("active") or sub.get("revoked_at"):
                    continue
                if event.get("event_type") not in (sub.get("event_types") or []):
                    continue
                if subscription_ref and sub.get("id") != subscription_ref:
                    continue
                delivery_ref = "event_delivery_" + _digest(
                    {"event_ref": event["id"], "subscription_ref": sub["id"]})[:24]
                row = self._ctx.repo.get(DELIVERY_KIND, workspace_id, delivery_ref)
                if row is not None:
                    rows.append(row)
        replayed = []
        for row in rows:
            row = deepcopy(row)
            row["status"] = "pending"; row["attempts"] = 0; row["last_error"] = None
            row["next_attempt_at"] = None; row["manual_replay"] = True
            row["manual_replay_count"] = int(row.get("manual_replay_count") or 0) + 1
            row["updated_at"] = self._ctx.clock()
            self._ctx.repo.put(DELIVERY_KIND, workspace_id, row["id"], row)
            replayed.append(row["id"])
        if not replayed:
            raise ValidationError("no matching subscription delivery to replay")
        return {"receipt_ref": receipt_ref, "event_id": event.get("event_id"),
                "event_ref": event.get("id"), "delivery_refs": replayed,
                "original_event_id_preserved": True,
                "delivery_status": "pending"}

    def get_receipt(self, workspace_id: str, actor: str, receipt_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(RECEIPT_KIND, workspace_id, receipt_ref)
        if row is None:
            raise NotFoundError(f"event receipt not found: {receipt_ref!r}")
        return row

    def deliveries(self, workspace_id: str, actor: str, receipt_ref: str | None = None) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(DELIVERY_KIND, workspace_id)
        if receipt_ref:
            rows = [row for row in rows if row.get("receipt_ref") == receipt_ref]
        return rows

    def list_quarantine(self, workspace_id: str, actor: str) -> list[dict]:
        self._ctx.require(actor, workspace_id, "viewer")
        return self._ctx.repo.list(QUARANTINE_KIND, workspace_id)


__all__ = ["EventTransportService", "event_transport_contract",
           "EVENT_TRANSPORT_SCHEMA", "SOURCE_KIND", "RECEIPT_KIND", "INBOUND_KIND",
           "QUARANTINE_KIND", "SUBSCRIPTION_KIND", "DELIVERY_KIND"]
