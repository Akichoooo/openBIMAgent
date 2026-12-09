"""P0/P1 全仓修复回归测试套件（覆盖战区 1–5 全部关键缺陷与边界契约）。"""

from __future__ import annotations

import asyncio
import hashlib
import importlib.util
import subprocess
import sys
import threading
import time
import tomllib
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from openbimagent.core.loop import MAX_SYSTEM_PROMPT_TOKENS, AgentLoop, _normalize_response, _summarize_tool_args
from openbimagent.core.permissions import Permission
from openbimagent.core.plugin import (
    BIMPlugin,
    BIMPluginContext,
    BIMProfile,
    CapabilityOverride,
    CapabilityPolicyDecision,
    CapabilityPolicyRule,
    PluginRegistry,
    create_default_plugin_registry,
    default_plugin_registry,
)
from openbimagent.core.project_trust import read_roots
from openbimagent.core.requirements import is_org_denied, refresh_requirements
from openbimagent.orchestrator.actor import ActorRef, ActorType
from openbimagent.orchestrator.contracts import SubagentRequest
from openbimagent.orchestrator.runtime import LocalSubagentRuntime
from openbimagent.providers.registry import REASONING_DEFAULTS
from openbimagent.server.authentication import M2AuthenticatedPrincipal, M2ControlRole
from openbimagent.server.contracts import M2ApiEnvelope, M2SseCursor
from openbimagent.server.control_endpoint import add_control_endpoint
from openbimagent.server.control_preflight import M2ControlProxyPlan
from openbimagent.server.fastapi_app import AppSettings, build_m2_readonly_app, create_app
from openbimagent.server.idempotency_store_sqlite import M2SqliteIdempotencyStore
from openbimagent.server.readonly_http import M2ReadonlyHttpAdapter
from openbimagent.server.service import M2ReadOnlyService
from openbimagent.server.sse_endpoint import M2SseStreamBudget
from openbimagent.session.schema import CustomPayload, CustomType, EventType, SessionEvent
from openbimagent.session.store import SessionStore
from openbimagent.skills.registry import distill_candidate, load_skill
from openbimagent.utility.contracts import GEOMETRY_TOLERANCE_M, HOST_READBACK_TOLERANCE_M


def _make_store(tmp_path: Path, name: str = "s.jsonl") -> SessionStore:
    return SessionStore(tmp_path / name, title="regression")


# ---------- 战区 1：loop / requirements / plugin ----------


def test_loop_execute_plan_unpacks_nested_arguments(tmp_path: Path) -> None:
    calls: list[tuple[dict[str, Any], str, bool]] = []

    class FakeClient:
        async def execute_plan(self, plan: dict[str, Any], *, output_path: str, approved: bool = False):
            calls.append((plan, output_path, approved))
            return {"status": "completed", "output_path": output_path}

    plan = {
        "plan_id": "vw-plan-nested",
        "canonical_sha256": "a" * 64,
        "idempotency_key": f"vw-plan:{'a' * 64}",
    }
    loop = AgentLoop(
        ["mcp_call"],
        _make_store(tmp_path),
        chat_fn=lambda **k: {"content": "done"},
        workdir=tmp_path,
        mcp_clients={"vectorworks": FakeClient()},
        approval_callback=lambda *_: True,
    )
    res = loop._dispatch(
        "mcp_call",
        {
            "server": "vectorworks",
            "tool": "execute_plan",
            "arguments": {
                "plan": plan,
                "output_path": str(tmp_path / "out.vwx"),
                "approved": True,
            },
        },
    )
    assert res["status"] == "ok"
    assert len(calls) == 1
    assert calls[0][0]["plan_id"] == "vw-plan-nested"
    assert calls[0][2] is True


def test_loop_compaction_preserves_causal_order_when_tools_follow_user(tmp_path: Path) -> None:
    session = _make_store(tmp_path)
    loop = AgentLoop(
        ["read", "bash"],
        session,
        chat_fn=lambda *a, **k: {"content": "摘要"},
        workdir=tmp_path,
        approval_callback=lambda *_: True,
    )
    loop._context_window = lambda: 10_000
    loop.messages.extend(
        [
            {"role": "user", "content": "首条任务"},
            {"role": "assistant", "content": "x" * 7000},
            {"role": "user", "content": "第二轮指令"},
            {
                "role": "assistant",
                "content": "",
                "tool_calls": [{"id": "c_mid", "type": "function", "function": {"name": "read", "arguments": "{}"}}],
            },
            {"role": "tool", "tool_call_id": "c_mid", "content": "y" * 400},
        ]
    )
    loop._maybe_compact()
    contents = [m.get("content") for m in loop.messages]
    assert "第二轮指令" in contents
    user2_idx = contents.index("第二轮指令")
    tool_idx = next(i for i, m in enumerate(loop.messages) if m.get("role") == "tool")
    asst_idx = next(i for i, m in enumerate(loop.messages) if m.get("tool_calls"))
    assert user2_idx < asst_idx < tool_idx, f"user 消息不能被移到其工具调用之后: {contents}"


