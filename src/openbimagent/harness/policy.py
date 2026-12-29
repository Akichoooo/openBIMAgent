"""PolicyEngine、ToolGateway、轻量 Intent-Receipt 状态机与 RunController。

覆盖改造清单：
- H-5 PolicyEngine：按工程状态计算合法动作集合 + 禁止动作及原因
- H-6 RunController：统一控制步数、修复轮次、双级停滞门、预算、超时、取消与终态判定
- H-7 ToolGateway：Schema 校验 + Mandate/权限检查 + 单步超时 + 幂等 + 预算 + 审计标准化
- H-10 轻量 Intent-Receipt：宿主写入 / IFC 交付 / 经验 S2 激活三类外部副作用状态机（无后台队列）
- H-12 被动核对：服务启动 / 按需核对未结算 intent（无常驻巡检线程）
- A-1 ~ A-7 受控自主决策：结构化 decision_summary、Prefix-Cache 友好输入组装、Best-of-N 沙箱分叉
"""

from __future__ import annotations

import concurrent.futures
import json
import threading
import time
from collections.abc import Callable
from copy import deepcopy
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from openbimagent.harness.gates import (
    GateReceipt,
    GateVerdict,
    blocking_issue_identities,
    evaluate_convergence_gate,
    evaluate_monotonic_rollback_gate,
    evaluate_stagnation_gate,
    evaluate_stop_gate_policy,
)
from openbimagent.harness.spec import (
    BudgetExceededError,
    ExecutionMandate,
    RunContext,
    canonical_sha256,
    run_context_scope,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- H-5 PolicyEngine ----------


class ForbiddenAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: str
    reason: str
    gate_id: str = "policy_engine"


class ActionPolicySnapshot(BaseModel):
    """当前工程态下的合法动作空间、禁止动作与必办人工事项。"""

    model_config = ConfigDict(frozen=True)

    allowed_actions: tuple[str, ...]
    forbidden_actions: tuple[ForbiddenAction, ...]
    required_human_actions: tuple[str, ...] = ()
    can_claim_success: bool = False
    mandate_id: str | None = None
    requirement_revision: int = 1
    candidate_sha256: str | None = None


ALL_MUNICIPAL_ACTIONS: tuple[str, ...] = (
    "clarify",
    "retrieve_experience",
    "generate_candidate",
    "deterministic_repair",
    "global_optimize",
    "sandbox_branch",
    "render_views",
    "visual_critic",
    "invoke_subagent",
    "reconfirm_locks",
    "request_human_approval",
    "confirm",
    "export_host",
    "retry_ifc",
    "stop",
    "escalate",
)


class PolicyEngine:
    """确定性策略引擎：纯函数评估当前状态与授权，绝不信任模型自报状态。"""

    def evaluate(
        self,
        municipal_state: dict[str, Any] | None,
        *,
        mandate: ExecutionMandate | None = None,
        offline: bool = False,
        allow_experience_read: bool = True,
    ) -> ActionPolicySnapshot:
        state = municipal_state if isinstance(municipal_state, dict) else {}
        has_candidate = isinstance(state.get("candidate"), dict)
        validation = state.get("validation") if isinstance(state.get("validation"), dict) else {}
        executable = bool(validation.get("executable", False))
        blocking = blocking_issue_identities(validation) if validation else {}
        confirmation = state.get("confirmation") if isinstance(state.get("confirmation"), dict) else None
        confirmed_current = bool(
            confirmation
            and confirmation.get("revision") == state.get("revision")
            and confirmation.get("candidate_sha256") == state.get("candidate_sha256")
        )
        delivery = state.get("delivery") if isinstance(state.get("delivery"), dict) else {}
        delivery_running = delivery.get("status") == "running"
        pending_locks = [
            item for item in (state.get("pending_lock_resolutions") or []) if isinstance(item, dict)
        ]
        has_lock_conflicts = any(item.get("status") == "conflict_requires_human" for item in pending_locks)
        req_rev = int(state.get("requirement_revision", 1)) if state else 1
        cand_sha = str(state.get("candidate_sha256") or "") or None

        allowed: list[str] = []
        forbidden: list[ForbiddenAction] = []
        required_human: list[str] = []

        if has_lock_conflicts:
            required_human.append("reconfirm_locks")
        elif pending_locks:
            required_human.append("reconfirm_locks")
        if executable and not blocking and not confirmed_current and not has_lock_conflicts:
            required_human.append("confirm")

        mandate_valid = True
        mandate_reason = ""
        if mandate is not None:
            mandate_valid, mandate_reason = mandate.is_valid_for(
                requirement_revision=req_rev,
                candidate_sha256=cand_sha,
                rule_context_sha256=validation.get("rule_context_sha256"),
            )

        for action in ALL_MUNICIPAL_ACTIONS:
            reason: str | None = None
            gate_id = "policy_engine"

            if mandate is not None and action not in mandate.allowed_actions:
                reason = f"当前 ExecutionMandate（depth={mandate.depth}）未授权动作 {action}"
                gate_id = "execution_mandate"
            elif mandate is not None and not mandate_valid and action not in {"clarify", "stop", "escalate", "reconfirm_locks"}:
                reason = mandate_reason
                gate_id = "execution_mandate"
            elif delivery_running and action not in {"stop", "escalate"}:
                reason = "当前版本正在执行宿主写操作，完成前禁止修改或重复提交"
                gate_id = "host_mutex"
            elif action == "retrieve_experience" and not allow_experience_read:
                reason = "当前实验组/配置禁止检索经验库（P0-8/E-10 隔离门）"
                gate_id = "experiment_isolation"
            elif action in {"deterministic_repair", "global_optimize", "sandbox_branch", "render_views", "visual_critic"} and not has_candidate:
                reason = "尚未保存有效管网候选草稿"
            elif action == "visual_critic" and offline:
                reason = "engine=offline 禁止调用真实视觉模型（P0-5）"
                gate_id = "experiment_isolation"
            elif action == "invoke_subagent" and mandate is not None and mandate.depth >= 1:
                reason = "子 Agent 深度已达上限 1 层，禁止嵌套派发"
                gate_id = "subagent_depth_cap"
            elif action == "reconfirm_locks" and not pending_locks:
                reason = "当前没有待复核的需求变更旧锁"
            elif action == "confirm":
                if has_lock_conflicts:
                    reason = "存在未解决的需求变更锁冲突，必须先完成旧锁复核"
                    gate_id = "lock_compatibility"
                elif not executable or blocking:
                    reason = f"存在 {len(blocking)} 项未解决阻断违规（含 FAIL/UNKNOWN），禁止人工确认"
                    gate_id = "domain_gate"
            elif action == "export_host":
                if mandate is not None and not mandate.can_write_host:
                    reason = "当前授权禁止直接写宿主（子 Agent 不可写宿主）"
                    gate_id = "execution_mandate"
                elif not confirmed_current:
                    reason = "必须先对当前修订版完成人工确认并绑定 review_token 后才能导出宿主"
                    gate_id = "human_confirmation_gate"
            elif action == "retry_ifc":
                if not confirmed_current:
                    reason = "重试 IFC 需要当前版本已人工确认"
                    gate_id = "human_confirmation_gate"
                elif not delivery.get("receipt"):
                    reason = "缺少可复用的宿主回执，请先执行导出"
                    gate_id = "delivery_gate"

            if reason is not None:
                forbidden.append(ForbiddenAction(action=action, reason=reason, gate_id=gate_id))
            else:
                allowed.append(action)

        return ActionPolicySnapshot(
            allowed_actions=tuple(allowed),
            forbidden_actions=tuple(forbidden),
            required_human_actions=tuple(required_human),
            can_claim_success=bool(has_candidate and executable and not blocking and not has_lock_conflicts),
            mandate_id=mandate.mandate_id if mandate else None,
            requirement_revision=req_rev,
            candidate_sha256=cand_sha,
        )


# ---------- H-7 ToolGateway ----------


class ToolGatewayResult(BaseModel):
    """ToolGateway 标准化结果（双视图 + 计时 + 幂等回放标记 + 门禁凭证）。"""

    model_config = ConfigDict(frozen=True)

    tool_name: str
    status: Literal["ok", "denied", "error", "timeout", "idempotent_replay"]
    llm_view: str
    ui_view: dict[str, Any] = Field(default_factory=dict)
    duration_ms: int = 0
    idempotency_key: str | None = None
    gate_receipt: dict[str, Any] | None = None


class ToolGateway:
    """统一工具网关：参数 Schema 校验 → Mandate 校验 → 幂等缓存 → 单步超时 → 审计标准化。"""

    def __init__(self, *, run_context: RunContext | None = None) -> None:
        self._ctx = run_context
        self._handlers: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {}
        self._schemas: dict[str, type[BaseModel] | None] = {}
        self._timeouts: dict[str, float] = {}
        self._write_tools: set[str] = set()
        self._idem_cache: dict[str, ToolGatewayResult] = {}
        self._lock = threading.Lock()
        self._audit_log: list[dict[str, Any]] = []

    def register(
        self,
        name: str,
        handler: Callable[[dict[str, Any]], dict[str, Any]],
        *,
        arg_model: type[BaseModel] | None = None,
        timeout_s: float = 90.0,
        writes_host: bool = False,
    ) -> None:
        self._handlers[name] = handler
        self._schemas[name] = arg_model
        self._timeouts[name] = max(1.0, float(timeout_s))
        if writes_host:
            self._write_tools.add(name)

    def audit_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            return list(self._audit_log)

    def invoke(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        mandate: ExecutionMandate | None = None,
        idempotency_key: str | None = None,
        timeout_s: float | None = None,
    ) -> ToolGatewayResult:
        started = time.perf_counter()
        raw_args = dict(args or {})
        effective_mandate = mandate or (self._ctx.mandate if self._ctx else None)

        if name not in self._handlers:
            return self._record_audit(
                ToolGatewayResult(
                    tool_name=name,
                    status="denied",
                    llm_view=f"工具 {name} 未在 ToolGateway 注册。",
                    ui_view={"error_code": "TOOL_NOT_REGISTERED"},
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            )

        # 1. Mandate 权限检查
        if effective_mandate is not None:
            if name in self._write_tools and not effective_mandate.can_write_host:
                receipt = GateReceipt(
                    gate_id="tool_gateway_mandate",
                    stage="runtime",
                    verdict=GateVerdict.BLOCK,
                    reason=f"ExecutionMandate 拒绝工具 {name} 执行宿主写操作（depth={effective_mandate.depth}）。",
                )
                return self._record_audit(
                    ToolGatewayResult(
                        tool_name=name,
                        status="denied",
                        llm_view=receipt.reason,
                        ui_view={"error_code": "MANDATE_HOST_WRITE_DENIED"},
                        duration_ms=int((time.perf_counter() - started) * 1000),
                        gate_receipt=receipt.model_dump(mode="json"),
                    )
                )
            if name in {"read", "write", "edit", "bash", "mcp_call", "vision_check", "subagent", "deliver"} and name not in effective_mandate.allowed_tools:
                receipt = GateReceipt(
                    gate_id="tool_gateway_mandate",
                    stage="runtime",
                    verdict=GateVerdict.BLOCK,
                    reason=f"工具 {name} 不在当前 ExecutionMandate 允许列表内。",
                )
                return self._record_audit(
                    ToolGatewayResult(
                        tool_name=name,
                        status="denied",
                        llm_view=receipt.reason,
                        ui_view={"error_code": "MANDATE_TOOL_DENIED"},
                        duration_ms=int((time.perf_counter() - started) * 1000),
                        gate_receipt=receipt.model_dump(mode="json"),
                    )
                )

        # 2. Schema 校验
        schema_cls = self._schemas.get(name)
        if schema_cls is not None:
            try:
                validated = schema_cls.model_validate(raw_args)
                raw_args = validated.model_dump(mode="json")
            except Exception as exc:
                return self._record_audit(
                    ToolGatewayResult(
                        tool_name=name,
                        status="denied",
                        llm_view=f"工具 {name} 参数 Schema 校验失败：{exc}",
                        ui_view={"error_code": "SCHEMA_VALIDATION_FAILED", "detail": str(exc)},
                        duration_ms=int((time.perf_counter() - started) * 1000),
                    )
                )

        # 3. 预算与截止时间检查
        if self._ctx is not None:
            try:
                self._ctx.check_deadline()
                self._ctx.ledger.check_budget()
            except BudgetExceededError as exc:
                return self._record_audit(
                    ToolGatewayResult(
                        tool_name=name,
                        status="denied",
                        llm_view=f"预算/超时阻断：{exc}",
                        ui_view={"error_code": "BUDGET_EXCEEDED", "detail": str(exc)},
                        duration_ms=int((time.perf_counter() - started) * 1000),
                    )
                )

        # 4. 幂等重放
        if idempotency_key:
            with self._lock:
                cached = self._idem_cache.get(f"{name}:{idempotency_key}")
            if cached is not None:
                return cached.model_copy(update={"status": "idempotent_replay", "duration_ms": 0})

        # 5. 单步有界超时执行
        eff_timeout = float(timeout_s) if timeout_s is not None else self._timeouts.get(name, 90.0)
        handler = self._handlers[name]
        try:
            with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(handler, raw_args)
                output = future.result(timeout=eff_timeout)
        except concurrent.futures.TimeoutError:
            return self._record_audit(
                ToolGatewayResult(
                    tool_name=name,
                    status="timeout",
                    llm_view=f"工具 {name} 执行超过单步超时上限 ({eff_timeout:.0f}s)。",
                    ui_view={"error_code": "TOOL_TIMEOUT", "timeout_s": eff_timeout},
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    idempotency_key=idempotency_key,
                )
            )
        except Exception as exc:
            return self._record_audit(
                ToolGatewayResult(
                    tool_name=name,
                    status="error",
                    llm_view=f"工具 {name} 执行失败：{exc}",
                    ui_view={"error_code": "TOOL_ERROR", "detail": str(exc)},
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    idempotency_key=idempotency_key,
                )
            )

        ui_view = output if isinstance(output, dict) else {"value": output}
        llm_view = str(ui_view.get("llm_view") or json.dumps(ui_view, ensure_ascii=False)[:4000])
        res = ToolGatewayResult(
            tool_name=name,
            status="ok",
            llm_view=llm_view,
            ui_view=ui_view,
            duration_ms=int((time.perf_counter() - started) * 1000),
            idempotency_key=idempotency_key,
        )
        if idempotency_key:
            with self._lock:
                self._idem_cache[f"{name}:{idempotency_key}"] = res
        return self._record_audit(res)

    def _record_audit(self, result: ToolGatewayResult) -> ToolGatewayResult:
        with self._lock:
            self._audit_log.append(
                {
                    "at": _utc_now(),
                    "tool_name": result.tool_name,
                    "status": result.status,
                    "duration_ms": result.duration_ms,
                    "idempotency_key": result.idempotency_key,
                }
            )
        return result


# ---------- H-10 轻量 Intent-Receipt 状态机 + H-12 被动核对 ----------


SideEffectKind = Literal["host_export", "ifc_delivery", "experience_s2_activate"]
IntentStatus = Literal["intent", "dispatched", "verified", "failed", "needs_reconcile"]


class SideEffectIntent(BaseModel):
    """三类真实外部副作用的轻量持久账本条目（替代重型 Outbox 队列）。"""

    model_config = ConfigDict(frozen=True)

    intent_id: str = Field(default_factory=lambda: f"int-{uuid4().hex[:12]}")
    idempotency_key: str
    effect_kind: SideEffectKind
    session_id: str
    run_id: str | None = None
    revision: int = 1
    candidate_sha256: str = ""
    target: str = ""
    owner_instance: str = ""
    status: IntentStatus = "intent"
    receipt: dict[str, Any] = Field(default_factory=dict)
    error: str | None = None
    created_at: str = Field(default_factory=_utc_now)
    updated_at: str = Field(default_factory=_utc_now)


class IntentReceiptLedger:
    """单机只增不改 Intent-Receipt 账本 + 启动/按需被动核对（H-10 + H-12）。"""

    def __init__(self, root: Path, *, owner_instance: str | None = None) -> None:
        self.root = Path(root)
        self.owner_instance = owner_instance or uuid4().hex
        self._lock = threading.RLock()

    @property
    def _ledger_path(self) -> Path:
        return self.root / "intent_receipts.jsonl"

    @staticmethod
    def make_idempotency_key(
        *,
        session_id: str,
        revision: int,
        candidate_sha256: str,
        effect_kind: SideEffectKind,
        target: str,
    ) -> str:
        return canonical_sha256(
            {
                "session_id": session_id,
                "revision": int(revision),
                "candidate_sha256": candidate_sha256,
                "effect_kind": effect_kind,
                "target": target,
            }
        )[:32]

    def _append(self, record: SideEffectIntent) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        with self._ledger_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record.model_dump(mode="json"), ensure_ascii=False) + "\n")

    def latest_by_id(self) -> dict[str, SideEffectIntent]:
        with self._lock:
            if not self._ledger_path.is_file():
                return {}
            latest: dict[str, SideEffectIntent] = {}
            for raw in self._ledger_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line:
                    continue
                try:
                    item = SideEffectIntent.model_validate(json.loads(line))
                    latest[item.intent_id] = item
                except Exception:
                    continue
            return latest

    def find_by_idempotency_key(self, idempotency_key: str) -> SideEffectIntent | None:
        for item in reversed(list(self.latest_by_id().values())):
            if item.idempotency_key == idempotency_key:
                return item
        return None

    def record_intent(
        self,
        *,
        effect_kind: SideEffectKind,
        session_id: str,
        revision: int,
        candidate_sha256: str,
        target: str,
        run_id: str | None = None,
    ) -> tuple[SideEffectIntent, bool]:
        """先持久化 intent；若同幂等键已 verified 则直接幂等返回 (record, True)。"""
        idem = self.make_idempotency_key(
            session_id=session_id,
            revision=revision,
            candidate_sha256=candidate_sha256,
            effect_kind=effect_kind,
            target=target,
        )
        with self._lock:
            existing = self.find_by_idempotency_key(idem)
            if existing is not None and existing.status == "verified":
                return existing, True
            if existing is not None and existing.status in {"intent", "dispatched", "needs_reconcile"}:
                raise RuntimeError(
                    f"副作用 {effect_kind}({target}) 存在未结算 intent={existing.intent_id} "
                    f"(status={existing.status})，禁止盲目重复执行；请先核对宿主/工件回执。"
                )
            intent = SideEffectIntent(
                idempotency_key=idem,
                effect_kind=effect_kind,
                session_id=session_id,
                run_id=run_id,
                revision=revision,
                candidate_sha256=candidate_sha256,
                target=target,
                owner_instance=self.owner_instance,
                status="intent",
            )
            self._append(intent)
            return intent, False

    def mark_dispatched(self, intent_id: str) -> SideEffectIntent:
        with self._lock:
            cur = self.latest_by_id().get(intent_id)
            if cur is None:
                raise KeyError(f"未知 intent_id: {intent_id}")
            updated = cur.model_copy(update={"status": "dispatched", "updated_at": _utc_now()})
            self._append(updated)
            return updated

    def mark_verified(self, intent_id: str, receipt: dict[str, Any]) -> SideEffectIntent:
        with self._lock:
            cur = self.latest_by_id().get(intent_id)
            if cur is None:
                raise KeyError(f"未知 intent_id: {intent_id}")
            updated = cur.model_copy(
                update={"status": "verified", "receipt": deepcopy(receipt), "error": None, "updated_at": _utc_now()}
            )
            self._append(updated)
            return updated

    def mark_failed(self, intent_id: str, error: str, *, receipt: dict[str, Any] | None = None) -> SideEffectIntent:
        with self._lock:
            cur = self.latest_by_id().get(intent_id)
            if cur is None:
                raise KeyError(f"未知 intent_id: {intent_id}")
            updated = cur.model_copy(
                update={
                    "status": "failed",
                    "error": str(error)[:1000],
                    "receipt": deepcopy(receipt or {}),
                    "updated_at": _utc_now(),
                }
            )
            self._append(updated)
            return updated

    def reconcile_orphaned_intents(self) -> list[SideEffectIntent]:
        """H-12 被动核对：重启后把旧进程遗留的 intent/dispatched 标记为 needs_reconcile，防重复写宿主。"""
        with self._lock:
            reconciled: list[SideEffectIntent] = []
            for item in self.latest_by_id().values():
                if item.status in {"intent", "dispatched"} and item.owner_instance != self.owner_instance:
                    marked = item.model_copy(
                        update={
                            "status": "needs_reconcile",
                            "error": "进程重启前副作用尚未收到终态回执，需人工/读回核对后决定是否重试。",
                            "updated_at": _utc_now(),
                        }
                    )
                    self._append(marked)
                    reconciled.append(marked)
            return reconciled


