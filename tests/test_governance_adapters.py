"""Step 4 治理与提供商兼容适配器单元测试。"""
from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from openbimagent.core.governance import (
    GovernanceDecision,
    ToolGovernanceAdapter,
    default_governance_adapter,
)
from openbimagent.core.hooks import HookVeto, default_hook_bus, reset_hook_bus
from openbimagent.core.loop import AgentLoop
from openbimagent.core.plugin import (
    BIMPlugin,
    CapabilityPolicyDecision,
    CapabilityPolicyRule,
    PluginPolicyForbiddenError,
    PluginRegistry,
)
from openbimagent.core.requirements import refresh_requirements
from openbimagent.core.toolset import reset_toolset, set_toolset
from openbimagent.providers.adapter import call_with_resilience, is_retryable_error
from openbimagent.server.fastapi_app import AppSettings, create_app
from openbimagent.server.workbench_llm import WorkbenchChatRegistry
from openbimagent.session.store import SessionStore


class _EchoPlugin(BIMPlugin):
    plugin_id = "test_gov_plugin"
    name = "test_gov_plugin"
    provides_capabilities = ("utility:solve", "utility:blocked_by_org", "utility:forbidden")

    def __init__(self) -> None:
        super().__init__()
        self.calls: list[tuple[str, dict[str, Any]]] = []
        for cap in self.provides_capabilities:
            self.register_handler(cap, lambda _cap=cap, **kw: self._handle(_cap, **kw))

    def _handle(self, cap: str, **kw: Any) -> dict[str, Any]:
        self.calls.append((cap, dict(kw)))
        return {"ok": True, "capability": cap}


def test_tool_governance_adapter_unifies_org_toolset_and_policy(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    req = tmp_path / "requirements.toml"
    req.write_text('[deny]\ntools = ["utility:blocked_by_org", "bash:rm -rf *"]\n', encoding="utf-8")
    monkeypatch.setenv("OPENBIMAGENT_REQUIREMENTS_FILE", str(req))
    refresh_requirements()
    set_toolset("minimal")
    try:
        reg = PluginRegistry()
        reg.set_capability_policies(
            (
                CapabilityPolicyRule("utility:forbidden", CapabilityPolicyDecision.FORBIDDEN, "禁止测试"),
                CapabilityPolicyRule("cad_host:blender.execute", CapabilityPolicyDecision.PROMPT, "需人工确认"),
            )
        )
        plugin = _EchoPlugin()
        reg.register(plugin)

        gov = default_governance_adapter()
        assert isinstance(gov, ToolGovernanceAdapter)

        # 1. org_denied 优先级最高（覆盖 toolset/policy）
        v_org = gov.evaluate_capability("utility:blocked_by_org", registry=reg)
        assert v_org.decision is GovernanceDecision.DENY
        assert v_org.code == "org_denied"
        assert v_org.org_locked is True

        with pytest.raises(PluginPolicyForbiddenError) as exc_info:
            reg.invoke("utility:blocked_by_org")
        assert exc_info.value.code == "org_denied"

        # 2. minimal toolset 禁止未授权能力（例如 memory:read 不在 minimal? 若 in minimal 改测试 cad_host）
        v_toolset = gov.evaluate_capability("cad_host:blender.execute", registry=reg, allow_prompt=False)
        assert v_toolset.decision is GovernanceDecision.DENY
        assert v_toolset.code == "toolset_denied"

        # 3. 切回 full，检查 FORBIDDEN 与 PROMPT（allow_prompt=False vs True）
        set_toolset("full")
        v_forb = gov.evaluate_capability("utility:forbidden", registry=reg)
        assert v_forb.decision is GovernanceDecision.DENY
        assert v_forb.code == "policy_denied"

        v_http_prompt = gov.evaluate_capability("cad_host:blender.execute", registry=reg, allow_prompt=False)
        assert v_http_prompt.decision is GovernanceDecision.UNAVAILABLE
        assert v_http_prompt.code == "approval_binding_required"

        v_prompt = gov.evaluate_capability("cad_host:blender.execute", registry=reg, confirm=False, allow_prompt=True)
        assert v_prompt.decision is GovernanceDecision.PROMPT

        v_allow = gov.evaluate_capability("cad_host:blender.execute", registry=reg, confirm=True, allow_prompt=True)
        assert v_allow.decision is GovernanceDecision.ALLOW

        # 4. evaluate_tool_call 校验 bash org_locked & lookup_api/execute_plan ceiling
        assert gov.evaluate_tool_call("bash", {"command": "rm -rf /tmp"}).code == "org_denied"
        assert gov.evaluate_tool_call("mcp_call", {"server": "s", "tool": "lookup_api"}).decision is GovernanceDecision.ALLOW
        assert gov.evaluate_tool_call("mcp_call", {"server": "s", "tool": "execute_plan"}).decision is GovernanceDecision.PROMPT
    finally:
        reset_toolset()
        monkeypatch.delenv("OPENBIMAGENT_REQUIREMENTS_FILE", raising=False)
        refresh_requirements()


def test_http_plugins_invoke_respects_org_denied(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key, name in {
        "SESSIONS_DIR": "sessions",
        "WORKSPACES_FILE": "workspaces.json",
        "PENDING_APPROVALS": "pending.json",
        "AUDIT_LOG": "audit.jsonl",
        "LLM_BASELINE": "baseline.toml",
        "CUSTOM_PROVIDERS": "providers.json",
    }.items():
        monkeypatch.setenv("OPENBIMAGENT_" + key, str(tmp_path / name))
    req = tmp_path / "requirements.toml"
    req.write_text('[deny]\ntools = ["utility:solve"]\n', encoding="utf-8")
    monkeypatch.setenv("OPENBIMAGENT_REQUIREMENTS_FILE", str(req))
    refresh_requirements()
    try:
        app = create_app(AppSettings(token="tok", workspace_roots=(tmp_path,)))
        client = TestClient(
            app,
            base_url="http://localhost",
            headers={"Authorization": "Bearer tok", "X-Request-ID": "gov-test"},
        )
        resp = client.post("/api/v1/plugins/invoke", json={"capability": "utility:solve", "payload": {}})
        assert resp.status_code == 403
        assert resp.json()["code"] == "org_denied"
    finally:
        monkeypatch.delenv("OPENBIMAGENT_REQUIREMENTS_FILE", raising=False)
        refresh_requirements()


def test_agent_loop_dispatch_triggers_pre_and_post_tool_hooks(tmp_path: Path) -> None:
    reset_hook_bus()
    seen: list[tuple[str, str]] = []
    bus = default_hook_bus()
    bus.register("pre_tool", lambda capability="", **_: seen.append(("pre", str(capability))))
    bus.register("post_tool", lambda capability="", **_: seen.append(("post", str(capability))))

    work = tmp_path / "work"
    work.mkdir()
    (work / "note.txt").write_text("ok", encoding="utf-8")
    session = SessionStore.create(tmp_path / "sessions", title="hooks-loop")
    try:
        responses = [
            {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c1", "type": "function", "function": {"name": "read", "arguments": '{"path":"note.txt"}'}}
            ]}}]},
            {"choices": [{"message": {"role": "assistant", "content": "done"}}]},
        ]
        loop = AgentLoop(["read"], session, chat_fn=lambda **_: responses.pop(0), workdir=work)
        assert loop.run("read note") == "done"
        assert ("pre", "read") in seen
        assert ("post", "read") in seen

        # HookVeto 拦截时 fail-closed 返回 denied 信封
        reset_hook_bus()
        default_hook_bus().register("pre_tool", lambda **_: (_ for _ in ()).throw(HookVeto("blocked by policy")))
        responses2 = [
            {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
                {"id": "c2", "type": "function", "function": {"name": "read", "arguments": '{"path":"note.txt"}'}}
            ]}}]},
            {"choices": [{"message": {"role": "assistant", "content": "vetoed"}}]},
        ]
        loop2 = AgentLoop(["read"], session, chat_fn=lambda **_: responses2.pop(0), workdir=work)
        assert loop2.run("read note again") == "vetoed"
        events = session.load()
        veto_results = [e for e in events if getattr(e.payload, "phase", None) == "result" and e.payload.status == "denied"]
        assert veto_results and veto_results[-1].payload.result_ui_view["permission"] == "hook_veto"
    finally:
        reset_hook_bus()


