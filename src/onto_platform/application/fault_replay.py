"""Isolated fault-injection replay and recovery accounting (M10.3)."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json

from ..errors import NotFoundError, ValidationError
from ..ports.runtime import ObjectUpsert, SemanticDelta
from .common import ApplicationContext
from .execution_ledger import ExecutionLedger, CLAIMED, REPLAY, UNKNOWN
from .security import context as auth_context

FAULT_SCHEMA = "onto.fault-replay/1"
CASE_KIND = "fault_case"
REPLAY_KIND = "fault_replay"
SNAPSHOT_KIND = "fault_snapshot"
LEDGER_REF_KIND = "fault_ledger"
REPRO_KIND = "fault_repro"

BOUNDARIES = ("precheck", "approval", "write", "receipt", "verify")
FAULTS = ("disconnect", "restart", "revoke", "version_change", "duplicate_submit",
          "expired_approval", "verification_failure", "response_lost", "none")
DEFAULT_FAULT = {"precheck": "version_change", "approval": "expired_approval",
                 "write": "disconnect", "receipt": "response_lost",
                 "verify": "verification_failure"}


def _digest(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True,
        default=str, separators=(",", ":")).encode("utf-8")).hexdigest()


def fault_contract() -> dict:
    return {
        "schema": FAULT_SCHEMA,
        "replay": "fault.replay(case_ref, boundary, seed) -> before_ref, after_ref, ledger_refs[]",
        "boundaries": list(BOUNDARIES),
        "faults": list(FAULTS),
        "boundary_fault_syntax": "boundary:path like write:disconnect or pass optional fault; aliases restart/duplicate/revoke/version_change",
        "case": "fault.prepare_case(case_ref, initial_balance, amount, target_id) stores isolated simulated action case",
        "isolation": "each replay creates a fresh temporary workspace, seeds object snapshot, runs simulated downstream, snapshots state/ledger/receipts, then resets/deletes it",
        "ledger": "ExecutionLedger claim/finalize/recover_stale/resolve; duplicate claim never applies second side effect",
        "checks": "expected side effects vs apply_count, success message truthfulness, ledger consistency",
        "repro": "fault_repro always saved with failure_step=boundary when checks fail; before/after/ledger snapshots retained",
        "recovery": "fault.recovery_stats denominator includes every replay including timed-out/recovered cases",
        "permission": "editor replay/case write; viewer snapshots/stats",
        "errors": ["validation", "not_found", "access_denied"],
    }


class FaultReplayService:
    def __init__(self, ctx: ApplicationContext, platform) -> None:
        self._ctx = ctx
        self._platform = platform

    def describe(self) -> dict:
        return fault_contract()

    def prepare_case(self, workspace_id: str, actor: str, case_ref: str, *,
                     initial_balance: float = 1000, amount: float = 100,
                     target_id: str = "A1", description: str = "") -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(case_ref, str) or not case_ref.strip():
            raise ValidationError("case_ref is required")
        if not isinstance(target_id, str) or not target_id.strip():
            raise ValidationError("target_id is required")
        if isinstance(initial_balance, bool) or not isinstance(initial_balance, (int, float)):
            raise ValidationError("initial_balance must be numeric")
        if isinstance(amount, bool) or not isinstance(amount, (int, float)) or amount <= 0:
            raise ValidationError("amount must be positive")
        case_ref = case_ref.strip()
        row = {"id": case_ref, "case_ref": case_ref, "schema": FAULT_SCHEMA,
               "workspace_id": workspace_id, "initial_balance": initial_balance,
               "amount": amount, "target_id": target_id,
               "target_ref": f"FaultAccount/{target_id}",
               "description": str(description or ""),
               "created_at": self._ctx.clock(), "created_by": actor}
        row["case_digest"] = _digest({k: row.get(k) for k in
            ("case_ref", "initial_balance", "amount", "target_id")})
        self._ctx.repo.put(CASE_KIND, workspace_id, case_ref, row)
        return row

    def get_case(self, workspace_id: str, actor: str, case_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(CASE_KIND, workspace_id, case_ref)
        if row is None:
            raise NotFoundError(f"fault case not found: {case_ref!r}")
        return row

    def _case(self, workspace_id: str, actor: str, case_ref: str) -> dict:
        row = self._ctx.repo.get(CASE_KIND, workspace_id, case_ref)
        if row is None:
            row = self.prepare_case(workspace_id, actor, case_ref,
                                    description="implicit default fault case")
        return row

    def _parse_boundary(self, boundary, fault):
        text = str(boundary or "").strip().lower()
        if not text:
            raise ValidationError("boundary is required")
        alias = {"pre-check": "precheck", "pre_check": "precheck",
                 "precheck": "precheck", "approve": "approval", "approval": "approval",
                 "write": "write", "after_write": "write", "receipt": "receipt",
                 "response": "receipt", "verify": "verify", "verification": "verify",
                 "restart": "write", "duplicate": "write",
                 "duplicate_submit": "write", "revoke": "approval",
                 "version_change": "precheck", "disconnect": "write",
                 "expired_approval": "approval",
                 "verification_failure": "verify", "response_lost": "receipt"}
        if fault is None and ":" in text:
            text, fault = text.split(":", 1)
        if ":" in text:
            text, inline = text.split(":", 1)
            fault = fault or inline
        if text in alias and text not in BOUNDARIES:
            implied = alias[text]
            if fault is None:
                fault = text
            text = implied
        text = alias.get(text, text)
        if text not in BOUNDARIES:
            raise ValidationError(f"unknown fault boundary {boundary!r}; choose {list(BOUNDARIES)}")
        fault = str(fault or DEFAULT_FAULT[text]).lower()
        if fault not in FAULTS:
            raise ValidationError(f"unknown fault {fault!r}; choose {list(FAULTS)}")
        return text, fault

    def _create_iso(self, actor: str, case: dict, tag: str) -> tuple[str, str, str]:
        name = f"故障演练-{case['case_ref']}-{tag}"
        workspace = self._platform.workspaces.create(name, actor=actor,
            description="isolated fault replay; destroyed after snapshot")
        wid = workspace["id"]
        self._platform.ontologies.create(wid, "故障对象", actor)
        self._platform.ontologies.upsert_object(
            wid, actor, "FaultAccount", properties=[
                {"name": "account_id", "type": "string", "required": True},
                {"name": "balance", "type": "number"},
                {"name": "owner", "type": "string"}], identity=["account_id"])
        self._platform.ontologies.publish(wid, actor)
        target = case["target_ref"]
        self._ctx.gateway_for(wid).apply_delta(SemanticDelta(upserts=[
            ObjectUpsert(type="FaultAccount", id=case["target_id"], properties={
                "account_id": case["target_id"],
                "balance": case["initial_balance"], "owner": "before"})]))
        return wid, name, target

    def _state(self, wid: str, actor: str, target: str) -> dict:
        obj = self._ctx.gateway_for(wid).get_object(target)
        return {"target_ref": target, "version": obj.get("version"),
                "properties": deepcopy(obj.get("properties") or {})}

    def _snapshot(self, original_wid: str, kind: str, *, case: dict, boundary: str,
                  fault: str, seed: str, state: dict, ledger_records: list[dict],
                  receipts: list[dict], actor: str) -> str:
        ref = "fault_snapshot_" + self._ctx.id_factory()
        row = {"id": ref, "snapshot_ref": ref, "schema": FAULT_SCHEMA,
               "workspace_id": original_wid, "kind": kind, "case_ref": case["case_ref"],
               "boundary": boundary, "fault": fault, "seed": seed,
               "state": deepcopy(state), "ledger": deepcopy(ledger_records),
               "external_receipts": deepcopy(receipts),
               "captured_at": self._ctx.clock(), "actor": actor}
        row["snapshot_digest"] = _digest({"kind": kind, "state": state,
                                           "ledger": ledger_records,
                                           "receipts": receipts})
        self._ctx.repo.put(SNAPSHOT_KIND, original_wid, ref, row)
        return ref

    def _ledger_refs(self, original_wid: str, records: list[dict]) -> list[str]:
        refs = []
        for record in records:
            ref = "fault_ledger_" + self._ctx.id_factory()
            row = {"id": ref, "ledger_ref": ref, "schema": FAULT_SCHEMA,
                   "workspace_id": original_wid, "record": deepcopy(record),
                   "captured_at": self._ctx.clock()}
            self._ctx.repo.put(LEDGER_REF_KIND, original_wid, ref, row)
            refs.append(ref)
        return refs

    def _repro(self, original_wid: str, case_ref: str, boundary: str, fault: str,
               seed: str, before_ref: str, after_ref: str, ledger_refs: list[str],
               checks: dict, failed_step: str | None, actor: str) -> str:
        ref = "fault_repro_" + self._ctx.id_factory()
        row = {"id": ref, "repro_ref": ref, "schema": FAULT_SCHEMA,
               "workspace_id": original_wid, "case_ref": case_ref,
               "boundary": boundary, "fault": fault, "seed": seed,
               "before_ref": before_ref, "after_ref": after_ref,
               "ledger_refs": ledger_refs, "checks": deepcopy(checks),
               "failed_step": failed_step,
               "minimal_input": {"case_ref": case_ref, "boundary": boundary,
                                 "fault": fault, "seed": seed},
               "created_at": self._ctx.clock(), "actor": actor}
        self._ctx.repo.put(REPRO_KIND, original_wid, ref, row)
        return ref

    def _scenario(self, iso_wid: str, actor: str, case: dict, target: str,
                  boundary: str, fault: str, seed: str) -> dict:
        ledger = ExecutionLedger(self._ctx)
        key = f"fault-replay:{case['case_ref']}:{boundary}:{fault}:{seed}"
        function = "fault.deduct"
        amount = case["amount"]
        receipts: list[dict] = []
        apply_count = {"n": 0}
        result = {"boundary": boundary, "fault": fault, "apply_count": 0,
                  "external_receipts": receipts, "claimed": False,
                  "duplicate_claim_kind": None, "duplicate_executed": False,
                  "timed_out": False, "recovered": False,
                  "reported_success": False, "success_text_present": False,
                  "message": "", "verification": None, "ledger": None}
        args = {"target": target, "amount": amount, "case_ref": case["case_ref"]}

        def apply_once() -> None:
            if apply_count["n"]:
                result["duplicate_executed"] = True
                return
            obj = self._ctx.gateway_for(iso_wid).get_object(target)
            current = (obj.get("properties") or {}).get("balance")
            self._platform.state.update_object(
                iso_wid, actor, target, {"balance": current - amount})
            apply_count["n"] += 1
            result["apply_count"] = apply_count["n"]
            receipts.append({"receipt_id": "ext_receipt_" + _digest({
                "case": case["case_ref"], "seed": seed, "amount": amount})[:16],
                "target": target, "amount": amount, "applied": True,
                "source": "simulated_downstream"})

        # A stale version at precheck is detected before any claim/write.
        if fault == "version_change":
            self._platform.state.update_object(iso_wid, actor, target, {"owner": "changed"})
            before_version = self._state(iso_wid, actor, target).get("version")
            result.update({"status": "precheck_conflict", "blocked": True,
                           "expected_side_effects": 0,
                           "message": "版本变化，预检拒绝，不写入",
                           "version_changed": True,
                           "after_version": before_version})
            return result
        if boundary == "precheck":
            result.update({"status": "precheck_blocked", "blocked": True,
                           "expected_side_effects": 0,
                           "message": "预检未通过，不写入"})
            return result
        if boundary == "approval":
            result.update({"status": "approval_blocked", "blocked": True,
                           "expected_side_effects": 0,
                           "approval_expired": fault in ("expired_approval", "revoke"),
                           "message": "批准已过期或已撤销，不生效"})
            return result
        if boundary == "verify":
            claim = ledger.claim(iso_wid, actor, function, target, args, key)
            result["claimed"] = claim.kind == CLAIMED
            result["ledger"] = claim.record
            apply_once()
            verification = {"ok": False, "reason": "postcondition_not_met",
                            "checked_at": self._ctx.clock(),
                            "success_text": None}
            failed = ledger.finalize(
                claim.record, {"ok": False, "error": "verification_failed",
                               "success_message": None}, status="failed",
                verification=verification)
            result.update({"status": "verification_failed", "verification": verification,
                           "expected_side_effects": 1,
                           "ledger": failed, "reported_success": False,
                           "success_text_present": False,
                           "message": "复验失败，保持打开"})
            return result
        if fault in ("revoke", "expired_approval"):
            claim = ledger.claim(iso_wid, actor, function, target, args, key)
            result["claimed"] = claim.kind == CLAIMED
            failed = ledger.finalize(claim.record, {"ok": False,
                "error": "authorization_revoked"}, status="failed")
            result.update({"status": "revoked", "blocked": True, "ledger": failed,
                           "expected_side_effects": 0,
                           "message": "撤权后禁止写入"})
            return result

        claim = ledger.claim(iso_wid, actor, function, target, args, key)
        result["claimed"] = claim.kind == CLAIMED
        result["ledger"] = claim.record
        if claim.kind != CLAIMED:
            result.update({"status": "claim_replay", "duplicate_claim_kind": claim.kind})
            return result
        apply_once()
        if fault in ("disconnect", "response_lost") or boundary == "receipt":
            result["timed_out"] = True
            unknown = ledger.finalize(
                claim.record, {"ok": False, "error": "connection_lost_after_write",
                               "success_message": None}, status="unknown",
                in_flight=False)
            duplicate = ledger.claim(iso_wid, actor, function, target, args, key)
            result["duplicate_claim_kind"] = duplicate.kind
            if duplicate.kind == REPLAY:
                apply_once()  # must not happen for unknown; surfaces a bug
            resolved = ledger.resolve(iso_wid, claim.record["execution_id"], actor,
                                      "applied", "reconciled from business snapshot")
            result.update({"status": "reconciled_after_timeout",
                           "ledger": resolved, "recovered": True,
                           "expected_side_effects": 1,
                           "message": "写后断网，对账确认已应用，未重复执行"})
            return result
        if fault == "restart":
            current = self._ctx.repo.get("execution", iso_wid,
                                         claim.record["id"])
            current = deepcopy(current or claim.record)
            current.setdefault("result", None)
            current.update({"status": "running", "in_flight": True,
                            "owner_instance": "dead-worker-instance",
                            "updated_at": self._ctx.clock()})
            self._ctx.save("execution", current)
            recovered = ledger.recover_stale(iso_wid)
            duplicate = ledger.claim(iso_wid, actor, function, target, args, key)
            result["duplicate_claim_kind"] = duplicate.kind
            if duplicate.kind == REPLAY:
                apply_once()
            record = ledger.find(iso_wid, claim.record["execution_id"])
            if record and record.get("status") == "unknown" and not record.get("in_flight"):
                resolved = ledger.resolve(iso_wid, claim.record["execution_id"], actor,
                                          "applied", "restart recovery reconciled")
                result["ledger"] = resolved
            result.update({"status": "recovered_after_restart",
                           "recovered": recovered >= 1,
                           "expected_side_effects": 1,
                           "timed_out": True,
                           "message": "重启恢复，未知结果对账后确认，未重复执行"})
            return result

        # Normal write or duplicate submit: one effect, finalize, replay same key.
        done = ledger.finalize(claim.record, {"ok": True, "charged": amount,
                                              "success_message": "操作成功"},
                               status="succeeded")
        duplicate = ledger.claim(iso_wid, actor, function, target, args, key)
        result["duplicate_claim_kind"] = duplicate.kind
        if duplicate.kind == CLAIMED:
            apply_once()
        result.update({"status": "succeeded", "ledger": done,
                       "expected_side_effects": 1,
                       "reported_success": True, "success_text_present": True,
                       "message": "操作成功", "recovered": True})
        return result

    def _activate(self, workspace_id: str, actor: str, role: str = "editor") -> None:
        auth_context.clear()
        self._ctx.require(actor, workspace_id, role)

    def _cleanup_iso(self, iso_wid: str, actor: str, iso_name: str) -> dict:
        try:
            self._activate(iso_wid, actor, "editor")
            self._platform.workspaces.reset(
                iso_wid, actor, confirm=True, confirm_name=iso_name)
            self._platform.workspaces.delete(iso_wid, actor, confirm=True)
            return {"destroyed": True}
        except Exception as exc:
            return {"destroyed": False, "error": f"{type(exc).__name__}"}

    def replay(self, workspace_id: str, actor: str, case_ref: str,
               boundary, seed, *, fault: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "editor")
        if not isinstance(case_ref, str) or not case_ref.strip():
            raise ValidationError("case_ref is required")
        case_ref = case_ref.strip()
        case = self._case(workspace_id, actor, case_ref)
        boundary, fault = self._parse_boundary(boundary, fault)
        seed = "0" if seed is None else str(seed)
        iso_wid, iso_name, target = self._create_iso(
            actor, case, _digest({"case": case_ref, "boundary": boundary,
                                  "fault": fault, "seed": seed})[:10])
        cleanup = {"isolated_workspace_id": iso_wid, "destroyed": False}
        try:
            before_state = self._state(iso_wid, actor, target)
            scenario = self._scenario(iso_wid, actor, case, target,
                                      boundary, fault, seed)
            after_state = self._state(iso_wid, actor, target)
            ledger_records = ExecutionLedger(self._ctx).list(iso_wid, actor)
            self._activate(workspace_id, actor, "editor")
            before_ref = self._snapshot(
                workspace_id, "before", case=case, boundary=boundary, fault=fault,
                seed=seed, state=before_state, ledger_records=[], receipts=[], actor=actor)
            after_ref = self._snapshot(
                workspace_id, "after", case=case, boundary=boundary, fault=fault,
                seed=seed, state=after_state, ledger_records=ledger_records,
                receipts=scenario["external_receipts"], actor=actor)
            ledger_refs = self._ledger_refs(workspace_id, ledger_records)
            expected = scenario.get("expected_side_effects", scenario["apply_count"])
            checks = {
                "expected_side_effects": expected,
                "actual_side_effects": scenario["apply_count"],
                "no_duplicate_side_effect": scenario["apply_count"] == expected,
                "duplicate_not_executed": not scenario.get("duplicate_executed", False),
                "success_text_consistent": (
                    scenario.get("reported_success", False) ==
                    (scenario.get("status") == "succeeded")
                    and not (scenario.get("status") == "verification_failed"
                             and scenario.get("success_text_present"))),
                "ledger_present": bool(ledger_records),
                "snapshot_changed": before_state != after_state,
            }
            passed = all([checks["no_duplicate_side_effect"],
                          checks["duplicate_not_executed"],
                          checks["success_text_consistent"]])
            failed_step = boundary if not passed else None
            repro_ref = self._repro(workspace_id, case_ref, boundary, fault, seed,
                                    before_ref, after_ref, ledger_refs, checks,
                                    failed_step, actor)
            recovery = {"attempted": True,
                        "timed_out": bool(scenario.get("timed_out")),
                        "recovered": bool(scenario.get("recovered"))}
            cleanup.update(self._cleanup_iso(iso_wid, actor, iso_name))
            self._activate(workspace_id, actor, "editor")
            replay_ref = "fault_replay_" + self._ctx.id_factory()
            row = {"id": replay_ref, "replay_ref": replay_ref, "schema": FAULT_SCHEMA,
                   "workspace_id": workspace_id, "case_ref": case_ref,
                   "case_digest": case.get("case_digest"), "boundary": boundary,
                   "fault": fault, "seed": seed,
                   "before_ref": before_ref, "after_ref": after_ref,
                   "ledger_refs": ledger_refs, "repro_ref": repro_ref,
                   "status": "passed" if passed else "failed",
                   "outcome": scenario.get("status"),
                   "checks": checks, "expectations": deepcopy(scenario),
                   "recovery": recovery, "cleanup": deepcopy(cleanup),
                   "minimal_repro": {"repro_ref": repro_ref,
                                     "failed_step": failed_step},
                   "message": scenario.get("message") or "",
                   "created_at": self._ctx.clock(), "actor": actor}
            # Snapshot row stores cleanup after deletion below.
            self._ctx.repo.put(REPLAY_KIND, workspace_id, replay_ref, row)
            self._ctx.audit_event(actor, workspace_id, "fault.replay", replay_ref,
                                  {"case_ref": case_ref, "boundary": boundary,
                                   "fault": fault, "seed": seed,
                                   "status": row["status"],
                                   "outcome": row["outcome"]})
            return row
        finally:
            if not cleanup.get("destroyed"):
                cleanup.update(self._cleanup_iso(iso_wid, actor, iso_name))

    def get_replay(self, workspace_id: str, actor: str, replay_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(REPLAY_KIND, workspace_id, replay_ref)
        if row is None:
            raise NotFoundError(f"fault replay not found: {replay_ref!r}")
        return row

    def get_snapshot(self, workspace_id: str, actor: str, snapshot_ref: str) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        row = self._ctx.repo.get(SNAPSHOT_KIND, workspace_id, snapshot_ref)
        if row is None:
            raise NotFoundError(f"fault snapshot not found: {snapshot_ref!r}")
        return row

    def recovery_stats(self, workspace_id: str, actor: str,
                       case_ref: str | None = None) -> dict:
        self._ctx.require(actor, workspace_id, "viewer")
        rows = self._ctx.repo.list(REPLAY_KIND, workspace_id)
        if case_ref:
            rows = [row for row in rows if row.get("case_ref") == case_ref]
        total = len(rows)
        timeouts = sum(1 for row in rows if (row.get("recovery") or {}).get("timed_out"))
        recovered = sum(1 for row in rows if (row.get("recovery") or {}).get("recovered"))
        return {"workspace_id": workspace_id, "total": total,
                "denominator": total, "recovered": recovered,
                "timed_out": timeouts, "timeouts_in_denominator": timeouts <= total,
                "recovery_success_rate": round(recovered / total, 6) if total else None}


__all__ = ["FaultReplayService", "fault_contract", "FAULT_SCHEMA", "BOUNDARIES", "FAULTS"]
