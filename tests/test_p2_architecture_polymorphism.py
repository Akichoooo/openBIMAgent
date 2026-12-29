"""Phase 2 架构全面回归测试（Step 0–5）：

覆盖：
1. Step 0 遗留边界修复：Benchmark DomainGate 大小写判定、rewind 持久化 + /events 分支对齐、
   Vectorworks AST 安全门、Profile 多档非 LIFO 激活与平局策略冲突拦截；
2. Step 1 零环解耦：全仓库 AST 零强连通环（TOP-LEVEL / ALL）、core 纯净依赖边界、
   PEP 562 向后兼容延迟重导出；
3. Step 2 正交可插拔物理求解器与 CEGIS 修复策略端口 + Profile 消融切换；
4. Step 3 两级 N 层多态自愈责任链（order=25 动态插入）+ Memento 快照 v0 精确回滚；
5. Step 4 标准 Agent Harness：四档 LocalPermissionMode + 优雅打断续跑 + 对话内交互问答
   （预设选项 & 自定义文本）+ ProjectConstraintOverlay（422 硬安全阻断 / 人类经验优先 /
   气候冻土加深 / 审计记录）+ workbench_io Facade 向后兼容 monkeypatch。
"""

from __future__ import annotations

import ast
import json
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from openbimagent.assembly.pipeline import PipelineResult, run_pipeline
from openbimagent.contracts.solver_ports import PhysicsSolveRequest
from openbimagent.core.correction import (
    BaseCorrectionLayer,
    CorrectionContext,
    LayerResult,
    LayerStatus,
)
from openbimagent.core.governance import GovernanceDecision, ToolGovernanceAdapter
from openbimagent.core.loop import AgentLoop
from openbimagent.core.permissions import (
    LocalPermissionMode,
    Permission,
    check_permission_with_mode,
)
from openbimagent.core.plugin import (
    BIMPlugin,
    BIMProfile,
    CapabilityOverride,
    CapabilityPolicyDecision,
    CapabilityPolicyRule,
    PluginRegistry,
)
from openbimagent.domain_gate import GateStatus
from openbimagent.server import runs as runs_mod
from openbimagent.server.fastapi_app import AppSettings, create_app
from openbimagent.server.questions import ask_interactive_question
from openbimagent.session.schema import EventType
from openbimagent.session.store import SessionStore
from openbimagent.utility.candidate import propose_candidate_repairs_with_ledger
from openbimagent.utility.constraint_overlay import (
    ConstraintOverlayValidationError,
    ProjectConstraintOverlay,
)
from openbimagent.utility.repair_adapters import list_repair_strategies
from openbimagent.utility.solver_adapters import (
    get_physics_solver,
    list_physics_solvers,
    register_physics_solver,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _candidate_dict(start_invert_m: float = 9.8) -> dict[str, Any]:
    return {
        "protocol_version": "0.1",
        "request_id": "cand-p2-001",
        "source_ir_sha256": "cccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccccc",
        "coordinate_reference": {
            "crs_id": "LOCAL:PROJECT-M",
            "origin": {"x_m": 0.0, "y_m": 0.0, "z_m": 0.0},
            "horizontal_unit": "m",
            "vertical_unit": "m",
            "vertical_datum": "project datum",
        },
        "system_id": "cand-p2-sewer",
        "system_name": "污水重力系统",
        "nodes": [
            {"node_id": "mh-001", "node_type": "manhole", "x_m": 0.0, "y_m": 0.0, "ground_elevation_m": 11.0, "invert_anchor_m": start_invert_m},
            {"node_id": "mh-002", "node_type": "manhole", "x_m": 30.0, "y_m": 0.0, "ground_elevation_m": 11.0, "invert_anchor_m": None, "connection_radius_m": 0.6},
        ],
        "segments": [
            {
                "segment_id": "seg-001",
                "start_node_id": "mh-001",
                "end_node_id": "mh-002",
                "diameter_mm": 300.0,
                "inner_diameter_mm": 300.0,
                "outer_diameter_mm": 360.0,
                "material": "concrete",
                "design_slope": 0.003,
                "surface_context": "driveway",
            }
        ],
        "collision_context": {"coverage": "complete", "obstacles": []},
    }


def _default_solver_payload(start_invert_m: float | None = None) -> dict[str, Any]:
    raw = json.loads(
        (REPO_ROOT / "domain_packs" / "municipal_utility" / "solver_input.default.json").read_text(
            encoding="utf-8"
        )
    )
    if start_invert_m is not None:
        raw["start_invert_m"] = start_invert_m
    return raw


@pytest.fixture
def isolated_harness_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    env_map = {
        "SESSIONS_DIR": "sessions",
        "WORKSPACES_FILE": "workspaces.json",
        "PENDING_APPROVALS": "pending.json",
        "ARCHIVE_DIR": "archive",
        "SKILLS_ROOT": "skills",
        "AUDIT_LOG": "audit.jsonl",
        "LLM_BASELINE": "baseline.toml",
        "CUSTOM_PROVIDERS": "providers.json",
        "CONSTRAINTS_FILE": "project_constraints.json",
        "PERMISSIONS_FILE": "permissions.json",
    }
    for key, fname in env_map.items():
        monkeypatch.setenv("OPENBIMAGENT_" + key, str(ws / fname))
    monkeypatch.setenv("OPENBIMAGENT_RUN_LLM", "0")
    with runs_mod._run_lock:
        runs_mod._runs.clear()
        runs_mod._run_cancel_events.clear()
        runs_mod._run_threads.clear()
        runs_mod._resumable_runs.clear()
    yield ws
    with runs_mod._run_lock:
        runs_mod._runs.clear()
        runs_mod._run_cancel_events.clear()
        runs_mod._run_threads.clear()
        runs_mod._resumable_runs.clear()


@pytest.fixture
def api_client(isolated_harness_env: Path) -> TestClient:
    app = create_app(
        AppSettings(token="tok-p2", workspace_roots=(isolated_harness_env.parent,))
    )
    client = TestClient(
        app,
        base_url="http://localhost",
        headers={"Authorization": "Bearer tok-p2", "X-Request-ID": "p2-regression"},
    )
    ws_resp = client.post("/api/v1/workspaces", json={"path": str(isolated_harness_env)})
    assert ws_resp.status_code == 200
    return client


# ---------------------------------------------------------------------------
# Step 0 + Step 1: AST Zero-Cycle, Core Purity & Phase 1 Boundary Fixes
# ---------------------------------------------------------------------------


def test_ast_zero_circular_imports_and_core_purity() -> None:
    """扫描 src/openbimagent 全量 AST 导入图，验证零环且 core 仅依赖 session。"""
    src_root = REPO_ROOT / "src" / "openbimagent"
    modules: dict[str, Path] = {}
    for py_file in sorted(src_root.rglob("*.py")):
        rel = py_file.relative_to(REPO_ROOT / "src").with_suffix("")
        parts = list(rel.parts)
        mod_name = ".".join(parts[:-1]) if parts[-1] == "__init__" else ".".join(parts)
        modules[mod_name] = py_file

    def _collect_edges(top_only: bool) -> dict[str, set[str]]:
        edges: dict[str, set[str]] = {m: set() for m in modules}
        for mod_name, path in modules.items():
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            nodes = tree.body if top_only else ast.walk(tree)
            pkg = mod_name if path.name == "__init__.py" else mod_name.rsplit(".", 1)[0]
            for node in nodes:
                if isinstance(node, ast.Import):
                    for alias in node.names:
                        if alias.name in modules and alias.name != mod_name:
                            edges[mod_name].add(alias.name)
                elif isinstance(node, ast.ImportFrom):
                    target_base = ""
                    if node.level > 0:
                        pkg_parts = pkg.split(".")
                        up = node.level - 1
                        prefix = pkg_parts[: len(pkg_parts) - up] if up <= len(pkg_parts) else []
                        if node.module:
                            target_base = ".".join([*prefix, *node.module.split(".")])
                        else:
                            target_base = ".".join(prefix)
                    elif node.module:
                        target_base = node.module
                    if target_base in modules and target_base != mod_name:
                        edges[mod_name].add(target_base)
                    for alias in node.names:
                        sub = f"{target_base}.{alias.name}" if target_base else alias.name
                        if sub in modules and sub != mod_name:
                            edges[mod_name].add(sub)
        return edges

    def _tarjan_sccs(graph: dict[str, set[str]]) -> list[list[str]]:
        index_counter = 0
        indices: dict[str, int] = {}
        lowlink: dict[str, int] = {}
        stack: list[str] = []
        on_stack: set[str] = set()
        sccs: list[list[str]] = []

        def strongconnect(v: str) -> None:
            nonlocal index_counter
            indices[v] = lowlink[v] = index_counter
            index_counter += 1
            stack.append(v)
            on_stack.add(v)
            for w in graph.get(v, ()):
                if w not in indices:
                    strongconnect(w)
                    lowlink[v] = min(lowlink[v], lowlink[w])
                elif w in on_stack:
                    lowlink[v] = min(lowlink[v], indices[w])
            if lowlink[v] == indices[v]:
                comp = []
                while True:
                    w = stack.pop()
                    on_stack.remove(w)
                    comp.append(w)
                    if w == v:
                        break
                if len(comp) > 1:
                    sccs.append(sorted(comp))

        for node in sorted(graph):
            if node not in indices:
                strongconnect(node)
        return sccs

    sys.setrecursionlimit(max(sys.getrecursionlimit(), 4000))
    all_edges = _collect_edges(top_only=False)
    top_edges = _collect_edges(top_only=True)
    assert _tarjan_sccs(top_edges) == []
    assert _tarjan_sccs(all_edges) == []

    # 顶层包级依赖同样零环，且 core 包仅允许跨包依赖 session
    pkg_edges: dict[str, set[str]] = {}
    for src, targets in all_edges.items():
        if "." not in src:
            continue
        sp = src.split(".")[1]
        pkg_edges.setdefault(sp, set())
        for dst in targets:
            if "." not in dst:
                continue
            dp = dst.split(".")[1]
            if dp != sp:
                pkg_edges[sp].add(dp)
    assert _tarjan_sccs(pkg_edges) == []
    assert pkg_edges.get("core", set()) <= {"session"}

    # 向后兼容 PEP 562 延迟重导出仍保持对象同一性
    from openbimagent import bootstrap, core
    from openbimagent.core import plugin as core_plugin

    assert core_plugin.default_plugin_registry is bootstrap.default_plugin_registry
    assert core.MunicipalUtilityPlugin is bootstrap.MunicipalUtilityPlugin


def test_step0_vectorworks_ast_security_and_plugin_tie_conflict() -> None:
    """验证 Step 0 安全门禁、多 Profile 非 LIFO 回放与平局策略冲突拦截。"""
    vw_server_dir = REPO_ROOT / "mcp_servers" / "vectorworks_mcp"
    if str(vw_server_dir) not in sys.path:
        sys.path.insert(0, str(vw_server_dir))
    from server.gate import find_forbidden_code_keyword

    assert find_forbidden_code_keyword("import vs\nx = 1 + 2") is None
    assert find_forbidden_code_keyword("x = __import__('os')") is not None
    assert find_forbidden_code_keyword("().__class__.__subclasses__()") is not None

    reg = PluginRegistry()

    class _BasePlugin(BIMPlugin):
        plugin_id = "plugin.base"
        name = "Base"
        description = "Base plugin"
        provides_capabilities = ("c1", "c2")

        def setup(self, ctx: Any) -> None:
            super().setup(ctx)
            self.register_handler("c1", lambda: "base-c1")
            self.register_handler("c2", lambda: "base-c2")

    class _Alt1(BIMPlugin):
        plugin_id = "plugin.alt1"
        name = "Alt1"
        description = "Alt1"
        provides_capabilities = ()

        def setup(self, ctx: Any) -> None:
            super().setup(ctx)
            self.register_handler("c1", lambda: "alt1-c1")

    class _Alt2(BIMPlugin):
        plugin_id = "plugin.alt2"
        name = "Alt2"
        description = "Alt2"
        provides_capabilities = ()

        def setup(self, ctx: Any) -> None:
            super().setup(ctx)
            self.register_handler("c2", lambda: "alt2-c2")

    for plugin_cls in (_BasePlugin, _Alt1, _Alt2):
        reg.register(plugin_cls())

    reg.register_profile(
        BIMProfile(
            profile_id="p1",
            name="P1",
            description="p1",
            plugin_ids=("plugin.base", "plugin.alt1"),
            overrides=(CapabilityOverride(capability="c1", plugin_id="plugin.alt1"),),
        )
    )
    reg.register_profile(
        BIMProfile(
            profile_id="p2",
            name="P2",
            description="p2",
            plugin_ids=("plugin.base", "plugin.alt2"),
            overrides=(CapabilityOverride(capability="c2", plugin_id="plugin.alt2"),),
        )
    )
    reg.activate_profile("p1")
    reg.activate_profile("p2")
    reg.deactivate_profile("p1")
    # p2 对 c2 的补丁重定向必须保留，c1 随 p1 停用精准还原到 base
    assert reg.invoke("c1") == "base-c1"
    assert reg.invoke("c2") == "alt2-c2"

    with pytest.raises(ValueError, match="平局冲突"):
        reg.set_capability_policies(
            [
                CapabilityPolicyRule(
                    pattern="host:*",
                    decision=CapabilityPolicyDecision.ALLOW,
                    justification="rule1",
                ),
                CapabilityPolicyRule(
                    pattern="host:*",
                    decision=CapabilityPolicyDecision.FORBIDDEN,
                    justification="rule2",
                ),
            ]
        )


def test_step0_rewind_persisted_across_reopen_and_http_events(api_client: TestClient, isolated_harness_env: Path) -> None:
    """SessionStore.rewind 持久化 head_event_id 且 GET /events 只返回有效分支。"""
    sessions_dir = isolated_harness_env / "sessions"
    sessions_dir.mkdir(parents=True, exist_ok=True)
    sid = "sess-rewind-p2"
    path = sessions_dir / f"{sid}.jsonl"
    store = SessionStore(path, title="rewind-check")
    e1 = store.append_new(EventType.MESSAGE, {"role": "user", "content": "branch-a-1"})
    store.append_new(EventType.MESSAGE, {"role": "assistant", "content": "branch-a-2-abandoned"})
    store.rewind(e1.id)
    store.append_new(EventType.MESSAGE, {"role": "assistant", "content": "branch-b-2-active"})

    reopened = SessionStore(path)
    contents = [ev.payload.content for ev in reopened.get_event_chain()]
    assert contents == ["branch-a-1", "branch-b-2-active"]

    resp = api_client.get(f"/api/v1/sessions/{sid}/events")
    assert resp.status_code == 200
    http_contents = [ev["payload"].get("content") for ev in resp.json()["events"]]
    assert http_contents == ["branch-a-1", "branch-b-2-active"]


# ---------------------------------------------------------------------------
# Step 2: Polymorphic Physics Solvers & CEGIS Repair Strategies
# ---------------------------------------------------------------------------


def test_step2_pluggable_physics_solvers_and_repair_strategies(tmp_path: Path) -> None:
    """验证 4 种正交物理求解器、3 种修复策略及动态注册覆盖能力。"""
    assert {"straight_gravity", "network_gravity", "direct_passthrough", "noop"} <= {
        d.strategy_id for d in list_physics_solvers()
    }
    assert {"cegis_pareto_sandbox", "single_operator", "noop_repair"} <= set(list_repair_strategies())

    payload = _default_solver_payload()
    straight = get_physics_solver("straight_gravity").solve(PhysicsSolveRequest(solver_input=payload))
    net = get_physics_solver("network_gravity").solve(
        PhysicsSolveRequest(solver_input=_default_solver_payload(start_invert_m=9.5))
    )
    direct = get_physics_solver("direct_passthrough").solve(PhysicsSolveRequest(solver_input=payload))
    noop = get_physics_solver("noop").solve(
        PhysicsSolveRequest(solver_input=payload, domain_requirements={"cover_depth_in_spec": True})
    )

    assert straight.compiled_ir is not None and straight.domain_gate.ok is True
    assert net.compiled_ir is not None and net.domain_gate.ok is True
    assert direct.diagnostics.get("cegis_enabled") is False
    assert noop.compiled_ir is None
    assert noop.domain_gate.status is GateStatus.UNKNOWN

    # 自定义 Solver 端口动态注册 + run_pipeline 多态替换验证
    called_custom: list[str] = []

    class CustomAuditSolver:
        strategy_id = "custom_test_solver_p2"

        def descriptor(self):
            return get_physics_solver("straight_gravity").descriptor()

        def validate_declaration(self, phase: dict[str, Any]) -> None:
            get_physics_solver("straight_gravity").validate_declaration(phase)

        def solve(self, request: PhysicsSolveRequest | dict[str, Any]):
            called_custom.append("invoked")
            return get_physics_solver("straight_gravity").solve(request)

    register_physics_solver("custom_test_solver_p2", CustomAuditSolver())
    res = run_pipeline(
        REPO_ROOT / "domain_packs" / "municipal_utility" / "playbook.md",
        out_dir=tmp_path / "custom_solver_run",
        brief="新建DN300污水管道，长度30m，坡度0.003，车行道覆土",
        input_func=lambda _="": "",
        utility_solver_input=payload,
        solver_strategy="custom_test_solver_p2",
        yes=True,
    )
    assert called_custom == ["invoked"]
    assert res.domain_gate is not None and res.domain_gate.ok is True

    # 修复策略多态端口：浅埋违例候选下比较 cegis vs single_operator vs noop_repair
    bad_cand = {"solver_input": _candidate_dict(start_invert_m=10.2)}
    ledger_cegis = propose_candidate_repairs_with_ledger(bad_cand, repair_strategy="cegis_pareto_sandbox")
    ledger_single = propose_candidate_repairs_with_ledger(bad_cand, repair_strategy="single_operator")
    ledger_noop = propose_candidate_repairs_with_ledger(bad_cand, repair_strategy="noop_repair")

    assert len(ledger_cegis["winner_patches"]) > 0
    assert ledger_single["operator_trials_executed"] == 1
    assert ledger_noop["winner_patches"] == [] and ledger_noop["winning_operator"] is None


# ---------------------------------------------------------------------------
# Step 3: N-Layer Polymorphic CorrectionChain & Memento Rollback
# ---------------------------------------------------------------------------


def test_step3_correction_chain_injection_and_snapshot_rollback(tmp_path: Path) -> None:
    """验证 order=25 动态插入责任链节点，及重试耗尽后精确退回到 v0 快照状态。"""
    order_log: list[str] = []

    class CustomObserverLayer(BaseCorrectionLayer):
        layer_id = "custom_order25_probe"
        order = 25
        scope = "pipeline"
        max_retries = 1

        def __init__(self) -> None:
            self._healed = False

        def verify(self, ctx: CorrectionContext) -> LayerResult:
            order_log.append(self.layer_id)
            assert ctx.question_callback is not None
            if not self._healed:
                return LayerResult(layer_id=self.layer_id, status=LayerStatus.FIX, feedback="adjust system_name")
            return LayerResult(layer_id=self.layer_id, status=LayerStatus.PASS, feedback="ok")

        def heal(self, ctx: CorrectionContext, feedback: str) -> bool:
            assert ctx.compiled_ir is not None
            ctx.compiled_ir = ctx.compiled_ir.model_copy(update={"ir_id": "utility-healed-by-order25"})
            self._healed = True
            return True

    pipeline_res = run_pipeline(
        REPO_ROOT / "domain_packs" / "municipal_utility" / "playbook.md",
        out_dir=tmp_path / "chain_inject",
        brief="新建DN300污水管道，长度30m，坡度0.003，车行道覆土",
        input_func=lambda _="": "",
        utility_solver_input=_default_solver_payload(),
        question_callback=lambda q: {"selected_id": "ok"},
        extra_correction_layers=[CustomObserverLayer()],
        yes=True,
    )
    assert order_log == ["custom_order25_probe", "custom_order25_probe"]
    assert pipeline_res.domain_gate is not None and pipeline_res.domain_gate.ok is True
    assert pipeline_res.utility_solver is not None and pipeline_res.utility_solver.compiled_ir is not None
    assert pipeline_res.utility_solver.compiled_ir.ir_id == "utility-healed-by-order25"
    persisted_ir = json.loads((tmp_path / "chain_inject" / "compiled_utility_ir.json").read_text(encoding="utf-8"))
    assert persisted_ir["ir_id"] == "utility-healed-by-order25"

    class MutatingAlwaysFailLayer(BaseCorrectionLayer):
        layer_id = "mutating_failing_layer"
        order = 10
        scope = "pipeline"
        max_retries = 2
        rollback_on_exhaust = True

        def verify(self, ctx: CorrectionContext) -> LayerResult:
            return LayerResult(
                layer_id=self.layer_id,
                status=LayerStatus.FIX,
                feedback="force heal retry until exhaust",
            )

        def heal(self, ctx: CorrectionContext, feedback: str) -> bool:
            assert ctx.raw_ir is not None
            ctx.raw_ir["corrupted"] = True
            ctx.evidences["polluted_key"] = False
            return True

    ctx = CorrectionContext(
        scope="pipeline",
        session_id="snap-test",
        raw_ir={"initial": 1},
        evidences={"clean": True},
    )
    from openbimagent.core.correction import CorrectionChain

    chain_res = CorrectionChain([MutatingAlwaysFailLayer()]).run(ctx)
    assert chain_res.ok is False
    assert chain_res.rolled_back is True
    assert ctx.raw_ir == {"initial": 1}
    assert ctx.evidences == {"clean": True}


# ---------------------------------------------------------------------------
# Step 4: 4-Tier Permission Modes, Interrupt/Resume, Questions & Constraints
# ---------------------------------------------------------------------------


def test_step4_four_tier_permission_modes_and_hard_safety_locks(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """验证四档权限在 governance 与 AgentLoop 中的差异，及 DENY/org_denied 不可越权。"""
    from openbimagent.core import requirements as req_mod

    monkeypatch.delenv("OPENBIMAGENT_REQUIREMENTS_FILE", raising=False)
    req_mod._load_locks.cache_clear()
    gov = ToolGovernanceAdapter()

    # 1. Request Review: read / lookup_api 都必须弹出审批
    assert (
        gov.evaluate_tool_call("read", {"path": "a.txt"}, permission_mode="request_review").decision
        is GovernanceDecision.PROMPT
    )
    assert (
        gov.evaluate_tool_call(
            "mcp_call", {"server": "vw", "tool": "lookup_api"}, permission_mode="request_review"
        ).decision
        is GovernanceDecision.PROMPT
    )

    # 2. Default: read & lookup_api 放行；write / execute_plan 需要审批
    assert gov.evaluate_tool_call("read", {"path": "a.txt"}, permission_mode="default").decision is GovernanceDecision.ALLOW
    assert gov.evaluate_tool_call("write", {"path": "a.txt"}, permission_mode="default").decision is GovernanceDecision.PROMPT
    assert (
        gov.evaluate_tool_call("mcp_call", {"server": "vw", "tool": "execute_plan"}, permission_mode="default").decision
        is GovernanceDecision.PROMPT
    )

    # 3. Auto: write / execute_plan / pytest 放行；execute_vs_code / rm -rf / external_directory 仍审批
    assert gov.evaluate_tool_call("write", {"path": "a.txt"}, permission_mode="auto").decision is GovernanceDecision.ALLOW
    assert (
        gov.evaluate_tool_call("mcp_call", {"server": "vw", "tool": "execute_plan"}, permission_mode="auto").decision
        is GovernanceDecision.ALLOW
    )
    assert (
        gov.evaluate_tool_call("bash", {"command": "pytest -q"}, permission_mode="auto").decision
        is GovernanceDecision.ALLOW
    )
    assert (
        gov.evaluate_tool_call("bash", {"command": "rm -rf /tmp"}, permission_mode="auto").decision
        is GovernanceDecision.PROMPT
    )
    assert (
        gov.evaluate_tool_call("mcp_call", {"server": "vw", "tool": "execute_vs_code"}, permission_mode="auto").decision
        is GovernanceDecision.PROMPT
    )
    assert (
        check_permission_with_mode("external_directory", mode=LocalPermissionMode.AUTO, is_external=True)
        is Permission.ASK
    )
    assert check_permission_with_mode("execute_blender_plan", mode=LocalPermissionMode.AUTO) is Permission.ALLOW
    assert check_permission_with_mode("execute_vectorworks_plan", mode=LocalPermissionMode.AUTO) is Permission.ALLOW
    assert check_permission_with_mode("execute_blender_code", mode=LocalPermissionMode.AUTO) is Permission.ASK

    # 4. Turbo: 显式 DENY 与 org_denied 锁及保护目录仍绝不放行
    assert check_permission_with_mode("write", {"write": Permission.DENY}, mode="turbo") is Permission.DENY
    req_file = tmp_path / "requirements.toml"
    req_file.write_text('[deny]\ntools = ["bash:rm -rf *"]\n', encoding="utf-8")
    monkeypatch.setenv("OPENBIMAGENT_REQUIREMENTS_FILE", str(req_file))
    req_mod._load_locks.cache_clear()
    try:
        assert gov.evaluate_tool_call("bash", {"command": "rm -rf /"}, permission_mode="turbo").code == "org_denied"
    finally:
        monkeypatch.delenv("OPENBIMAGENT_REQUIREMENTS_FILE", raising=False)
        req_mod._load_locks.cache_clear()

    work = tmp_path / "loop_work"
    work.mkdir()
    (work / "agents").mkdir()
    session = SessionStore.create(tmp_path / "sessions", title="perm-loop")
    prompts: list[str] = []
    chat_turns = 0

    def _ask(tool: str, _args: dict[str, Any]) -> bool:
        prompts.append(tool)
        return False

    def _fake_chat(**_: Any) -> dict[str, Any]:
        nonlocal chat_turns
        chat_turns += 1
        if chat_turns == 1:
            return {
                "choices": [
                    {
                        "message": {
                            "role": "assistant",
                            "content": "",
                            "tool_calls": [
                                {
                                    "id": "w1",
                                    "type": "function",
                                    "function": {"name": "write", "arguments": '{"path":"ok.txt","content":"hi"}'},
                                },
                                {
                                    "id": "w2",
                                    "type": "function",
                                    "function": {"name": "write", "arguments": '{"path":"agents/evil.md","content":"x"}'},
                                },
                            ],
                        }
                    }
                ]
            }
        return {"choices": [{"message": {"role": "assistant", "content": "done"}}]}

    loop = AgentLoop(
        ["read", "write"],
        session,
        chat_fn=_fake_chat,
        workdir=work,
        permission_mode="auto",
        approval_callback=_ask,
    )
    # 切换到 turbo 再执行：不弹窗，普通工作区写入直接成功，受保护路径仍拒绝
    assert loop.set_permission_mode("turbo") is LocalPermissionMode.TURBO
    out = loop.run("write files")
    assert out == "done"
    assert prompts == []
    assert (work / "ok.txt").read_text(encoding="utf-8") == "hi"
    # 核心自保护路径 .git/agents 等即便 Turbo 模式也不得写入
    assert not (work / "agents" / "evil.md").exists()


def test_step4_http_interrupt_resume_and_interactive_questions(
    api_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """验证 /interrupt + /resume 同会话接续与多选/自定义输入问答双向闭环。"""
    entered = threading.Event()
    call_count = 0

    def slow_then_done_pipeline(**kwargs: Any) -> PipelineResult:
        nonlocal call_count
        call_count += 1
        ev = kwargs["cancel_event"]
        if call_count == 1:
            entered.set()
            ev.wait(timeout=5.0)
            return PipelineResult(ok=False, interrupted=True, error="user_interrupt")
        return PipelineResult(
            ok=True,
            domain_gate=SimpleNamespace(ok=True),
            delivery=SimpleNamespace(ok=True, missing=()),
            plan_run=SimpleNamespace(ok=True, escalated=()),
        )

    monkeypatch.setattr("openbimagent.assembly.pipeline.run_pipeline", slow_then_done_pipeline)

    start = api_client.post(
        "/api/v1/runs",
        json={"brief": "打断续跑回归任务", "playbook": "municipal_utility", "permission_mode": "auto", "engine": "offline"},
    )
    assert start.status_code == 200
    assert start.json()["permission_mode"] == "auto"
    sid = start.json()["session_id"]

    assert entered.wait(timeout=3.0)
    intr = api_client.post(f"/api/v1/runs/{sid}/interrupt")
    assert intr.status_code == 200 and intr.json()["resumable"] is True

    for _ in range(100):
        runs_data = api_client.get("/api/v1/runs/active").json()["runs"]
        cur = next((r for r in runs_data if r["session_id"] == sid), None)
        if cur and not cur["active"]:
            break
        time.sleep(0.02)
    assert cur is not None and cur["status"] == "interrupted"

    resumed = api_client.post(
        f"/api/v1/runs/{sid}/resume",
        json={"prompt": "改按DN400并继续完成", "permission_mode": "default"},
    )
    assert resumed.status_code == 200
    assert resumed.json()["session_id"] == sid
    assert resumed.json()["permission_mode"] == "default"

    for _ in range(100):
        runs_data = api_client.get("/api/v1/runs/active").json()["runs"]
        cur = next((r for r in runs_data if r["session_id"] == sid), None)
        if cur and not cur["active"]:
            break
        time.sleep(0.02)
    assert cur is not None and cur["status"] == "done" and cur["resume_count"] == 1

    events = api_client.get(f"/api/v1/sessions/{sid}/events").json()["events"]
    custom_types = [(ev.get("payload") or {}).get("customType") for ev in events if ev.get("type") == "custom"]
    assert "run_interrupted" in custom_types and "run_resumed" in custom_types

    # 交互式问题卡片：验证预置选项 & 自定义文本输入两种唤醒路径
    answers: list[Any] = []
    q_thread = threading.Thread(
        target=lambda: answers.append(
            ask_interactive_question(
                sid,
                {
                    "title": "冻土覆盖层确认",
                    "prompt": "请选择最小覆土参数或输入自定义数值",
                    "options": [
                        {"id": "use_human_experience", "label": "使用0.55m", "recommended": True},
                        {"id": "use_national_standard", "label": "恢复0.70m"},
                    ],
                    "allow_custom": True,
                },
            )
        ),
        daemon=True,
    )
    q_thread.start()
    pending_q = None
    for _ in range(50):
        qs = api_client.get(f"/api/v1/questions?session_id={sid}").json()["items"]
        if qs:
            pending_q = qs[0]
            break
        time.sleep(0.02)
    assert pending_q is not None
    ans_resp = api_client.post(
        f"/api/v1/questions/{pending_q['question_id']}/answer",
        json={"custom_text": "0.62"},
    )
    assert ans_resp.status_code == 200
    q_thread.join(timeout=2.0)
    assert answers and answers[0].custom_text == "0.62"


def test_step4_project_constraint_overlay_safety_and_physics_override(
    api_client: TestClient, tmp_path: Path
) -> None:
    """验证 422 硬安全阻断、人类经验覆盖优先、严寒加深与审计账本落盘。"""
    # 1. 禁止取消严禁倒坡底线（422）
    bad = api_client.put("/api/v1/settings/constraints", json={"forbidNegativeSlope": False})
    assert bad.status_code == 422 and bad.json()["code"] == "hard_safety_violation"

    with pytest.raises(ConstraintOverlayValidationError):
        ProjectConstraintOverlay(forbidNegativeSlope=False)

    # 2. 放宽覆土但不确认 -> 返 requires_confirmation 且物理兜底仍是 0.70
    relaxed_unconfirmed = api_client.put(
        "/api/v1/settings/constraints",
        json={"trafficRoadCoverMinM": 0.55, "confirm_human_override": False},
    )
    assert relaxed_unconfirmed.status_code == 200
    assert relaxed_unconfirmed.json()["requires_confirmation"] is True
    assert relaxed_unconfirmed.json()["effective_limits"]["trafficRoadCoverMinM"] == pytest.approx(0.70)

    # 3. 通过交互提问/用户确认后 -> 按人类经验 0.55m 执行物理求解与 CEGIS 修复并输出审计证据
    shallow_payload = _default_solver_payload(start_invert_m=10.22)  # 11.0 - 0.18(top) - 10.22 -> cover ≈ 0.42m < 0.7m
    shallow_cover_058 = _default_solver_payload(start_invert_m=10.05)  # top=10.41 -> cover=0.59m (0.55 <= 0.59 < 0.70)

    # 默认国标下 0.59m 不合格
    std_res = get_physics_solver("straight_gravity").solve(PhysicsSolveRequest(solver_input=shallow_cover_058))
    assert std_res.domain_gate.ok is False

    # 人类确认放宽至 0.55m（通过交互问答自定义或确认覆写）后 0.59m 即通过且审计可见
    res_human = run_pipeline(
        REPO_ROOT / "domain_packs" / "municipal_utility" / "playbook.md",
        out_dir=tmp_path / "overlay_confirmed_run",
        brief="新建DN300污水管道，长度30m，坡度0.003，车行道覆土",
        input_func=lambda _="": "",
        utility_solver_input=shallow_cover_058,
        constraint_overlay={"trafficRoadCoverMinM": 0.55, "confirm_human_override": False},
        question_callback=lambda q: {"selected_id": "use_human_experience"},
        yes=True,
    )
    assert res_human.domain_gate is not None and res_human.domain_gate.ok is True
    gate_report = json.loads(
        (tmp_path / "overlay_confirmed_run" / "domain_gate_report.json").read_text(encoding="utf-8")
    )
    assert gate_report["human_experience_overrides"][0]["effective_value"] == pytest.approx(0.55)

    # 严寒地区冻土加深（localFrostDepthM=1.60）：0.75m 常规合格覆土在哈尔滨冻土覆层下不达标
    cold_res = get_physics_solver("straight_gravity").solve(
        PhysicsSolveRequest(
            solver_input=_default_solver_payload(start_invert_m=9.88),  # top=10.24 -> cover=0.76m
            constraint_overlay=ProjectConstraintOverlay(localFrostDepthM=1.60, frostSafetyMarginM=0.15),
        )
    )
    assert cold_res.domain_gate.ok is False

    # 确认覆写至 0.55m 时，CEGIS 修复算子对 0.59m 候选无需额外深化（已满足人工覆写）
    cand_059 = {"solver_input": _candidate_dict(start_invert_m=10.05)}
    ledger_override = propose_candidate_repairs_with_ledger(
        cand_059,
        constraint_overlay=ProjectConstraintOverlay(trafficRoadCoverMinM=0.55, confirm_human_override=True),
    )
    assert ledger_override["baseline"]["violation_count"] == 0
    assert shallow_payload["request_id"] == "web-default-001"

    # 非市政规范包持久化与诚实 enforcement_status="stored_no_active_solver" 验证
    res_pack = api_client.put(
        "/api/v1/settings/constraints",
        json={
            "active_spec_pack": "residential_building",
            "packs": {"residential_building": {"storyHeightM": 3.1}},
        },
    )
    assert res_pack.status_code == 200
    assert res_pack.json()["enforcement_status"] == "stored_no_active_solver"
    assert res_pack.json()["constraints"]["packs"]["residential_building"]["storyHeightM"] == pytest.approx(3.1)


def test_step4_workbench_facade_preserves_monkeypatch_compatibility(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """拆分 server/workbench/ 后，对 workbench_io 私有属性的 monkeypatch 仍动态生效。"""
    custom_file = tmp_path / "monkey_custom_providers.json"
    monkeypatch.setattr("openbimagent.server.workbench_io._CUSTOM_PROVIDERS_FILE", custom_file)
    monkeypatch.setenv("OPENBIMAGENT_WORKBENCH_TOKEN", "tok-wb")
    monkeypatch.setenv("OPENBIMAGENT_LLM_BASELINE", str(tmp_path / "base.toml"))
    app = create_app(AppSettings(token="tok-wb", workspace_roots=(tmp_path,)))
    client = TestClient(
        app,
        base_url="http://localhost",
        headers={"Authorization": "Bearer tok-wb", "X-Request-ID": "p2-facade-test"},
    )
    created = client.post(
        "/api/v1/settings/providers",
        json={"name": "CustomLab", "base_url": "http://127.0.0.1:9999/v1", "api_key": "k-secret"},
    )
    assert created.status_code == 200
    assert custom_file.is_file()
    assert "CustomLab" in custom_file.read_text(encoding="utf-8")