# ---------- A-1~A-7 + H-6 RunController & Best-of-N Sandbox Branching ----------


class DecisionSummary(BaseModel):
    """A-5 结构化决策摘要（不暴露原始隐式推理）。"""

    model_config = ConfigDict(frozen=True)

    step: int
    selected_action: str
    rationale: str = Field(min_length=1, max_length=600)
    evidence_refs: tuple[str, ...] = ()
    expected_outcome: str = Field(default="", max_length=400)
    allowed_by_policy: bool = True
    at: str = Field(default_factory=_utc_now)


class SandboxBranchResult(BaseModel):
    """Verifier-Guided Best-of-N 沙箱并行分支评分结果。"""

    model_config = ConfigDict(frozen=True)

    branch_id: str
    strategy: str
    executable: bool
    blocking_count: int
    total_cost_score: float
    patch_count: int
    candidate_sha256: str
    candidate: dict[str, Any]
    validation: dict[str, Any]
    patches: list[dict[str, Any]] = Field(default_factory=list)


def fork_sandbox_candidates(
    state: dict[str, Any],
    *,
    validator: Callable[[dict[str, Any], dict[str, Any] | None], dict[str, Any]],
    branches: list[tuple[str, list[dict[str, Any]]]],
    max_branches: int = 3,
) -> dict[str, Any]:
    """A-6 Verifier-Guided Best-of-N 沙箱并行探索：不写宿主、不激活经验，按确定性帕累托字典序选优。"""
    from openbimagent.server.municipal_workflow import _at, _replace
    from openbimagent.utility.candidate import compute_engineering_cost

    base_candidate = deepcopy(state.get("candidate") or {})
    rule_context = state.get("rule_context")
    locks = [item for item in (state.get("locks") or []) if isinstance(item, dict)]
    locked_paths = {str(item.get("path")) for item in locks if item.get("path")}

    scored: list[SandboxBranchResult] = []
    rejected: list[dict[str, Any]] = []

    for idx, (strategy, patches) in enumerate(branches[: max(1, min(max_branches, 4))]):
        branch_id = f"branch-{idx + 1}"
        cand = deepcopy(base_candidate)
        lock_violation: str | None = None
        apply_err: str | None = None
        for patch in patches:
            path = str(patch.get("path") or "")
            if path in locked_paths:
                lock_violation = f"分支 {strategy} 试图修改已锁定路径 {path}"
                break
            try:
                if "old_value" in patch and _at(cand, path) != patch["old_value"]:
                    apply_err = f"路径 {path} 旧值不匹配"
                    break
                _replace(cand, path, patch.get("value"))
            except Exception as exc:
                apply_err = str(exc)
                break
        if lock_violation or apply_err:
            rejected.append({"branch_id": branch_id, "strategy": strategy, "reason": lock_violation or apply_err})
            continue
        val = validator(cand, rule_context)
        blocking = blocking_issue_identities(val)
        try:
            cost = float(compute_engineering_cost(cand).get("total_cost_score") or 0.0)
        except Exception:
            cost = 0.0
        scored.append(
            SandboxBranchResult(
                branch_id=branch_id,
                strategy=strategy,
                executable=bool(val.get("executable", False)) and len(blocking) == 0,
                blocking_count=len(blocking),
                total_cost_score=round(cost, 3),
                patch_count=len(patches),
                candidate_sha256=canonical_sha256(cand),
                candidate=cand,
                validation=val,
                patches=deepcopy(patches),
            )
        )

    # 严格帕累托字典序：1. 可执行优先  2. 阻断项最少  3. 造价最低  4. 改动最少
    scored.sort(key=lambda item: (0 if item.executable else 1, item.blocking_count, item.total_cost_score, item.patch_count))
    winner = scored[0] if scored else None
    return {
        "winner": winner.model_dump(mode="json") if winner else None,
        "ranked_branches": [item.model_dump(mode="json") for item in scored],
        "rejected_branches": rejected,
    }


