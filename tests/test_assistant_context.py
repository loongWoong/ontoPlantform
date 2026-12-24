"""F07: assistant references current objects/collections and shows tool failures."""

from __future__ import annotations

import json

import pytest

from onto_platform.errors import ValidationError
from onto_platform.ports.llm import LLMResponse
from tests.conftest import seed_workspace


class CaptureProvider:
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []

    def complete(self, messages):
        self.calls.append(list(messages))
        content = self.replies.pop(0) if self.replies else '{"think":"done","answer":"done"}'
        return LLMResponse(content=content)


def _saved_set(platform, wid):
    app = platform.applications.create(wid, "admin", "对象集合应用")
    platform.applications.add_query(
        wid, app["id"], "admin", "set_low_balance", "Vehicle",
        filters={"balance__lt": 50})
    return app["id"]


def test_agent_receives_current_object_and_collection_context(platform):
    wid = seed_workspace(platform)
    app_id = _saved_set(platform, wid)
    provider = CaptureProvider([
        json.dumps({"think": "read the referenced object",
                    "action": {"tool": "get",
                               "args": {"ref": "Vehicle/V002"}}}),
        json.dumps({"think": "done", "answer": "V002 balance is 20"}),
    ])
    run = platform.intelligence.agent(
        wid, "admin", "解释引用的低余额对象", provider=provider,
        context={"refs": ["Vehicle/V002"],
                 "sets": [{"app_id": app_id, "alias": "set_low_balance",
                           "params": {}}]})
    assert run["context"]["refs"] == [{
        "ref": "Vehicle/V002", "status": "ok",
        "object_type": "Vehicle", "object_id": "V002"}]
    assert run["context"]["sets"] == [{
        "app_id": app_id, "alias": "set_low_balance", "status": "ok",
        "returned": 1, "param_keys": []}]
    prompt = "\n".join(str(m.content) for m in provider.calls[0])
    assert "REFERENCED OBJECT Vehicle/V002" in prompt
    assert '"balance": 20' in prompt
    assert f"REFERENCED SET {app_id}/set_low_balance (1 objects)" in prompt
    assert "V002" in prompt and "V001" not in prompt.split(
        "REFERENCED SET")[1]
    assert run["tool_calls"][0]["tool"] == "get"
    assert run["tool_calls"][0]["ok"] is True
    assert any(item["tool"] == "finish" for item in run["tool_calls"])
    assert "V002 balance is 20" in run["answer"]


def test_agent_tool_failure_is_structured_and_visible(platform):
    wid = seed_workspace(platform)
    provider = CaptureProvider([
        json.dumps({"think": "try a missing tool",
                    "action": {"tool": "no_such_tool", "args": {}}}),
        json.dumps({"think": "I cannot use that tool", "answer": "工具不可用"}),
    ])
    run = platform.intelligence.agent(
        wid, "admin", "尝试工具", provider=provider)
    call = run["tool_calls"][0]
    assert call["tool"] == "no_such_tool"
    assert call["ok"] is False
    assert "unknown tool" in call["error"]
    assert run["steps"][0]["observation"].startswith("tool error:")


def test_agent_context_reports_missing_reference_not_found(platform):
    wid = seed_workspace(platform)
    provider = CaptureProvider(['{"think":"done","answer":"ok"}'])
    run = platform.intelligence.agent(
        wid, "admin", "定位对象", provider=provider,
        context={"refs": ["Vehicle/DOESNOTEXIST"]})
    assert run["context"]["refs"] == [
        {"ref": "Vehicle/DOESNOTEXIST", "status": "not_found"}]
    prompt = "\n".join(str(m.content) for m in provider.calls[0])
    assert "REFERENCED OBJECT Vehicle/DOESNOTEXIST: not found" in prompt


def test_agent_without_provider_explains_deterministic_alternatives(platform):
    wid = seed_workspace(platform)
    with pytest.raises(ValidationError) as excinfo:
        platform.intelligence.agent(wid, "admin", "目标")
    message = str(excinfo.value)
    assert "no LLM provider configured" in message
    assert "deterministic rule-pack templates" in message
    assert "问一问" in message
