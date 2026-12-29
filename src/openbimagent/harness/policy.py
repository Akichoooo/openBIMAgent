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
import contextvars
import inspect
import json
import threading
import time
from collections.abc import Callable, Sequence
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
    can_claim_success,
    evaluate_completion_gate,
    evaluate_convergence_gate,
    evaluate_monotonic_rollback_gate,
    evaluate_stagnation_gate,
    evaluate_stop_gate_policy,
)
from openbimagent.harness.policy_rules import (
    ActionPolicyRule,
    ActionRuleContext,
    ForbiddenAction,
    default_action_policy_rules,
)
from openbimagent.harness.spec import (
    BudgetExceededError,
    CandidateEvidenceReceipt,
    ExecutionMandate,
    OfflineModeViolationError,
    RunContext,
    canonical_sha256,
    run_context_scope,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


# ---------- H-5 PolicyEngine ----------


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
    """确定性策略引擎：组合多态 ActionPolicyRule 评估当前状态与授权，绝不信任模型自报状态。"""

    def __init__(self, *, rules: Sequence[ActionPolicyRule] | None = None) -> None:
        raw_rules = list(rules) if rules is not None else list(default_action_policy_rules())
        self._rules: tuple[ActionPolicyRule, ...] = tuple(
            sorted(raw_rules, key=lambda r: (r.priority, r.rule_id))
        )

    @property
    def rules(self) -> tuple[ActionPolicyRule, ...]:
        return self._rules

    def with_rule(self, rule: ActionPolicyRule) -> "PolicyEngine":
        """开闭原则扩展点：返回加入/替换同 rule_id 规则的新 PolicyEngine 实例。"""
        merged = [r for r in self._rules if r.rule_id != rule.rule_id]
        merged.append(rule)
        return PolicyEngine(rules=merged)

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
        pending_locks = tuple(
            item for item in (state.get("pending_lock_resolutions") or []) if isinstance(item, dict)
        )
        has_lock_conflicts = any(item.get("status") == "conflict_requires_human" for item in pending_locks)
        req_rev = int(state.get("requirement_revision", 1)) if state else 1
        cand_sha = str(state.get("candidate_sha256") or "") or None

        required_human: list[str] = []
        if has_lock_conflicts or pending_locks:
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

        ctx = ActionRuleContext(
            state=state,
            validation=validation,
            has_candidate=has_candidate,
            executable=executable,
            blocking_count=len(blocking),
            confirmed_current=confirmed_current,
            delivery=delivery,
            delivery_running=delivery_running,
            pending_locks=pending_locks,
            has_lock_conflicts=has_lock_conflicts,
            requirement_revision=req_rev,
            candidate_sha256=cand_sha,
            mandate=mandate,
            mandate_valid=mandate_valid,
            mandate_reason=mandate_reason,
            offline=offline,
            allow_experience_read=allow_experience_read,
        )

        allowed: list[str] = []
        forbidden: list[ForbiddenAction] = []
        for action in ALL_MUNICIPAL_ACTIONS:
            verdict: ForbiddenAction | None = None
            for rule in self._rules:
                try:
                    verdict = rule.check(action, ctx)
                except Exception as exc:  # fail-closed：策略规则异常一律视作禁止
                    verdict = ForbiddenAction(
                        action=action,
                        reason=f"策略规则 {getattr(rule, 'rule_id', 'unknown')} 执行异常（fail-closed）：{exc}",
                        gate_id="policy_engine",
                    )
                if verdict is not None:
                    break
            if verdict is not None:
                forbidden.append(verdict)
            else:
                allowed.append(action)

        return ActionPolicySnapshot(
            allowed_actions=tuple(allowed),
            forbidden_actions=tuple(forbidden),
            required_human_actions=tuple(required_human),
            can_claim_success=can_claim_success(
                state,
                mandate=mandate,
                require_visual=True,
                require_human_confirmation=False,
                require_delivery=False,
            ),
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
        handler: Callable[..., dict[str, Any]],
        *,
        arg_model: type[BaseModel] | None = None,
        timeout_s: float = 90.0,
        writes_host: bool = False,
    ) -> None:
        self._handlers[name] = handler
        self._schemas[name] = arg_model
        self._timeouts[name] = max(0.005, float(timeout_s))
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
        cancel_event: threading.Event | None = None,
        run_context: RunContext | None = None,
    ) -> ToolGatewayResult:
        started = time.perf_counter()
        raw_args = dict(args or {})
        active_ctx = run_context or self._ctx
        effective_mandate = mandate or (active_ctx.mandate if active_ctx else None)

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
            if name.startswith("action:"):
                act_name = name.split(":", 1)[1]
                if act_name not in effective_mandate.allowed_actions:
                    receipt = GateReceipt(
                        gate_id="tool_gateway_mandate",
                        stage="runtime",
                        verdict=GateVerdict.BLOCK,
                        reason=f"ExecutionMandate 拒绝控制器动作 {act_name}（depth={effective_mandate.depth}）。",
                    )
                    return self._record_audit(
                        ToolGatewayResult(
                            tool_name=name,
                            status="denied",
                            llm_view=receipt.reason,
                            ui_view={"error_code": "MANDATE_ACTION_DENIED"},
                            duration_ms=int((time.perf_counter() - started) * 1000),
                            gate_receipt=receipt.model_dump(mode="json"),
                        )
                    )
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

        # 3. 预算、截止时间与取消信号检查
        parent_cancel = cancel_event or (active_ctx.cancel_event if active_ctx else None)
        if parent_cancel is not None and parent_cancel.is_set():
            return self._record_audit(
                ToolGatewayResult(
                    tool_name=name,
                    status="denied",
                    llm_view=f"运行已取消，拒绝执行工具 {name}。",
                    ui_view={"error_code": "CANCELLED"},
                    duration_ms=int((time.perf_counter() - started) * 1000),
                )
            )
        if active_ctx is not None:
            try:
                active_ctx.check_deadline()
                active_ctx.ledger.check_budget()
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

        # 5. 非阻塞超时 + 显式 contextvars/RunContext 透传 + 协作取消 + 迟到回执登记
        eff_timeout = max(0.005, float(timeout_s) if timeout_s is not None else self._timeouts.get(name, 90.0))
        handler = self._handlers[name]
        step_cancel = threading.Event()
        if parent_cancel is not None and parent_cancel.is_set():
            step_cancel.set()

        captured_ctx = contextvars.copy_context()
        bound_run_ctx = active_ctx
        writes_host = name in self._write_tools

        def _call_handler() -> Any:
            try:
                sig = inspect.signature(handler)
                accepts_cancel = "cancel_event" in sig.parameters
            except (TypeError, ValueError):
                accepts_cancel = False

            def _exec() -> Any:
                if accepts_cancel:
                    return handler(raw_args, cancel_event=step_cancel)
                return handler(raw_args)

            if bound_run_ctx is not None:
                with run_context_scope(bound_run_ctx):
                    return _exec()
            return _exec()

        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1, thread_name_prefix="openbim-toolgw")
        future = pool.submit(captured_ctx.run, _call_handler)
        try:
            output = future.result(timeout=eff_timeout)
        except concurrent.futures.TimeoutError:
            # 立即触发协作取消并以 wait=False 释放主线程，绝不阻塞等待慢/卡死工作线程
            step_cancel.set()
            pool.shutdown(wait=False, cancel_futures=True)

            def _on_late_done(fut: concurrent.futures.Future[Any]) -> None:
                late_err: str | None = None
                try:
                    fut.result()
                except Exception as exc:  # noqa: BLE001
                    late_err = f"{type(exc).__name__}: {exc}"
                with self._lock:
                    self._audit_log.append(
                        {
                            "at": _utc_now(),
                            "tool_name": name,
                            "status": "late_receipt",
                            "idempotency_key": idempotency_key,
                            "writes_host": writes_host,
                            "reconcile_required": writes_host,
                            "late_error": late_err,
                        }
                    )

            future.add_done_callback(_on_late_done)
            return self._record_audit(
                ToolGatewayResult(
                    tool_name=name,
                    status="timeout",
                    llm_view=(
                        f"工具 {name} 执行超过单步超时上限 ({eff_timeout:.3g}s)，已停止等待并发送协作取消；"
                        "注意：超时不代表外部副作用已回滚，如涉及宿主写入须对账核实。"
                    ),
                    ui_view={
                        "error_code": "TOOL_TIMEOUT",
                        "timeout_s": eff_timeout,
                        "cancel_signaled": True,
                        "side_effect_unconfirmed": writes_host,
                    },
                    duration_ms=int((time.perf_counter() - started) * 1000),
                    idempotency_key=idempotency_key,
                )
            )
        except Exception as exc:
            pool.shutdown(wait=False)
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
        else:
            pool.shutdown(wait=False)

        ui_view = output if isinstance(output, dict) else {"value": output}
        llm_view = str(ui_view.get("llm_view") or json.dumps(ui_view, ensure_ascii=False, default=str)[:4000])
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