def build_cache_friendly_agent_prompt(
    *,
    static_system_prefix: str,
    goal: str,
    municipal_state: dict[str, Any] | None,
    policy: ActionPolicySnapshot,
    run_context: RunContext,
    experience_hints: list[dict[str, Any]] | None = None,
) -> tuple[str, dict[str, Any]]:
    """Prefix-Cache 友好分层 + 外部进度账本（Anthropic 长程 Harness 实践）。

    - 返回 (immutable_system_prefix, dynamic_state_frame)，保证系统前缀跨轮字节级不变以命中 Prefix Cache；
    - 动态工程态（未解决违规、锁、预算、合法/禁止动作、经验提示）紧凑外置到最新帧尾部。
    """
    state = municipal_state if isinstance(municipal_state, dict) else {}
    validation = state.get("validation") if isinstance(state.get("validation"), dict) else {}
    blocking = blocking_issue_identities(validation) if validation else {}
    ledger_frame = run_context.update_progress_ledger(
        goal=goal,
        revision=state.get("revision"),
        requirement_revision=state.get("requirement_revision", run_context.spec.requirement_revision),
        candidate_sha256=state.get("candidate_sha256"),
        executable=bool(validation.get("executable", False)),
        blocking_count=len(blocking),
        locked_paths=[item.get("path") for item in (state.get("locks") or []) if isinstance(item, dict)],
        allowed_actions=list(policy.allowed_actions),
        forbidden_actions=[{"action": f.action, "reason": f.reason} for f in policy.forbidden_actions],
        required_human_actions=list(policy.required_human_actions),
        experience_hints=experience_hints or [],
    )
    return static_system_prefix, ledger_frame