def test_provider_adapter_retry_cancel_and_workbench_diagnostics(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    req = httpx.Request("POST", "https://example.invalid/chat/completions")
    r429 = httpx.HTTPStatusError("rate limit", request=req, response=httpx.Response(429, request=req))
    r401 = httpx.HTTPStatusError("unauthorized", request=req, response=httpx.Response(401, request=req))
    wrapped = RuntimeError("wrapped")
    wrapped.__cause__ = r429
    assert is_retryable_error(r429) is True
    assert is_retryable_error(wrapped) is True
    assert is_retryable_error(r401) is False
    assert is_retryable_error(httpx.ConnectError("down")) is True

    # 重试后成功并记录 diagnostics
    attempts = 0
    diag: dict[str, Any] = {}

    def flaky(attempt_diag: dict[str, Any]) -> dict[str, Any]:
        nonlocal attempts
        attempts += 1
        attempt_diag["request_sent"] = True
        if attempts == 1:
            raise r429
        return {"choices": [{"message": {"role": "assistant", "content": "ok"}}], "response_model": "m-live"}

    res = call_with_resilience(flaky, retry_max=2, base_ms=1, model_name="m-test", provider_name="p", diagnostics=diag)
    assert res["choices"][0]["message"]["content"] == "ok"
    assert [a["outcome"] for a in diag["attempts"]] == ["error", "completed"]
    assert diag["attempts"][0]["http_status"] == 429

    # WorkbenchChatRegistry 支持 diagnostics + cancel_reason 预取消短路
    baseline = tmp_path / "baseline.toml"
    baseline.write_text(
        'model = "gpt-5.2"\nbase_url = "https://example.invalid/v1"\napi_key = "sk-test"\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENBIMAGENT_LLM_BASELINE", str(baseline))
    monkeypatch.setenv("OPENBIMAGENT_CUSTOM_PROVIDERS", str(tmp_path / "custom.json"))
    cancel = threading.Event()
    cancel.set()
    wb_diag: dict[str, Any] = {}
    out = WorkbenchChatRegistry().chat(
        "planner",
        [{"role": "user", "content": "hi"}],
        cancel_event=cancel,
        cancel_reason="user_stop",
        diagnostics=wb_diag,
    )
    assert out["aborted"] is True
    assert out["cancel_reason"] == "user_stop"
    assert wb_diag["cancel_before_model"] == "gpt-5.2"