def _json_pointer_tokens(path: str) -> list[str]:
    if not isinstance(path, str) or not path.startswith("/") or path == "/":
        raise ValueError(f"参数路径无效：{path!r}")
    return [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]


def _json_pointer_get(doc: Any, path: str) -> Any:
    cur = doc
    for key in _json_pointer_tokens(path):
        cur = cur[int(key)] if isinstance(cur, list) else cur[key]
    return cur


def _json_pointer_set(doc: Any, path: str, replacement: Any) -> None:
    keys = _json_pointer_tokens(path)
    parent = doc
    for key in keys[:-1]:
        parent = parent[int(key)] if isinstance(parent, list) else parent[key]
    last = int(keys[-1]) if isinstance(parent, list) else keys[-1]
    parent[last] = deepcopy(replacement)


def fork_sandbox_candidates(
    state: dict[str, Any],
    *,
    validator: Callable[[dict[str, Any], dict[str, Any] | None], dict[str, Any]],
    branches: list[tuple[str, list[dict[str, Any]]]],
    max_branches: int = 3,
    cost_evaluator: Callable[[dict[str, Any]], dict[str, Any] | float] | None = None,
) -> dict[str, Any]:
    """A-6 Verifier-Guided Best-of-N 沙箱并行探索：不写宿主、不激活经验，按确定性帕累托字典序选优。"""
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
                if "old_value" in patch and _json_pointer_get(cand, path) != patch["old_value"]:
                    apply_err = f"路径 {path} 旧值不匹配"
                    break
                _json_pointer_set(cand, path, patch.get("value"))
            except Exception as exc:
                apply_err = str(exc)
                break
        if lock_violation or apply_err:
            rejected.append({"branch_id": branch_id, "strategy": strategy, "reason": lock_violation or apply_err})
            continue
        val = validator(cand, rule_context)
        blocking = blocking_issue_identities(val)
        cost = 0.0
        if cost_evaluator is not None:
            try:
                raw_cost = cost_evaluator(cand)
                cost = float(raw_cost.get("total_cost_score") or 0.0) if isinstance(raw_cost, dict) else float(raw_cost)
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


