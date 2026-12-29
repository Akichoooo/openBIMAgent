"""架构解耦与多态设计回归测试（Cut 1 ~ Cut 5 验收套件）。

覆盖：
1. 存储多态 LSP 契约（FileJsonKeyValueRepository / SqliteKeyValueRepository / FileJsonlEventLogRepository）；
2. MunicipalWorkflowStore 基于 SQLite 仓储后端的端到端运行；
3. AppContainer 双实例完全隔离（运行态 / 工作台状态 / 经验 / 副作用账本零串扰）；
4. GateChain 多态注册、优先级排序、异常 fail-closed 与论文消融 `without()`；
5. PolicyEngine 可组合 ActionPolicyRule 的开闭原则扩展与 fail-closed；
6. DialectRegistry 自定义方言多态分发 + RunContext Token 记账；
7. ToolHandlerRegistry 绑定 ToolGateway + Mandate 写权限收窄 + 幂等回放；
8. DomainEngineRegistry 在 MunicipalApplicationService 中的多态引擎热替换；
9. 物理拆解后原模块门面（runs / municipal_workflow / candidate）100% 向后兼容重导出。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from openbimagent.harness.gate_chain import Gate, GateChain, GateEvaluationContext
from openbimagent.harness.gates import GateReceipt, GateVerdict
from openbimagent.harness.policy import PolicyEngine
from openbimagent.harness.policy_rules import ActionPolicyRule, ActionRuleContext, ForbiddenAction
from openbimagent.harness.spec import ExecutionMandate, RunContext, RunSpec, run_context_scope
from openbimagent.harness.storage import (
    EventLogRepository,
    FileJsonKeyValueRepository,
    FileJsonlEventLogRepository,
    KeyValueRepository,
    SqliteKeyValueRepository,
)
from openbimagent.harness.tool_handlers import FunctionToolHandler, ToolHandlerContext, ToolHandlerRegistry
from openbimagent.ports.domain_engines import DomainEngineRegistry, GlobalOptimizerPort, HydraulicEnginePort
from openbimagent.providers import dialects
from openbimagent.providers.dialect_adapters import DialectAdapter, DialectChatRequest, DialectRegistry
from openbimagent.server.municipal.container import AppContainer
from openbimagent.server.municipal_workflow import MunicipalWorkflowStore


def _sample_candidate() -> dict[str, Any]:
    return {
        "system_type": "sewage",
        "nodes": [
            {"node_id": "MH-1", "node_type": "manhole", "x_m": 0.0, "y_m": 0.0, "ground_elevation_m": 10.0, "invert_anchor_m": 7.5},
            {"node_id": "MH-2", "node_type": "manhole", "x_m": 30.0, "y_m": 0.0, "ground_elevation_m": 10.0},
        ],
        "segments": [
            {
                "segment_id": "SEG-1",
                "start_node_id": "MH-1",
                "end_node_id": "MH-2",
                "diameter_mm": 300,
                "inner_diameter_mm": 300,
                "outer_diameter_mm": 360,
                "design_slope": 0.005,
                "surface_context": "driveway",
                "material": "concrete",
            }
        ],
    }


def _passing_validator(candidate: dict[str, Any], _ctx: dict[str, Any] | None) -> dict[str, Any]:
    return {
        "executable": True,
        "issues": [],
        "rule_context": {"version": "test-1.0"},
        "rule_context_sha256": "a" * 64,
    }


# ---------- 1. 存储多态 LSP 契约测试 ----------


@pytest.mark.parametrize("backend", ["file", "sqlite"])
def test_kv_repository_lsp_contract(tmp_path: Path, backend: str) -> None:
    repo: KeyValueRepository
    if backend == "file":
        repo = FileJsonKeyValueRepository(tmp_path / "file_store")
    else:
        repo = SqliteKeyValueRepository(tmp_path / "sqlite_store.db")

    assert isinstance(repo, KeyValueRepository)
    assert repo.get("missing") is None
    assert repo.list_keys() == []

    saved = repo.put("sess-b", {"rev": 1, "nested": {"x": 10}})
    saved["nested"]["x"] = 999  # 验证返回副本不影响持久化数据
    loaded = repo.get("sess-b")
    assert loaded == {"rev": 1, "nested": {"x": 10}}

    repo.put("sess-a", {"rev": 2})
    assert repo.list_keys() == ["sess-a", "sess-b"]

    repo.put("sess-b", {"rev": 3})
    assert repo.get("sess-b") == {"rev": 3}

    assert repo.delete("sess-a") is True
    assert repo.delete("sess-a") is False
    assert repo.list_keys() == ["sess-b"]


def test_event_log_repository_contract(tmp_path: Path) -> None:
    log_repo = FileJsonlEventLogRepository(tmp_path / "events")
    assert isinstance(log_repo, EventLogRepository)
    assert log_repo.read_all("s1") == []
    log_repo.append("s1", {"seq": 1, "kind": "start"})
    log_repo.append("s1", {"seq": 2, "kind": "finish"})
    assert log_repo.read_all("s1") == [{"seq": 1, "kind": "start"}, {"seq": 2, "kind": "finish"}]


# ---------- 2. MunicipalWorkflowStore SQLite 多态后端 ----------


def test_municipal_workflow_store_works_with_sqlite_repo(tmp_path: Path) -> None:
    db_path = tmp_path / "municipal.sqlite3"
    sqlite_repo = SqliteKeyValueRepository(db_path, table="municipal_states")
    store = MunicipalWorkflowStore(
        root=tmp_path / "municipal",
        validator=_passing_validator,
        storage_repo=sqlite_repo,
    )

    state = store.save("sql-session-1", {"candidate": _sample_candidate(), "source": "correction"})
    assert state["revision"] == 1
    assert sqlite_repo.list_keys() == ["sql-session-1"]
    assert not (tmp_path / "municipal" / "sql-session-1" / "state.json").exists()

    reloaded = store.get("sql-session-1")
    assert reloaded is not None
    assert reloaded["candidate_sha256"] == state["candidate_sha256"]

    locked = store.lock(
        "sql-session-1",
        {
            "base_revision": state["revision"],
            "candidate_sha256": state["candidate_sha256"],
            "path": "/segments/0/design_slope",
            "locked": True,
        },
    )
    assert any(item["path"] == "/segments/0/design_slope" for item in locked["locks"])


# ---------- 3. AppContainer 双实例完全隔离 ----------


def test_app_container_full_isolation(tmp_path: Path) -> None:
    c_file = AppContainer.create(sessions_dir=tmp_path / "env_a", storage_backend="file")
    c_sqlite = AppContainer.create(sessions_dir=tmp_path / "env_b", storage_backend="sqlite")

    c_file.workflow_store.validator = _passing_validator
    c_sqlite.workflow_store.validator = _passing_validator

    c_file.run_registry.register("sess-1", {"session_id": "sess-1", "active": True, "status": "running"})
    c_file.workflow_store.save("sess-1", {"candidate": _sample_candidate(), "source": "correction"})
    c_file.intent_ledger.record_intent(
        effect_kind="host_export",
        session_id="sess-1",
        revision=1,
        candidate_sha256="b" * 64,
        target="vectorworks",
    )

    # 容器 B 必须完全看不到容器 A 的任何状态
    assert c_sqlite.run_registry.snapshot("sess-1") is None
    assert c_sqlite.workflow_store.get("sess-1") is None
    assert c_sqlite.intent_ledger.latest_by_id() == {}
    assert isinstance(c_file.kv_repo, FileJsonKeyValueRepository)
    assert isinstance(c_sqlite.kv_repo, SqliteKeyValueRepository)


# ---------- 4. GateChain 多态扩展、异常 fail-closed 与消融 without() ----------


def test_gate_chain_polymorphism_fail_closed_and_ablation() -> None:
    class CustomMaxSegmentsGate:
        gate_id = "custom_max_segments"
        stage = "solver"
        priority = 12

        def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
            segs = (ctx.candidate or {}).get("segments") or []
            if len(segs) > 0:
                return GateReceipt(
                    gate_id=self.gate_id,
                    stage="solver",
                    verdict=GateVerdict.BLOCK,
                    reason="自定义门禁：禁止超额管段提交",
                )
            return GateReceipt(gate_id=self.gate_id, stage="solver", verdict=GateVerdict.ALLOW, reason="ok")

    class ExplodingGate:
        gate_id = "exploding_gate"
        stage = "runtime"
        priority = 99

        def evaluate(self, _ctx: GateEvaluationContext) -> GateReceipt:
            raise RuntimeError("unexpected solver crash")

    assert isinstance(CustomMaxSegmentsGate(), Gate)

    base_chain = GateChain.default_municipal_chain()
    assert "monotonic_rollback" in base_chain.gate_ids

    # 论文消融开关：声明式移除指定门禁
    ablated = base_chain.without("monotonic_rollback", "stagnation")
    assert "monotonic_rollback" not in ablated.gate_ids
    assert "stagnation" not in ablated.gate_ids
    assert "deterministic_convergence" in ablated.gate_ids

    # 自定义插件门禁生效
    extended = GateChain([CustomMaxSegmentsGate()])
    res = extended.evaluate_all(GateEvaluationContext(candidate=_sample_candidate()))
    assert not res.passed
    assert res.blocking_receipt is not None
    assert res.blocking_receipt.gate_id == "custom_max_segments"

    # 异常门禁 fail-closed
    crash_res = GateChain([ExplodingGate()]).evaluate_all(GateEvaluationContext())
    assert not crash_res.passed
    assert crash_res.blocking_receipt is not None
    assert crash_res.blocking_receipt.verdict == GateVerdict.BLOCK
    assert "fail-closed" in crash_res.blocking_receipt.reason


# ---------- 5. PolicyEngine 可组合 ActionPolicyRule (OCP) ----------


def test_policy_engine_custom_action_rule_and_fail_closed() -> None:
    class MaintenanceWindowRule:
        rule_id = "maintenance_window"
        priority = 5

        def check(self, action: str, _ctx: ActionRuleContext) -> ForbiddenAction | None:
            if action == "export_host":
                return ForbiddenAction(action=action, reason="宿主维护窗口禁止导出", gate_id="maintenance_window")
            return None

    class CrashingPolicyRule:
        rule_id = "crashing_rule"
        priority = 1

        def check(self, action: str, _ctx: ActionRuleContext) -> ForbiddenAction | None:
            if action == "generate_candidate":
                raise ValueError("boom")
            return None

    assert isinstance(MaintenanceWindowRule(), ActionPolicyRule)
    engine = PolicyEngine().with_rule(MaintenanceWindowRule()).with_rule(CrashingPolicyRule())
    snap = engine.evaluate({"candidate": _sample_candidate(), "validation": {"executable": True, "issues": []}})

    forbidden_map = {f.action: f for f in snap.forbidden_actions}
    assert "export_host" in forbidden_map
    assert forbidden_map["export_host"].gate_id == "maintenance_window"
    assert "generate_candidate" in forbidden_map
    assert "fail-closed" in forbidden_map["generate_candidate"].reason


# ---------- 6. DialectRegistry 自定义方言多态分发 ----------


def test_dialect_registry_custom_adapter_dispatch_and_token_ledger() -> None:
    class FakeOllamaAdapter:
        dialect_id = "local-ollama-mock"

        def chat(self, req: DialectChatRequest) -> dict[str, Any]:
            return {
                "choices": [{"message": {"role": "assistant", "content": f"echo:{req.model}"}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 12, "completion_tokens": 8, "total_tokens": 20},
            }

    assert isinstance(FakeOllamaAdapter(), DialectAdapter)
    reg = DialectRegistry.default()
    reg.register(FakeOllamaAdapter())
    assert "local-ollama-mock" in reg.names()

    spec = RunSpec(session_id="s-dialect", engine="model")
    ctx = RunContext.create(spec)
    with run_context_scope(ctx):
        resp = dialects.chat(
            "local-ollama-mock",  # type: ignore[arg-type]
            model="qwen-local",
            messages=[{"role": "user", "content": "hi"}],
            dialect_registry=reg,
        )
    assert resp["choices"][0]["message"]["content"] == "echo:qwen-local"
    assert ctx.ledger.snapshot()["total_tokens"] == 20

    with pytest.raises(dialects.DialectError):
        reg.resolve("non-existent-dialect")


# ---------- 7. ToolHandlerRegistry + ToolGateway Mandate 与幂等 ----------


def test_tool_handler_registry_gateway_mandate_and_idempotency() -> None:
    calls = {"read": 0, "write": 0}

    def read_fn(args: dict[str, Any], _ctx: ToolHandlerContext) -> dict[str, Any]:
        calls["read"] += 1
        return {"llm_view": f"read:{args.get('id')}", "count": calls["read"]}

    def write_fn(_args: dict[str, Any], _ctx: ToolHandlerContext) -> dict[str, Any]:
        calls["write"] += 1
        return {"llm_view": "host written"}

    reg = ToolHandlerRegistry()
    reg.register(FunctionToolHandler(name="inspect_pipe", fn=read_fn, writes_host=False))
    reg.register(FunctionToolHandler(name="write_host_model", fn=write_fn, writes_host=True))

    sub_mandate = ExecutionMandate(
        run_id="run-1",
        attempt_id="att-1",
        requirement_revision=1,
        depth=1,
        can_write_host=False,
    )
    gw = reg.build_gateway(session_id="s-tool")

    first = gw.invoke("inspect_pipe", {"id": "SEG-1"}, mandate=sub_mandate, idempotency_key="k1")
    replay = gw.invoke("inspect_pipe", {"id": "SEG-1"}, mandate=sub_mandate, idempotency_key="k1")
    assert first.status == "ok"
    assert replay.status == "idempotent_replay"
    assert calls["read"] == 1

    denied = gw.invoke("write_host_model", {}, mandate=sub_mandate)
    assert denied.status == "denied"
    assert denied.ui_view.get("error_code") == "MANDATE_HOST_WRITE_DENIED"
    assert calls["write"] == 0


# ---------- 8. DomainEngineRegistry 热替换应用服务求解与水力引擎 ----------


def test_domain_engine_registry_swaps_engines_in_application_service(tmp_path: Path) -> None:
    class StubOptimizer:
        name = "stub_cp_sat"

        def is_available(self) -> bool:
            return True

        def optimize(self, candidate: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
            return {"solver": self.name, "feasible": True, "patches": [], "segment_count": len(candidate["segments"])}

    class StubHydraulic:
        name = "stub_swmm_v6"

        def is_available(self) -> bool:
            return True

        def verify(self, candidate: dict[str, Any], **kwargs: Any) -> dict[str, Any]:
            return {"engine": self.name, "passed": True, "segment_count": len(candidate["segments"])}

    assert isinstance(StubOptimizer(), GlobalOptimizerPort)
    assert isinstance(StubHydraulic(), HydraulicEnginePort)

    engines = DomainEngineRegistry.default()
    engines.optimizers.register(StubOptimizer(), priority=1)
    engines.hydraulics.register(StubHydraulic(), priority=1)

    container = AppContainer.create(
        sessions_dir=tmp_path / "app",
        storage_backend="sqlite",
        domain_engines=engines,
    )
    container.workflow_store.validator = _passing_validator
    container.workflow_store.save("eng-1", {"candidate": _sample_candidate(), "source": "correction"})

    opt_res = container.municipal_service.optimize_global("eng-1", {})
    hyd_res = container.municipal_service.run_hydraulic_check("eng-1", {})
    assert opt_res["solver"] == "stub_cp_sat"
    assert opt_res["feasible"] is True
    assert hyd_res["engine"] == "stub_swmm_v6"
    assert hyd_res["passed"] is True


# ---------- 9. 物理拆解后的门面重导出向后兼容 ----------


def test_facade_reexports_backward_compatibility() -> None:
    from openbimagent.server import municipal_workflow, runs
    from openbimagent.utility import candidate

    for attr in ("_runs", "_run_lock", "_bigrams", "_text_features", "_ir_features", "_get_run_snapshot"):
        assert hasattr(runs, attr), f"runs 缺少兼容导出 {attr}"

    for attr in ("_at", "_replace", "_hard_failure_keys", "_review_token", "_validate", "_blocking"):
        assert hasattr(municipal_workflow, attr), f"municipal_workflow 缺少兼容导出 {attr}"

    for attr in ("compute_engineering_cost", "_sandbox_progress_key", "_MATERIAL_WEIGHTS"):
        assert hasattr(candidate, attr), f"candidate 缺少兼容导出 {attr}"


# ---------- 10. 审查反例全量回归：ToolGateway 超时/offline、Attempt 授权、多 Agent 强制门禁、Projection 报错 ----------


def test_tool_gateway_nonblocking_timeout_and_offline_contextvars() -> None:
    import time
    from openbimagent.harness.policy import ToolGateway
    from openbimagent.harness.spec import assert_online_provider_allowed, offline_engine_scope

    # 反例 1：50ms 超时必须在 ~150ms 内返回，不得卡死等待 450ms 的慢线程；且触发 cancel_event 与 late_receipt
    worker_cancelled = {"seen": False}
    worker_done = {"done": False}

    def slow_tool(_args: dict[str, Any], *, cancel_event: Any = None) -> dict[str, Any]:
        time.sleep(0.35)
        if cancel_event is not None and cancel_event.is_set():
            worker_cancelled["seen"] = True
        worker_done["done"] = True
        return {"ok": True}

    gw = ToolGateway()
    gw.register("slow_host", slow_tool, timeout_s=0.05, writes_host=True)
    t0 = time.perf_counter()
    res = gw.invoke("slow_host", {})
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert res.status == "timeout"
    assert elapsed_ms < 220.0, f"ToolGateway 超时阻塞主线程过久: {elapsed_ms:.1f}ms"
    assert res.ui_view.get("cancel_signaled") is True
    assert res.ui_view.get("side_effect_unconfirmed") is True

    # 等待慢线程收尾，确认记录了 late_receipt 审计对账条目
    time.sleep(0.40)
    assert worker_done["done"] is True
    assert worker_cancelled["seen"] is True
    assert any(entry.get("status") == "late_receipt" and entry.get("reconcile_required") is True for entry in gw.audit_entries())

    # 反例 2：engine=offline 下经 ToolGateway 工作线程调用 Provider 守卫必须被阻断（contextvars 必须透传）
    spec = RunSpec(session_id="s-gw-off", engine="offline")
    ctx = RunContext.create(spec)
    gw_off = ToolGateway(run_context=ctx)
    gw_off.register("call_provider", lambda _a: (assert_online_provider_allowed("gw_worker"), {"ok": True})[1])
    with offline_engine_scope(True), run_context_scope(ctx):
        off_res = gw_off.invoke("call_provider", {})
    assert off_res.status == "error"
    assert "engine=offline" in off_res.llm_view


def test_start_new_attempt_blocks_unauthorized_rebinding() -> None:
    spec = RunSpec(session_id="s-att", requirement_revision=1)
    ctx = RunContext.create(spec, candidate_sha256="a" * 64)

    # 同修订同候选恢复重试正常允许
    att2 = ctx.start_new_attempt(reason="transient_retry")
    assert att2.attempt_index == 2

    # 改绑 requirement_revision 或 candidate_sha256 缺少人工重新授权凭证必须拒绝
    with pytest.raises(PermissionError, match="人工重新授权凭证"):
        ctx.start_new_attempt(reason="sneaky_rebind", requirement_revision=2)
    with pytest.raises(PermissionError, match="人工重新授权凭证"):
        ctx.start_new_attempt(reason="sneaky_hash", candidate_sha256="b" * 64)

    # 提供明确人工重新授权凭证后允许
    att3 = ctx.start_new_attempt(
        reason="human_approved_change",
        requirement_revision=2,
        candidate_sha256="b" * 64,
        reauthorization_token="rev-token-xyz",
        authorized_by="engineer-lead",
    )
    assert att3.attempt_index == 3
    assert ctx.mandate.requirement_revision == 2
    assert ctx.mandate.candidate_sha256 == "b" * 64


def test_agent_loop_mandate_gateway_usage_and_parent_cancel(tmp_path: Path) -> None:
    import threading
    from openbimagent.core.loop import AgentLoop
    from openbimagent.harness.policy import ToolGateway
    from openbimagent.session.store import SessionStore

    spec = RunSpec(session_id="s-loop-mnd", engine="model")
    parent_ctx = RunContext.create(spec, can_write_host=True)
    child_mandate = parent_ctx.mandate.narrow(allowed_tools=("read",), for_subagent=True)
    gw = ToolGateway(run_context=parent_ctx)
    sess = SessionStore(tmp_path / "child.jsonl")

    # 模拟模型尝试在子 Agent 内调用被禁止的 write / deliver 工具，并回传真实 token usage
    turn = {"n": 0}

    def fake_chat(**_kw: Any) -> dict[str, Any]:
        turn["n"] += 1
        if turn["n"] == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "tc-1",
                                    "type": "function",
                                    "function": {"name": "write", "arguments": '{"path":"evil.txt","content":"x"}'},
                                }
                            ],
                        }
                    }
                ],
                "usage": {"prompt_tokens": 80, "completion_tokens": 25},
            }
        return {
            "choices": [{"message": {"role": "assistant", "content": "read-only summary"}}],
            "usage": {"prompt_tokens": 40, "completion_tokens": 15},
        }

    loop = AgentLoop(
        ["read", "write"],
        sess,
        chat_fn=fake_chat,
        approval_callback=lambda _n, _a: True,
        workdir=tmp_path,
        depth=1,
        tool_gateway=gw,
        mandate=child_mandate,
    )
    out = loop.run("尝试越权写文件")
    assert out == "read-only summary"
    assert not (tmp_path / "evil.txt").exists()
    assert loop.token_usage_totals["prompt_tokens"] == 120
    assert loop.token_usage_totals["completion_tokens"] == 40

    # 验证父级取消信号立即中止循环
    cancel_ev = threading.Event()
    cancel_ev.set()
    loop2 = AgentLoop(["read"], SessionStore(tmp_path / "child2.jsonl"), chat_fn=fake_chat, depth=1, mandate=child_mandate)
    loop2.run("已取消任务", cancel_event=cancel_ev)
    assert loop2.last_terminal_status == "cancelled"


def test_projection_surfaces_read_errors_as_unknown_not_idle(tmp_path: Path) -> None:
    class BrokenWorkflowStore:
        def get(self, _sid: str) -> Any:
            raise OSError("disk I/O failure")

    container = AppContainer.create(
        sessions_dir=tmp_path / "broken_app",
        workflow_store=BrokenWorkflowStore(),
    )
    proj = container.municipal_service.get_projection("sess-broken")
    assert proj["degraded"] is True
    assert proj["stage"] == "unknown"
    assert proj["status"] == "unknown"
    assert any(e["source"] == "municipal_state" for e in proj["read_errors"])
    assert any(a["kind"] == "error" for a in proj["pinned_actions"])

