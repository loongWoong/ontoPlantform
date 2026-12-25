"""M09.1 unified policy.check and effective authorization view."""

from __future__ import annotations

import pytest

from onto_platform.application.security.policy_check import policy_contract
from onto_platform.errors import ValidationError


def test_policy_contract_allows_and_default_denies_unknown_operation(platform, workspace_id):
    contract = policy_contract()
    assert contract["schema"] == "onto.policy-check/1"
    assert contract["default"].startswith("deny")
    assert "constraints" in contract["fields"]

    allowed = platform.policy.check(
        workspace_id, "admin", "user:admin", "workspace", "workspace.read")
    assert allowed["allow"] is True
    assert allowed["decision"]["effect"] == "allow"
    assert allowed["policy_version"] == platform.ctx.security.active_policy(workspace_id).version
    assert allowed["decision"]["policy_version"] == allowed["policy_version"]
    for key in ("row_scope", "field_masks", "obligations", "outbound"):
        assert key in allowed["constraints"]

    denied = platform.policy.check(
        workspace_id, "admin", "user:admin", "workspace", "undeclared.operation")
    assert denied["allow"] is False
    assert denied["decision"]["effect"] == "deny"
    assert denied["decision"]["reason"] == "no_matching_action_policy"
    # The check is read-only and never binds a user-supplied tenant.
    assert denied["resource"]["tenant_id"] == allowed["resource"]["tenant_id"]
    assert denied["resource"]["workspace_id"] == workspace_id
    with pytest.raises(ValidationError):
        platform.policy.check(workspace_id, "admin", "admin", "workspace", "")
    with pytest.raises(ValidationError):
        platform.policy.check(workspace_id, "admin", "admin", "", "workspace.read")
    with pytest.raises(ValidationError):
        platform.policy.check(workspace_id, "admin", "ghost:admin",
                              "workspace", "workspace.read")


def test_effective_view_shows_role_org_and_external_client_without_elevation(platform, workspace_id):
    platform.workspaces.add_member(workspace_id, "bob", "viewer", "admin")
    viewer = platform.policy.effective(workspace_id, "admin", "user:bob")
    assert viewer["roles"] == ["viewer"]
    assert viewer["policy_version"] == platform.ctx.security.active_policy(workspace_id).version
    assert any(action["action"] == "workspace.read" for action in viewer["actions"])
    assert viewer["client"]["kind"] == "user" and viewer["client"]["external"] is False
    assert viewer["default"] == "deny"

    platform.ctx.security.create_binding(
        workspace_id, "admin", subject_type="service", subject_id="svc-bot", role="viewer")
    service = platform.policy.effective(workspace_id, "admin", "service:svc-bot")
    assert service["roles"] == ["viewer"]
    assert service["client"]["kind"] == "service"
    assert service["client"]["external"] is True
    assert service["actions"]
    assert platform.policy.check(
        workspace_id, "admin", "service:svc-bot", "workspace", "workspace.read")["allow"] is True
    # The same identifier as a user does not inherit the service binding.
    assert platform.policy.effective(
        workspace_id, "admin", "user:svc-bot")["roles"] == []

    admin_view = platform.policy.effective(workspace_id, "admin", "user:admin")
    agent = platform.policy.effective(workspace_id, "admin", "agent:worker@admin")
    assert agent["subject"]["kind"] == "agent"
    assert agent["subject"]["on_behalf_of"] == "admin"
    assert set(agent["roles"]) <= set(admin_view["roles"])
    assert agent["client"]["external"] is True

    # The existing security.read policy allows a viewer to inspect effective
    # grants in this workspace (the permission console is workspace-scoped);
    # the view never lets the viewer assume the other subject's roles.
    other = platform.policy.effective(workspace_id, "bob", "user:admin")
    assert "owner" in other["roles"]
    self_view = platform.policy.effective(workspace_id, "bob", "bob")
    assert self_view["roles"] == ["viewer"]
    assert set(self_view["roles"]) < set(other["roles"])


def test_policy_check_exposes_field_masks_and_row_scope_from_active_policy(platform, workspace_id):
    from tests.test_security import _owners_who_can_publish, _publish, _viewer_document

    platform.workspaces.add_member(workspace_id, "bob", "viewer", actor="admin")
    _owners_who_can_publish(platform, workspace_id, "approver")
    document = _viewer_document()
    for rule in document["actionPolicies"]:
        if rule["action"] == "object.read":
            rule["fieldMasks"] = [{"field": "plate", "mask": "plate"}]
    _publish(platform, workspace_id, document, approver="approver")
    result = platform.policy.check(
        workspace_id, "admin", "user:bob", "Vehicle/V001", "object.read")
    assert result["allow"] is True
    assert result["constraints"]["field_masks"] == [
        {"field": "plate", "mask": "plate"}]
    assert result["constraints"]["row_scope"] is not None
    assert result["policy_version"] >= 1
    assert result["policy_source"] == "published"
    assert result["decision"]["policy_version"] == result["policy_version"]


def test_policy_http_routes_support_top_level_and_security_namespace(platform, workspace_id, http_server):
    from conftest import http_get, http_post

    base, wid = http_server
    body = {"subject_ref": "user:admin", "resource_ref": "workspace",
            "operation": "workspace.read"}
    for path in (f"/api/workspaces/{wid}/policy/check?user=admin",
                 f"/api/workspaces/{wid}/security/policy/check?user=admin"):
        status, result = http_post(base, path, body)
        assert status == 200 and result["allow"] is True
    status, view = http_get(base, f"/api/workspaces/{wid}/policy/effective?user=admin")
    assert status == 200
    assert view["subject"]["id"] == "admin"
    assert view["actions"]