_ACTIVE_CONTROLLER_EXECUTOR: contextvars.ContextVar[
    Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]] | None
] = contextvars.ContextVar("openbimagent_controller_executor", default=None)


def _dispatch_controller_action(payload: dict[str, Any]) -> dict[str, Any]:
    executor = _ACTIVE_CONTROLLER_EXECUTOR.get()
    if executor is None:
        raise RuntimeError("RunController 缺少活动动作执行器上下文")
    act = str(payload["action"])
    args = dict(payload.get("action_args") or {})
    state = deepcopy(payload["state"])
    next_state = executor(act, args, state)
    return {"llm_view": f"action:{act} executed", "next_state": next_state}


class RunController:
    """H-6 受控自主决策运行控制器：模型提出动作，PolicyEngine + ToolGateway + 确定性门禁裁决执行与终态。"""

    def __init__(
        self,
        *,
        policy_engine: PolicyEngine | None = None,
        gateway: ToolGateway | None = None,
    ) -> None:
        self.policy_engine = policy_engine or PolicyEngine()
        self.gateway = gateway or ToolGateway()

    @staticmethod
    def _ensure_action_registered(gw: ToolGateway, action: str, *, timeout_s: float) -> str:
        tool_name = f"action:{action}"
        if tool_name not in gw._handlers:
            gw.register(
                tool_name,
                _dispatch_controller_action,
                timeout_s=timeout_s,
                writes_host=(action == "export_host"),
            )
        return tool_name

    @staticmethod
    def _mint_evidence_receipt_if_verified(
        state: dict[str, Any],
        *,
        ctx: RunContext,
    ) -> CandidateEvidenceReceipt | None:
        """若当前状态经确定性 + 跨模态视觉双核验通过，针对精确候选哈希签发 CandidateEvidenceReceipt。"""
        candidate = state.get("candidate")
        validation = state.get("validation")
        visual = state.get("visual")
        if not isinstance(candidate, dict) or not isinstance(validation, dict):
            return None
        cand_sha = str(state.get("candidate_sha256") or "") or canonical_sha256(candidate)
        req_rev = int(state.get("requirement_revision", ctx.spec.requirement_revision))
        ok_conv, _ = evaluate_convergence_gate(
            validation,
            visual,
            candidate_sha256=cand_sha,
            requirement_revision=req_rev,
            require_visual=True,
        )
        if not ok_conv or not isinstance(visual, dict):
            return None
        return CandidateEvidenceReceipt(
            run_id=ctx.spec.run_id,
            attempt_id=ctx.attempt.attempt_id,
            requirement_revision=req_rev,
            candidate_sha256=cand_sha,
            rule_context_sha256=validation.get("rule_context_sha256"),
            validation_sha256=canonical_sha256(validation),
            visual_sha256=canonical_sha256(visual),
            deterministic_passed=True,
            visual_passed=True,
        )

    def run_controlled_loop(
        self,
        *,
        ctx: RunContext,
        goal: str,
        initial_state: dict[str, Any],
        propose_action: Callable[[dict[str, Any], ActionPolicySnapshot, int], dict[str, Any]],
        execute_action: Callable[[str, dict[str, Any], dict[str, Any]], dict[str, Any]],
        gateway: ToolGateway | None = None,
    ) -> dict[str, Any]:
        """受控自主主循环：每步过 PolicyEngine + ToolGateway + 防退化门 + 双级停滞门 + Stop-Gate + 异常终态兜底。"""
        state = deepcopy(initial_state)
        active_gw = gateway or self.gateway
        step_limit = ctx.spec.limits.effective_step_limit(complex_task=ctx.spec.complex_task)
        decisions: list[dict[str, Any]] = []
        receipts: list[dict[str, Any]] = []
        no_progress_steps = 0
        stop_no_progress = 0
        tried_operators: list[str] = []
        terminal_status: Literal["completed", "blocked", "failed", "cancelled"] = "blocked"
        terminal_reason = "达到最大决策步数仍未通过全部确定性门禁"

        exec_tok = _ACTIVE_CONTROLLER_EXECUTOR.set(execute_action)
        try:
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
                    try:
                        proposal = propose_action(deepcopy(state), policy, step) or {}
                    except BudgetExceededError as exc:
                        terminal_status = "blocked"
                        terminal_reason = str(exc)
                        receipts.append(
                            GateReceipt(
                                gate_id="budget_guard",
                                stage="runtime",
                                verdict=GateVerdict.BLOCK,
                                candidate_sha256=state.get("candidate_sha256"),
                                requirement_revision=state.get("requirement_revision"),
                                reason=terminal_reason,
                            ).model_dump(mode="json")
                        )
                        break
                    except OfflineModeViolationError as exc:
                        terminal_status = "blocked"
                        terminal_reason = str(exc)
                        receipts.append(
                            GateReceipt(
                                gate_id="offline_guard",
                                stage="runtime",
                                verdict=GateVerdict.BLOCK,
                                candidate_sha256=state.get("candidate_sha256"),
                                requirement_revision=state.get("requirement_revision"),
                                reason=terminal_reason,
                            ).model_dump(mode="json")
                        )
                        break
                    except Exception as exc:  # noqa: BLE001 — 决策器异常必须收口为 failed 终态，严禁悬挂 running attempt
                        terminal_status = "failed"
                        terminal_reason = f"动作决策异常（step {step}）：{type(exc).__name__}: {exc}"
                        receipts.append(
                            GateReceipt(
                                gate_id="controller_propose_error",
                                stage="runtime",
                                verdict=GateVerdict.BLOCK,
                                candidate_sha256=state.get("candidate_sha256"),
                                requirement_revision=state.get("requirement_revision"),
                                reason=terminal_reason,
                            ).model_dump(mode="json")
                        )
                        break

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
                        comp_ok, comp_receipt = evaluate_completion_gate(
                            state,
                            mandate=ctx.mandate,
                            require_visual=True,
                            require_human_confirmation=False,
                            require_delivery=False,
                        )
                        receipts.append(comp_receipt.model_dump(mode="json"))
                        if comp_ok:
                            terminal_status = "completed"
                            terminal_reason = "确定性工程门禁、授权绑定、候选证据回执、旧锁复核与跨模态视觉校验全部通过"
                            break
                        stop_no_progress += 1
                        sg_decision, sg_receipt = evaluate_stop_gate_policy(
                            stop_no_progress,
                            max_no_progress=ctx.spec.limits.stop_gate_max_no_progress,
                            feedback=comp_receipt.reason,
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
                    before_cand = deepcopy(state.get("candidate"))
                    before_cand_sha = state.get("candidate_sha256")
                    before_conv_ok, _ = evaluate_convergence_gate(
                        before_val,
                        state.get("visual"),
                        candidate_sha256=before_cand_sha,
                        requirement_revision=state.get("requirement_revision"),
                        require_visual=True,
                    )

                    step_timeout = (
                        float(ctx.spec.limits.vision_timeout_s)
                        if action == "visual_critic"
                        else (float(ctx.spec.limits.host_timeout_s) if action == "export_host" else float(ctx.spec.limits.llm_timeout_s))
                    )
                    tool_name = self._ensure_action_registered(active_gw, action, timeout_s=step_timeout)
                    gw_res = active_gw.invoke(
                        tool_name,
                        {"action": action, "action_args": action_args, "state": deepcopy(state)},
                        mandate=ctx.mandate,
                        cancel_event=ctx.cancel_event,
                        timeout_s=step_timeout,
                        run_context=ctx,
                    )
                    if gw_res.gate_receipt:
                        receipts.append(dict(gw_res.gate_receipt))
                    if gw_res.status == "error":
                        terminal_status = "failed"
                        terminal_reason = f"动作 {action} 执行异常（step {step}）：{gw_res.llm_view}"
                        receipts.append(
                            GateReceipt(
                                gate_id="controller_action_error",
                                stage="runtime",
                                verdict=GateVerdict.BLOCK,
                                candidate_sha256=state.get("candidate_sha256"),
                                requirement_revision=state.get("requirement_revision"),
                                reason=terminal_reason,
                            ).model_dump(mode="json")
                        )
                        break
                    if gw_res.status == "timeout":
                        terminal_status = "blocked"
                        terminal_reason = f"动作 {action} 执行超时：{gw_res.llm_view}"
                        break
                    if gw_res.status != "ok":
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
                        continue

                    next_state = gw_res.ui_view.get("next_state")
                    if isinstance(next_state, dict) and isinstance(next_state.get("validation"), dict):
                        # 若候选几何/参数已更新，自动刷新 candidate_sha256 并作废旧视觉与旧证据回执
                        cand_mutated = isinstance(next_state.get("candidate"), dict) and next_state.get("candidate") != before_cand
                        if cand_mutated:
                            if next_state.get("candidate_sha256") == before_cand_sha or not next_state.get("candidate_sha256"):
                                next_state["candidate_sha256"] = canonical_sha256(next_state["candidate"])
                            next_state.pop("evidence_receipt", None)
                            if action != "visual_critic":
                                next_state["visual"] = None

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
                            ev_rcpt = self._mint_evidence_receipt_if_verified(next_state, ctx=ctx)
                            if ev_rcpt is not None:
                                next_state["evidence_receipt"] = ev_rcpt.model_dump(mode="json")
                            newly_verified = ev_rcpt is not None and not before_conv_ok
                            improved = (
                                len(after_blocking) < len(before_blocking)
                                or (
                                    bool(next_state["validation"].get("executable"))
                                    and not bool((before_val or {}).get("executable"))
                                )
                                or newly_verified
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
        finally:
            _ACTIVE_CONTROLLER_EXECUTOR.reset(exec_tok)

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
            "gateway_audit": active_gw.audit_entries(),
            "budget": ctx.ledger.snapshot(),
            "state": state,
        }