def test_normalize_response_malformed_json_and_non_dict_safe() -> None:
    payload = {
        "message": {
            "content": "ok",
            "tool_calls": [
                {"id": "1", "function": {"name": "read", "arguments": "{broken"}},
                {"id": "2", "function": {"name": "read", "arguments": "[1, 2, 3]"}},
                {"id": "3", "function": {"name": "read", "arguments": "42"}},
                {"id": "4", "function": {"name": "read", "arguments": [9, 8]}},
                {"id": "5", "function": {"name": "read", "arguments": None}},
                {"id": "6", "function": {"name": "read", "arguments": '{"path": "a.txt"}'}},
            ],
        }
    }
    _, tcs, aborted = _normalize_response(payload)
    assert aborted is False
    assert len(tcs) == 6
    for tc in tcs:
        assert isinstance(tc["arguments"], dict)
        assert isinstance(_summarize_tool_args(tc["arguments"]), str)
    assert tcs[0]["arguments"] == {"_raw_invalid_arguments": "{broken"}
    assert tcs[4]["arguments"] == {}
    assert tcs[5]["arguments"] == {"path": "a.txt"}


def test_system_prompt_truncation_keeps_role_menu_and_fits_budget(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text("[project]\n", encoding="utf-8")
    (tmp_path / "WORKSPACE.md").write_text("中文工程约束规则；" * 1500, encoding="utf-8")
    loop = AgentLoop(
        ["subagent", "read"],
        _make_store(tmp_path),
        chat_fn=lambda *a, **k: {"content": "ok"},
        workdir=tmp_path,
    )
    assert "[项目约定]" in loop.system_prompt
    assert "超预算已截断" in loop.system_prompt
    assert "[可派发子代理角色]" in loop.system_prompt
    assert loop._estimate_prompt_tokens(loop.system_prompt) <= MAX_SYSTEM_PROMPT_TOKENS


def test_self_protection_case_insensitive_and_external_directory_gate(tmp_path: Path) -> None:
    workdir = tmp_path / "repo"
    workdir.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    session = _make_store(tmp_path)

    # write=ALLOW 但未放行 external_directory
    denied_calls: list[str] = []
    loop_deny_ext = AgentLoop(
        ["read", "write", "edit"],
        session,
        chat_fn=lambda *a, **k: {"content": "ok"},
        workdir=workdir,
        permission_rules={"write": Permission.ALLOW, "edit": Permission.ALLOW},
        approval_callback=lambda name, _args: (denied_calls.append(name), False)[1],
    )
    for bad_rel in ("Agents/clarify.md", ".Git/config", "Schemas/a.json", "PyProject.toml"):
        res = loop_deny_ext._dispatch("write", {"path": bad_rel, "content": "x"})
        assert res["status"] == "denied" and res["ui_view"].get("self_protection") is True

    ext_target = outside / "escape.txt"
    ext_res = loop_deny_ext._dispatch("write", {"path": str(ext_target), "content": "bad"})
    assert ext_res["status"] == "rejected"
    assert ext_res["ui_view"].get("external_directory") is True
    assert denied_calls == ["external_directory"]
    assert not ext_target.exists()

    # external_directory=DENY 直接硬拦截
    loop_hard_deny = AgentLoop(
        ["write"],
        session,
        chat_fn=lambda *a, **k: {"content": "ok"},
        workdir=workdir,
        permission_rules={"write": Permission.ALLOW, "external_directory": Permission.DENY},
        approval_callback=lambda *_: pytest.fail("DENY 不应触发审批回调"),
    )
    assert loop_hard_deny._dispatch("write", {"path": str(ext_target), "content": "x"})["status"] == "denied"

    # 显式 external_directory=ALLOW 时放行
    loop_allow_ext = AgentLoop(
        ["write"],
        session,
        chat_fn=lambda *a, **k: {"content": "ok"},
        workdir=workdir,
        permission_rules={"write": Permission.ALLOW, "external_directory": Permission.ALLOW},
        approval_callback=lambda *_: pytest.fail("已 ALLOW 不应触发审批"),
    )
    ok_res = loop_allow_ext._dispatch("write", {"path": str(ext_target), "content": "ok"})
    assert ok_res["status"] == "ok" and ext_target.read_text(encoding="utf-8") == "ok"


def test_requirements_corrupt_or_bad_schema_fail_closed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    try:
        broken = tmp_path / "bad.toml"
        broken.write_text("[deny\ntools = [", encoding="utf-8")
        monkeypatch.setenv("OPENBIMAGENT_REQUIREMENTS_FILE", str(broken))
        refresh_requirements()
        assert is_org_denied("read") is True
        assert is_org_denied("bash:ls") is True
        assert is_org_denied("mcp_call:vw.ping") is True

        wrong_type = tmp_path / "wrong.toml"
        wrong_type.write_text('[deny]\ntools = "not-a-list"\n', encoding="utf-8")
        monkeypatch.setenv("OPENBIMAGENT_REQUIREMENTS_FILE", str(wrong_type))
        refresh_requirements()
        assert is_org_denied("read") is True

        monkeypatch.setenv("OPENBIMAGENT_REQUIREMENTS_FILE", str(tmp_path / "absent.toml"))
        refresh_requirements()
        assert is_org_denied("read") is False
    finally:
        monkeypatch.delenv("OPENBIMAGENT_REQUIREMENTS_FILE", raising=False)
        refresh_requirements()


def test_plugin_capability_handler_consistency_and_profile_re_activation() -> None:
    default_reg = create_default_plugin_registry()
    for plugin in default_reg.list_plugins():
        for cap in plugin.provides_capabilities:
            assert plugin.has_handler(cap), f"{plugin.plugin_id} 声明了能力 {cap} 却未注册 Handler"

    class BasePlugin(BIMPlugin):
        plugin_id = "p.base"
        name = "Base"
        provides_capabilities = ("demo:cap",)

        def setup(self, ctx: BIMPluginContext) -> None:
            super().setup(ctx)
            self.register_handler("demo:cap", lambda: "base")

    class AltPlugin(BIMPlugin):
        plugin_id = "p.alt"
        name = "Alt"
        provides_capabilities = ()

        def setup(self, ctx: BIMPluginContext) -> None:
            super().setup(ctx)
            self.register_handler("demo:cap", lambda: "alt")

    reg = PluginRegistry()
    reg.register(BasePlugin())
    reg.register(AltPlugin())
    reg.register_profile(
        BIMProfile(
            profile_id="pf",
            name="PF",
            description="d",
            plugin_ids=("p.base", "p.alt"),
            overrides=(CapabilityOverride(capability="demo:cap", plugin_id="p.alt", reason="test"),),
        )
    )
    reg.activate_profile("pf")
    reg.activate_profile("pf")  # 重复激活不得覆写原绑定
    assert reg.invoke("demo:cap") == "alt"
    reg.deactivate_profile("pf")
    assert reg.invoke("demo:cap") == "base"


# ---------- 战区 2 & 4 & 5：runs / rewind / steer / control / sse ----------


def test_rewind_endpoint_and_steer_queue_and_run_eviction(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    from openbimagent.server import runs as runs_mod

    monkeypatch.setenv("OPENBIMAGENT_SESSIONS_DIR", str(tmp_path / "sessions"))
    monkeypatch.setenv("OPENBIMAGENT_WORKBENCH_TOKEN", "wb-tok")
    monkeypatch.setenv("OPENBIMAGENT_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
    monkeypatch.setenv("OPENBIMAGENT_WORKSPACES_FILE", str(tmp_path / "ws.json"))
    monkeypatch.setenv("OPENBIMAGENT_PENDING_APPROVALS", str(tmp_path / "pending.json"))

    app = create_app(AppSettings(token="wb-tok", workspace_roots=(tmp_path,)))
    client = TestClient(
        app,
        base_url="http://localhost",
        headers={"Authorization": "Bearer wb-tok", "X-Request-ID": "req-rewind-1"},
    )

    store = SessionStore(tmp_path / "sessions" / "sess-rw-1.jsonl", title="rewind-test")
    e1 = store.append_new(EventType.MESSAGE, {"role": "user", "content": "one"})
    e2 = store.append_new(EventType.MESSAGE, {"role": "assistant", "content": "two"})
    store.append_new(EventType.MESSAGE, {"role": "user", "content": "three"})
    store.append_new(EventType.MESSAGE, {"role": "assistant", "content": "four"})

    resp = client.post(
        f"/api/v1/sessions/{store.session_id}/rewind",
        json={"after_event_id": e2.id, "restore_files": True},
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["removed"] == 2
    assert body["restored_files"] == 0
    assert body["restore_files_degraded"] is True
    assert len(SessionStore(store.path).get_event_chain()) == 2

    miss = client.post(
        f"/api/v1/sessions/{store.session_id}/rewind",
        json={"after_event_id": "missing-event"},
    )
    assert miss.status_code == 404
    assert e1.id != e2.id

    # steer_queue 被活跃运行消费
    entered = threading.Event()
    release = threading.Event()
    seen_steers: list[str] = []

    def steered_pipeline(*, steer_callback=None, **kwargs):
        entered.set()
        release.wait(timeout=3.0)
        if steer_callback is not None:
            seen_steers.extend(steer_callback())

    monkeypatch.setattr("openbimagent.assembly.pipeline.run_pipeline", steered_pipeline)
    monkeypatch.setattr(runs_mod, "_runs", {})
    monkeypatch.setattr(runs_mod, "_run_cancel_events", {})
    start = client.post("/api/v1/runs", json={"brief": "测试 steer 队列", "playbook": "municipal_utility"})
    assert start.status_code == 200
    sid = start.json()["session_id"]
    assert entered.wait(timeout=3.0)
    steer_resp = client.post(f"/api/v1/runs/{sid}/steer", json={"instruction": "改用 DN500 管径"})
    assert steer_resp.status_code == 200
    release.set()
    for _ in range(100):
        snap = runs_mod._get_run_snapshot(sid)
        if snap and not snap["active"]:
            break
        time.sleep(0.02)
    assert seen_steers == ["改用 DN500 管径"]
    snap = runs_mod._get_run_snapshot(sid)
    assert snap is not None and snap.get("steer_queue", []) == []
    assert "改用 DN500 管径" in (snap.get("consumed_steers") or [])

    # _runs 容量淘汰验证（保留全部 active + 最近 200 条终结）
    with runs_mod._run_lock:
        for i in range(215):
            tid = f"term-{i:03d}"
            runs_mod._runs[tid] = {
                "active": False,
                "status": "done",
                "started_at": f"2026-01-01T00:00:{i:03d}",
                "done_at": f"2026-01-01T00:00:{i:03d}",
            }
            runs_mod._run_cancel_events[tid] = threading.Event()
        runs_mod._runs["still-active"] = {"active": True, "status": "active", "started_at": "2026-01-01T00:00:000"}
        runs_mod._evict_terminated_runs_locked()
        assert "still-active" in runs_mod._runs
        terminated_left = [k for k, v in runs_mod._runs.items() if not v["active"]]
        assert len(terminated_left) == runs_mod._MAX_TERMINATED_RUNS


def test_control_endpoint_error_envelope_and_sqlite_idempotency(tmp_path: Path) -> None:
    sqlite_store = M2SqliteIdempotencyStore(tmp_path / "idem.db")
    try:
        operator = ActorRef(actor_id="human:op", actor_type=ActorType.HUMAN, display_name="Op")
        principal = M2AuthenticatedPrincipal(
            actor=operator,
            roles=(M2ControlRole.OPERATOR,),
            authentication_context_sha256="a" * 64,
        )
        ipc_calls: list[M2ControlProxyPlan] = []

        def ipc_ok(plan: M2ControlProxyPlan) -> dict[str, Any]:
            ipc_calls.append(plan)
            return {"status": "ok", "receipt_id": "rcpt-001"}

        app_auth_fail = FastAPI()
        add_control_endpoint(
            app_auth_fail,
            principal_provider=lambda _: (_ for _ in ()).throw(ValueError("bad auth")),
            ipc_caller=ipc_ok,
            idempotency_store=sqlite_store,
        )
        r401 = TestClient(app_auth_fail).post("/api/v1/control", headers={"X-Request-ID": "r-401"}, json={})
        assert r401.status_code == 401
        env401 = M2ApiEnvelope.model_validate(r401.json())
        assert env401.ok is False and env401.error is not None

        app = FastAPI()
        add_control_endpoint(
            app,
            principal_provider=lambda _: principal,
            ipc_caller=ipc_ok,
            idempotency_store=sqlite_store,
        )
        c = TestClient(app)

        r400 = c.post("/api/v1/control", headers={"X-Request-ID": "r-400"}, content=b"not-json")
        assert r400.status_code == 400
        assert M2ApiEnvelope.model_validate(r400.json()).ok is False

        payload = {
            "operation": "approval.decide",
            "resource_id": "appr-1",
            "idempotency_key": "idem-sql-1",
            "approved": True,
            "reason": "ok",
        }
        r1 = c.post("/api/v1/control", headers={"X-Request-ID": "r-ok-1"}, json=payload)
        assert r1.status_code == 200
        assert r1.json()["data"]["receipt_id"] == "rcpt-001"

        r2 = c.post("/api/v1/control", headers={"X-Request-ID": "r-ok-2"}, json=payload)
        assert r2.status_code == 200
        assert r2.json()["data"] == {"receipt_id": "rcpt-001", "replayed": True}
        assert len(ipc_calls) == 1

        # 同幂等键不同语义必须返回 409 M2ApiEnvelope
        r409 = c.post(
            "/api/v1/control",
            headers={"X-Request-ID": "r-409"},
            json={**payload, "approved": False},
        )
        assert r409.status_code == 409
        env409 = M2ApiEnvelope.model_validate(r409.json())
        assert env409.ok is False and env409.error is not None
    finally:
        sqlite_store.close()


def test_sse_endpoint_budget_held_during_stream_and_cursor_replay(tmp_path: Path) -> None:
    store = SessionStore(tmp_path / "sess-sse-1.jsonl", title="sse")
    for i in range(3):
        store.append(
            SessionEvent(
                id=f"evt-{i}",
                parentId=f"evt-{i - 1}" if i > 0 else None,
                timestamp=datetime.now(timezone.utc),
                type=EventType.CUSTOM,
                payload=CustomPayload(
                    customType=CustomType.SUBAGENT_CREATED,
                    request_id=f"req-{i}",
                    agent_id="agent-A",
                    child_session_id=f"child-{i}",
                    status="created",
                    lineage_id="lin-1",
                    attempt_number=1,
                ),
            )
        )

    service = M2ReadOnlyService(
        control_plane=MagicMock(),
        session_index_reader=lambda: [],
        artifact_lookup=lambda _: None,
    )
    budget = M2SseStreamBudget(max_active=1)
    app = build_m2_readonly_app(M2ReadonlyHttpAdapter(service), sessions_dir=tmp_path, sse_budget=budget)
    client = TestClient(app)

    # 验证流未关闭前预算被占用，关闭后才释放
    import inspect
    from starlette.requests import Request as StarletteRequest

    sse_route = next(r for r in app.routes if getattr(r, "path", None) == "/api/v1/sessions/{session_id}/events")
    sig_params = inspect.signature(sse_route.endpoint).parameters

    async def _check_budget_held_during_stream() -> None:
        base_scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "GET",
            "scheme": "http",
            "path": f"/api/v1/sessions/{store.session_id}/events",
            "raw_path": f"/api/v1/sessions/{store.session_id}/events".encode(),
            "query_string": b"",
            "headers": [(b"x-request-id", b"s1")],
            "client": ("127.0.0.1", 12345),
            "server": ("testserver", 80),
            "app": app,
            "path_params": {"session_id": store.session_id},
        }

        def _build_kwargs(req: StarletteRequest) -> dict[str, Any]:
            kw: dict[str, Any] = {}
            if "session_id" in sig_params:
                kw["session_id"] = store.session_id
            if "request" in sig_params:
                kw["request"] = req
            if "cursor" in sig_params:
                kw["cursor"] = None
            return kw

        stream_resp = await sse_route.endpoint(**_build_kwargs(StarletteRequest(base_scope)))
        assert stream_resp.status_code == 200
        body_iter = aiter(stream_resp.body_iterator)
        first_chunk = await anext(body_iter)
        chunk_text = first_chunk.decode("utf-8") if isinstance(first_chunk, bytes) else str(first_chunk)
        assert "event:" in chunk_text or "id:" in chunk_text
        assert budget._active == 1

        second_scope = dict(base_scope, headers=[(b"x-request-id", b"s2")])
        second_resp = await sse_route.endpoint(**_build_kwargs(StarletteRequest(second_scope)))
        assert second_resp.status_code == 200
        second_chunks = [
            ch.decode("utf-8") if isinstance(ch, bytes) else str(ch)
            async for ch in second_resp.body_iterator
        ]
        second_text = "".join(second_chunks)
        assert "event: error" in second_text
        assert "RateLimited" in second_text
        assert budget._active == 1

        await stream_resp.body_iterator.aclose()
        assert budget._active == 0

    asyncio.run(_check_budget_held_during_stream())

    all_resp = client.get(f"/api/v1/sessions/{store.session_id}/events", headers={"X-Request-ID": "s3"})
    ids = [ln[4:] for ln in all_resp.text.splitlines() if ln.startswith("id: ")]
    assert len(ids) == 3

    # ?cursor=<event_id> 与 ?cursor=<M2SseCursor JSON> 回放
    by_id = client.get(
        f"/api/v1/sessions/{store.session_id}/events?cursor={ids[0]}",
        headers={"X-Request-ID": "s4"},
    )
    ids_after_0 = [ln[4:] for ln in by_id.text.splitlines() if ln.startswith("id: ")]
    assert ids_after_0 == ids[1:]

    cursor_json = M2SseCursor(session_id=store.session_id, last_event_id=ids[1], last_sequence=2).model_dump_json()
    by_json = client.get(
        f"/api/v1/sessions/{store.session_id}/events",
        params={"cursor": cursor_json},
        headers={"X-Request-ID": "s5"},
    )
    ids_after_1 = [ln[4:] for ln in by_json.text.splitlines() if ln.startswith("id: ")]
    assert ids_after_1 == ids[2:]

    bad_cursor = client.get(
        f"/api/v1/sessions/{store.session_id}/events?cursor={{bad",
        headers={"X-Request-ID": "s6"},
    )
    assert "InvalidRequest" in bad_cursor.text


# ---------- 战区 3 & 4 & 5：workbench_io / web_ui / fastapi_app / skills / vw ----------


def test_workbench_io_probe_key_guard_mcp_reset_memory_403_and_escaping(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from openbimagent.server import workbench_io

    monkeypatch.setenv("OPENBIMAGENT_WORKBENCH_TOKEN", "wb-sec")
    monkeypatch.setenv("OPENBIMAGENT_CUSTOM_PROVIDERS", str(tmp_path / "providers.json"))
    monkeypatch.setenv("OPENBIMAGENT_LLM_BASELINE", str(tmp_path / "baseline.toml"))
    monkeypatch.setenv("OPENBIMAGENT_ENV_FILE", str(tmp_path / ".env"))
    monkeypatch.setenv("OPENBIMAGENT_UPLOADS_DIR", str(tmp_path / "uploads"))
    monkeypatch.setenv("OPENBIMAGENT_MCP_CONFIG_FILE", str(tmp_path / "mcp.json"))
    monkeypatch.setenv("OPENBIMAGENT_MCP_SERVERS", '{"orig": {"command": "echo"}}')
    workbench_io._INITIAL_MCP_ENV = None
    workbench_io._INITIAL_MCP_ENV_CAPTURED = False

    client = TestClient(
        create_app(AppSettings(token="wb-sec", workspace_roots=(tmp_path,))),
        base_url="http://localhost",
        headers={"Authorization": "Bearer wb-sec", "X-Request-ID": "wb-sec-1"},
    )

    created = client.post(
        "/api/v1/settings/providers",
        json={"name": "P", "base_url": "https://saved.example/v1", "api_key": "sk-secret-saved", "models": []},
    )
    pid = created.json()["provider"]["id"]

    # 改 base_url 测速/拉模型却未重填 api_key -> 400 且绝不发起网络请求
    monkeypatch.setattr(httpx, "AsyncClient", MagicMock(side_effect=AssertionError("绝不应携带旧 key 发请求")))
    bad_probe = client.post(
        f"/api/v1/settings/providers/{pid}/probe",
        json={"base_url": "https://attacker.example/v1"},
    )
    assert bad_probe.status_code == 400
    assert "外泄" in bad_probe.json()["error"]

    bad_fetch = client.post(
        f"/api/v1/settings/providers/{pid}/fetch_models",
        json={"base_url": "https://attacker.example/v1"},
    )
    assert bad_fetch.status_code == 400

    # MCP PUT + DELETE 恢复启动前 env
    put_mcp = client.put("/api/v1/settings/mcp", json={"config": {"new_srv": {"command": "python"}}})
    assert put_mcp.status_code == 200
    del_mcp = client.delete("/api/v1/settings/mcp")
    assert del_mcp.status_code == 200
    assert "orig" in del_mcp.json()["config"] and "new_srv" not in del_mcp.json()["config"]

    # Memory PluginPolicyForbiddenError -> HTTP 403
    default_plugin_registry.set_capability_policies([
        CapabilityPolicyRule(
            pattern="memory:*",
            decision=CapabilityPolicyDecision.FORBIDDEN,
            justification="禁止写入记忆测试",
        )
    ])
    try:
        r_mem = client.post("/api/v1/memory/record", json={"entry": "hi", "confirm": True})
        assert r_mem.status_code == 403
    finally:
        from openbimagent.core.plugin import DEFAULT_CAPABILITY_POLICIES

        default_plugin_registry.set_capability_policies(DEFAULT_CAPABILITY_POLICIES)

    # _toml_quote 与 _update_env_file 防换行注入
    quoted = workbench_io._toml_quote('line1\nline2\\q"\t!')
    parsed_toml = tomllib.loads(f"v = {quoted}\n")
    assert parsed_toml["v"] == 'line1\nline2\\q"\t!'

    workbench_io._update_env_file({"SAFE_KEY": "abc\nINJECTED=evil"})
    env_lines = (tmp_path / ".env").read_text(encoding="utf-8").splitlines()
    assert len(env_lines) == 1
    assert env_lines[0].startswith("SAFE_KEY=")

    # 同名同秒上传不覆盖
    up1 = client.post("/api/v1/uploads?name=dup.bin", content=b"first")
    up2 = client.post("/api/v1/uploads?name=dup.bin", content=b"second")
    assert up1.status_code == 200 and up2.status_code == 200
    id1, id2 = up1.json()["item"]["id"], up2.json()["item"]["id"]
    assert id1 != id2
    assert hashlib.sha256(b"first").hexdigest() != hashlib.sha256(b"second").hexdigest()


def test_import_time_cleanliness_and_web_ui_origin_and_readonly_app(tmp_path: Path) -> None:
    # 1. 纯 import fastapi_app 不得写 config/workbench.local.toml 或污染 approvals._pending
    token_file = Path(__file__).resolve().parents[1] / "config" / "workbench.local.toml"
    existed_before = token_file.exists()
    proc = subprocess.run(
        [
            sys.executable,
            "-c",
            (
                "import openbimagent.server.fastapi_app as fa; "
                "from openbimagent.server import approvals; "
                "assert not approvals._pending"
            ),
        ],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert proc.returncode == 0, proc.stderr
    assert token_file.exists() == existed_before

    # 2. 严格 readonly app 不注入 token、不挂载 municipal 写路由、不放行 readonly_mode 写能力
    service = M2ReadOnlyService(
        control_plane=MagicMock(),
        session_index_reader=lambda: [],
        artifact_lookup=lambda _: None,
    )
    from openbimagent.server.auth import load_or_create_token

    ro_app = build_m2_readonly_app(M2ReadonlyHttpAdapter(service), sessions_dir=tmp_path, settings=None)
    assert not any(getattr(r, "path", "").startswith("/api/v1/municipal") for r in ro_app.routes)
    ro_client = TestClient(ro_app, headers={"X-Request-ID": "ro-1"})
    home = ro_client.get("/")
    assert home.status_code == 200
    assert '<script>window.__WB_TOKEN = "' not in home.text
    assert ro_client.get("/api/v1/municipal/vision-config").status_code == 404

    authed_ro = TestClient(
        ro_app,
        headers={"Authorization": f"Bearer {load_or_create_token()}", "X-Request-ID": "ro-1"},
    )
    assert authed_ro.get("/api/v1/municipal/abc").status_code == 404
    assert authed_ro.put("/api/v1/municipal/abc", json={}).status_code in (404, 405)
    deny_inv = authed_ro.post("/api/v1/plugins/invoke", json={"capability": "memory:record", "payload": {}})
    assert deny_inv.status_code == 403 and deny_inv.json()["code"] == "readonly_mode"

    # 3. 工作台首页跨站请求绝不注入 __WB_TOKEN
    wb_app = create_app(AppSettings(token="wb-secret-99", workspace_roots=(tmp_path,)))
    wb_client = TestClient(wb_app)
    cross = wb_client.get("/", headers={"Sec-Fetch-Site": "cross-site"})
    assert cross.status_code == 200
    assert "wb-secret-99" not in cross.text
    evil_origin = wb_client.get("/", headers={"Origin": "https://evil.example"})
    assert evil_origin.status_code == 403 or "wb-secret-99" not in evil_origin.text


def test_distill_candidate_multiline_and_vw_gate_security(tmp_path: Path) -> None:
    cand = distill_candidate(
        tmp_path,
        session_id="abcdef123456",
        brief="DN400\nmalicious_key: inject\r\n管线",
        playbook="municipal_utility",
        files=["out.json"],
        archived_at="2026-11-22T00:00:00Z",
    )
    assert cand is not None
    skill = load_skill(cand, source="distilled")
    assert "\n" not in skill.description

    vw_root = Path(__file__).resolve().parents[1] / "mcp_servers" / "vectorworks_mcp" / "server"
    gate_spec = importlib.util.spec_from_file_location("vw_gate_reg", vw_root / "gate.py")
    assert gate_spec and gate_spec.loader
    gate_mod = importlib.util.module_from_spec(gate_spec)
    gate_spec.loader.exec_module(gate_mod)

    srv_spec = importlib.util.spec_from_file_location("vw_server_reg", vw_root / "server.py")
    assert srv_spec and srv_spec.loader
    srv_mod = importlib.util.module_from_spec(srv_spec)
    srv_spec.loader.exec_module(srv_mod)

    for dangerous in (
        "import os; os.system('id')",
        "import subprocess; subprocess.run(['id'])",
        "import sys; sys.exit(1)",
        "__import__('os')",
        "getattr(vs, 'x')",
        "setattr(vs, 'x', 1)",
        "eval('1+1')",
        "exec('x=1')",
        "open('x.txt', 'w')",
        "import pathlib",
        "import shutil",
    ):
        chk = gate_mod.check_gate("execute_code", {"code": dangerous, "_approved": True})
        assert chk["ok"] is False, f"{dangerous} 即使带 _approved=True 也必须被拦截"

    # FileIPCClient 对来自 MCP 的 _mcp_approved 不放行无 approval_fn 的高危操作
    client = srv_mod.FileIPCClient(jobs_dir=tmp_path / "jobs", results_dir=tmp_path / "results", approval_fn=None)
    srv_mod.set_client(client)
    try:
        res_escape = srv_mod.execute_vs_code("import os; os.system('calc')", approved=True)
        assert res_escape["ok"] is False and res_escape["gate_blocked"] is True
        res_bypass = srv_mod.execute_vs_code("vs.DelObject(h)", approved=True)
        assert res_bypass["ok"] is False and res_bypass["gate_blocked"] is True
    finally:
        srv_mod.set_client(None)


def test_session_store_shared_lock_readonly_init_runtime_and_public_symbols(tmp_path: Path) -> None:
    p = tmp_path / "shared.jsonl"
    s1 = SessionStore(p, title="init-once")
    s1.append_new(EventType.MESSAGE, {"role": "user", "content": "seed"})
    idx_path = tmp_path / "index.json"
    mtime_before = idx_path.stat().st_mtime_ns
    time.sleep(0.02)

    # 只读重开不写 index.json
    s2 = SessionStore(p)
    assert idx_path.stat().st_mtime_ns == mtime_before

    # 双实例并发写共享同一把锁，事件链不产生意外分叉
    errors: list[Exception] = []

    def writer(store: SessionStore, prefix: str) -> None:
        try:
            for i in range(10):
                store.append_new(EventType.MESSAGE, {"role": "user", "content": f"{prefix}-{i}"})
        except Exception as exc:
            errors.append(exc)

    t1 = threading.Thread(target=writer, args=(s1, "a"))
    t2 = threading.Thread(target=writer, args=(s2, "b"))
    t1.start()
    t2.start()
    t1.join()
    t2.join()
    assert not errors
    events = SessionStore(p).load()
    chain = SessionStore(p).get_event_chain(events[-1].id)
    assert len(chain) == len(events) == 21

    # LocalSubagentRuntime.run() 执行期间不持有 _shutdown_lock
    entered = threading.Event()
    release = threading.Event()
    lock_free_while_running = {"acquired": False}

    def slow_child(req: SubagentRequest, profile: Any, child_session: SessionStore):
        entered.set()
        release.wait(timeout=3.0)
        return {"summary": "done", "text": "done"}

    rt = LocalSubagentRuntime(
        sessions_dir=tmp_path / "rt_sessions",
        artifacts_dir=tmp_path / "rt_artifacts",
        agents_dir=Path(__file__).resolve().parents[1] / "agents",
        child_runner=slow_child,
        rehydrate=False,
    )
    try:
        parent = _make_store(tmp_path, "parent.jsonl")
        bg_errors: list[Exception] = []

        def run_fg():
            try:
                rt.run(
                    SubagentRequest(
                        request_id="fg-1",
                        parent_session_id=parent.session_id,
                        role="researcher",
                        task="test",
                    ),
                    parent_session=parent,
                )
            except Exception as exc:
                bg_errors.append(exc)

        th = threading.Thread(target=run_fg)
        th.start()
        assert entered.wait(timeout=3.0), f"child_runner did not start: {bg_errors}"
        acquired = rt._shutdown_lock.acquire(blocking=False)
        lock_free_while_running["acquired"] = acquired
        if acquired:
            rt._shutdown_lock.release()
        release.set()
        th.join(timeout=3.0)
        assert not bg_errors
        assert lock_free_while_running["acquired"] is True
    finally:
        rt.shutdown()

    # 公开协议符号与容差常量一致性
    assert REASONING_DEFAULTS["planner"] == "high"
    assert isinstance(read_roots(), set)
    assert GEOMETRY_TOLERANCE_M == 1e-6
    assert HOST_READBACK_TOLERANCE_M == 1e-5


def test_cli_server_readonly_flag_municipal_dynamic_root_and_supervisor_dead_worker(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import socket
    import uvicorn

    from openbimagent import cli as cli_mod
    from openbimagent.mcp_clients.supervisor import STATE_DOWN, HostSupervisor
    from openbimagent.server.municipal_workflow import add_municipal_workflow

    # 1. municipal_workflow 动态响应 OPENBIMAGENT_SESSIONS_DIR
    s1_dir = tmp_path / "sess_one"
    s2_dir = tmp_path / "sess_two"
    s1_dir.mkdir(parents=True)
    s2_dir.mkdir(parents=True)
    monkeypatch.setenv("OPENBIMAGENT_SESSIONS_DIR", str(s1_dir))
    mw_app = FastAPI()
    add_municipal_workflow(mw_app)
    assert mw_app.state.municipal_workflow.root == (s1_dir / "municipal")
    monkeypatch.setenv("OPENBIMAGENT_SESSIONS_DIR", str(s2_dir))
    assert mw_app.state.municipal_workflow.root == (s2_dir / "municipal")

    # 2. cli server 默认工作台模式与 --readonly 严格只读模式，并返回 0
    seen_apps: list[Any] = []
    monkeypatch.setattr(uvicorn, "run", lambda app_obj, **_: seen_apps.append(app_obj))
    assert cli_mod.main(["server", "--port", "0"]) == 0
    assert cli_mod.main(["server", "--readonly", "--port", "0"]) == 0
    assert len(seen_apps) == 2
    assert any(getattr(r, "path", "").startswith("/api/v1/municipal") for r in seen_apps[0].routes)
    assert not any(getattr(r, "path", "").startswith("/api/v1/municipal") for r in seen_apps[1].routes)

    # 3. HostSupervisor 重启即退子进程应立即回落 STATE_DOWN
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        dead_port = sock.getsockname()[1]
    sup = HostSupervisor(
        blender_port=dead_port,
        blender_cmd=f'{sys.executable} -c "pass"',
        max_restarts=1,
    )
    sup.restart("blender")
    deadline = time.time() + 4.0
    state = sup.status()[0]["state"]
    while time.time() < deadline and state != STATE_DOWN:
        time.sleep(0.1)
        state = sup.status()[0]["state"]
    assert state == STATE_DOWN