class RunController:
    """H-6 受控自主决策运行控制器：模型提出动作，PolicyEngine + 确定性门禁裁决执行与终态。"""

    def __init__(
        self,
        *,
        policy_engine: PolicyEngine | None = None,
        gateway: ToolGateway | None = None,
    ) -> None:
        self.policy_engine = policy_engine or PolicyEngine()
        self.gateway = gateway or ToolGateway()

    def run_controlled_loop(
        self,
        *,
        ctx: RunContext,
        goal: str,
        initial_state: dict[str, Any],
        propose_action: Callable[[dict[str, Any], ActionPolicySnapshot, int], dict[str, Any]],
        execute_action: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]],
    ) -> dict[str, Any]:
        """受控自主主循环：每步过 PolicyEngine + 防退化门 + 双级停滞门 + Stop-Gate + 预算上限。"""
        state = deepcopy(initial_state)
        step_limit = ctx.spec.limits.effective_step_limit(complex_task=ctx.spec.complex_task)
        decisions: list[dict[str, Any]] = []
        receipts: list[dict[str, Any]] = []
        no_progress_steps = 0
        stop_no_progress = 0
        tried_operators: list[str] = []
        terminal_status: Literal["completed", "blocked", "failed", "cancelled"] = "blocked"
        terminal_reason = "达到最大决策步数仍未通过全部确定性门禁"

        with run_context_scope(ctx):
            for step in range(1, step_limit + 1):
                if ctx.cancel_event.is_set():
                    terminal_status = "cancelled"
                    terminal_reason = "用户取消运行"
                    break
                try:
                    ctx.check_deadline()
                    ctx.ledger.check_budget()
                except BudgetExceededError as exc:
                    terminal_status = "blocked"
                    terminal_reason = str(exc)
                    break

                policy = self.policy_engine.evaluate(
                    state,
                    mandate=ctx.mandate,
                    offline=ctx.spec.is_offline(),
                    allow_experience_read=ctx.spec.allow_experience_read,
                )
                proposal = propose_action(deepcopy(state), policy, step) or {}
                action = str(proposal.get("action") or "stop").strip()
                action_args = dict(proposal.get("args") or {})
                rationale = str(proposal.get("rationale") or f"step {step} 选择 {action}").strip()

                allowed_by_policy = action in policy.allowed_actions
                summary = DecisionSummary(
                    step=step,
                    selected_action=action,
                    rationale=rationale,
                    evidence_refs=tuple(str(x) for x in (proposal.get("evidence_refs") or ())),
                    expected_outcome=str(proposal.get("expected_outcome") or ""),
                    allowed_by_policy=allowed_by_policy,
                )
                decisions.append(summary.model_dump(mode="json"))

                if not allowed_by_policy:
                    forb = next((f for f in policy.forbidden_actions if f.action == action), None)
                    deny_receipt = GateReceipt(
                        gate_id=forb.gate_id if forb else "policy_engine",
                        stage="runtime",
                        verdict=GateVerdict.BLOCK,
                        candidate_sha256=state.get("candidate_sha256"),
                        requirement_revision=state.get("requirement_revision"),
                        reason=forb.reason if forb else f"动作 {action} 不在当前合法动作集合内。",
                    )
                    receipts.append(deny_receipt.model_dump(mode="json"))
                    no_progress_steps += 1
                    stag, stag_receipt = evaluate_stagnation_gate(
                        no_progress_steps,
                        soft_limit=ctx.spec.limits.soft_stagnation_steps,
                        hard_limit=ctx.spec.limits.hard_stagnation_steps,
                        tried_operators=tuple(tried_operators),
                    )
                    receipts.append(stag_receipt.model_dump(mode="json"))
                    if stag == "hard_escalate":
                        terminal_status = "blocked"
                        terminal_reason = stag_receipt.reason
                        break
                    continue

                if action == "escalate":
                    terminal_status = "blocked"
                    terminal_reason = rationale or "模型主动请求人工升级"
                    break

                if action == "stop":
                    conv_ok, conv_receipt = evaluate_convergence_gate(
                        state.get("validation"),
                        state.get("visual"),
                        candidate_sha256=state.get("candidate_sha256"),
                        requirement_revision=state.get("requirement_revision"),
                    )
                    receipts.append(conv_receipt.model_dump(mode="json"))
                    if conv_ok:
                        terminal_status = "completed"
                        terminal_reason = "确定性工程门禁与跨模态校验全部通过"
                        break
                    stop_no_progress += 1
                    sg_decision, sg_receipt = evaluate_stop_gate_policy(
                        stop_no_progress,
                        max_no_progress=ctx.spec.limits.stop_gate_max_no_progress,
                        feedback=conv_receipt.reason,
                        candidate_sha256=state.get("candidate_sha256"),
                        requirement_revision=state.get("requirement_revision"),
                    )
                    receipts.append(sg_receipt.model_dump(mode="json"))
                    if sg_decision == "escalate":
                        terminal_status = "blocked"
                        terminal_reason = sg_receipt.reason
                        break
                    continue

                before_blocking = blocking_issue_identities(state.get("validation"))
                before_val = deepcopy(state.get("validation"))
                next_state = execute_action(action, action_args, deepcopy(state))
                if isinstance(next_state, dict) and isinstance(next_state.get("validation"), dict):
                    ok_mono, mono_receipt = evaluate_monotonic_rollback_gate(
                        before_val,
                        next_state.get("validation"),
                        source="visual" if action == "visual_critic" else "automatic",
                        candidate_sha256=next_state.get("candidate_sha256"),
                        requirement_revision=next_state.get("requirement_revision"),
                    )
                    receipts.append(mono_receipt.model_dump(mode="json"))
                    if not ok_mono:
                        no_progress_steps += 1
                        tried_operators.append(action)
                    else:
                        after_blocking = blocking_issue_identities(next_state.get("validation"))
                        improved = len(after_blocking) < len(before_blocking) or (
                            bool(next_state["validation"].get("executable")) and not bool((before_val or {}).get("executable"))
                        )
                        state = next_state
                        if improved:
                            no_progress_steps = 0
                            stop_no_progress = 0
                        else:
                            no_progress_steps += 1
                            tried_operators.append(action)
                else:
                    no_progress_steps += 1
                    tried_operators.append(action)

                stag, stag_receipt = evaluate_stagnation_gate(
                    no_progress_steps,
                    soft_limit=ctx.spec.limits.soft_stagnation_steps,
                    hard_limit=ctx.spec.limits.hard_stagnation_steps,
                    tried_operators=tuple(tried_operators),
                    candidate_sha256=state.get("candidate_sha256"),
                    requirement_revision=state.get("requirement_revision"),
                )
                if stag != "continue":
                    receipts.append(stag_receipt.model_dump(mode="json"))
                if stag == "hard_escalate":
                    terminal_status = "blocked"
                    terminal_reason = stag_receipt.reason
                    break

        finished_attempt = ctx.attempt.finish(terminal_status, terminal_reason=terminal_reason)
        ctx.attempt = finished_attempt
        ctx.attempts_history[-1] = finished_attempt
        return {
            "run_id": ctx.spec.run_id,
            "attempt": finished_attempt.model_dump(mode="json"),
            "terminal_status": terminal_status,
            "terminal_reason": terminal_reason,
            "decisions": decisions,
            "gate_receipts": receipts,
            "budget": ctx.ledger.snapshot(),
            "state": state,
        }
