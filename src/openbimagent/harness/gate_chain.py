"""多态 8+5 门禁责任链（Gate Protocol + GateChain）。

将原本分散在各处的确定性门禁统一抽象为遵循开闭原则（OCP）的多态策略接口：
- 每道门实现 `Gate(Protocol)`（拥有 gate_id / stage / priority / evaluate(ctx) -> GateReceipt）；
- `GateChain` 按优先级串行执行，支持 fail-closed 短路、自定义门禁插入、以及论文消融实验用的
  `without(*gate_ids)` 声明式开关（无需改一行业务代码即可做“去某道门禁”的对照消融）。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from openbimagent.harness.gates import (
    GateReceipt,
    GateVerdict,
    evaluate_completion_gate,
    evaluate_convergence_gate,
    evaluate_cross_modal_agreement_gate,
    evaluate_experiment_isolation_gate,
    evaluate_lock_compatibility_gate,
    evaluate_monotonic_rollback_gate,
    evaluate_stagnation_gate,
    evaluate_stop_gate_policy,
    summarize_gate_interceptions,
)
from openbimagent.harness.spec import RunSpec


@dataclass(frozen=True)
class GateEvaluationContext:
    """门禁链统一评估上下文（不可变快照，避免门禁间互相篡改状态）。"""

    before_validation: dict[str, Any] | None = None
    after_validation: dict[str, Any] | None = None
    visual_report: dict[str, Any] | None = None
    candidate: dict[str, Any] | None = None
    candidate_sha256: str | None = None
    requirement_revision: int = 1
    source: Literal["automatic", "visual", "manual", "global_optimizer", "requirement_change"] = "automatic"
    old_locks: tuple[dict[str, Any], ...] = ()
    locked_paths: tuple[str, ...] = ()
    no_progress_steps: int = 0
    stop_no_progress_blocks: int = 0
    stop_feedback: str | None = None
    tried_operators: tuple[str, ...] = ()
    run_spec: RunSpec | None = None
    experiment_operation: Literal["provider_call", "experience_read", "experience_write"] | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class Gate(Protocol):
    """所有确定性工程门禁的多态协议接口。"""

    gate_id: str
    stage: str
    priority: int

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt: ...


class MonotonicRollbackGate:
    """单调防退化回滚门（P0-1 + P0-2）。"""

    gate_id = "monotonic_rollback"
    stage = "solver"
    priority = 10

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        src = ctx.source if ctx.source in {"automatic", "visual", "manual", "global_optimizer"} else "automatic"
        _, receipt = evaluate_monotonic_rollback_gate(
            ctx.before_validation,
            ctx.after_validation,
            source=src,  # type: ignore[arg-type]
            candidate_sha256=ctx.candidate_sha256,
            requirement_revision=ctx.requirement_revision,
            locked_paths=ctx.locked_paths,
        )
        return receipt


class CrossModalAgreementGate:
    """确定性校核 × 视觉 Critic 跨模态一致性交叉门（默认 fail-closed）。"""

    gate_id = "cross_modal_agreement"
    stage = "vision"
    priority = 20

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        _, receipt = evaluate_cross_modal_agreement_gate(
            ctx.after_validation if ctx.after_validation is not None else ctx.before_validation,
            ctx.visual_report,
            candidate_sha256=ctx.candidate_sha256,
            requirement_revision=ctx.requirement_revision,
            require_visual=bool(ctx.extra.get("require_visual", True)),
        )
        return receipt


class DeterministicConvergenceGate:
    """P0-3 确定性收敛门禁。"""

    gate_id = "deterministic_convergence"
    stage = "solver"
    priority = 30

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        _, receipt = evaluate_convergence_gate(
            ctx.after_validation if ctx.after_validation is not None else ctx.before_validation,
            ctx.visual_report,
            candidate_sha256=ctx.candidate_sha256,
            requirement_revision=ctx.requirement_revision,
            require_visual=bool(ctx.extra.get("require_visual", True)),
        )
        return receipt


class CompletionGate:
    """唯一权威任务完成判定门（核验确定性、Mandate、待复核锁、跨模态视觉与可选确认/交付）。"""

    gate_id = "completion_gate"
    stage = "runtime"
    priority = 35

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        municipal_state = ctx.extra.get("municipal_state")
        if not isinstance(municipal_state, dict):
            municipal_state = {
                "candidate": ctx.candidate,
                "candidate_sha256": ctx.candidate_sha256,
                "requirement_revision": ctx.requirement_revision,
                "validation": ctx.after_validation if ctx.after_validation is not None else ctx.before_validation,
                "visual": ctx.visual_report,
                "pending_lock_resolutions": ctx.extra.get("pending_lock_resolutions") or [],
            }
        _, receipt = evaluate_completion_gate(
            municipal_state,
            mandate=ctx.extra.get("mandate"),
            require_visual=bool(ctx.extra.get("require_visual", True)),
            require_human_confirmation=bool(ctx.extra.get("require_human_confirmation", False)),
            require_delivery=bool(ctx.extra.get("require_delivery", False)),
        )
        return receipt


class LockCompatibilityGate:
    """P0-7 需求变更旧锁兼容性三态门禁。"""

    gate_id = "lock_compatibility"
    stage = "locks_approval"
    priority = 15

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        _, receipt = evaluate_lock_compatibility_gate(
            list(ctx.old_locks),
            ctx.candidate or {},
            ctx.after_validation,
            source=ctx.source,
            requirement_revision=ctx.requirement_revision,
            candidate_sha256=ctx.candidate_sha256,
        )
        return receipt


class StopPolicyGate:
    """P0-4 收口防提前宣胜门禁（彻底取消 fail-open）。"""

    gate_id = "stop_gate"
    stage = "runtime"
    priority = 40

    def __init__(self, *, max_no_progress: int = 2) -> None:
        self.max_no_progress = max(1, int(max_no_progress))

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        _, receipt = evaluate_stop_gate_policy(
            ctx.stop_no_progress_blocks,
            max_no_progress=self.max_no_progress,
            feedback=ctx.stop_feedback,
            candidate_sha256=ctx.candidate_sha256,
            requirement_revision=ctx.requirement_revision,
        )
        return receipt


class StagnationPolicyGate:
    """双级停滞门（软切换策略 → 硬升级人工）。"""

    gate_id = "stagnation"
    stage = "runtime"
    priority = 50

    def __init__(self, *, soft_limit: int = 2, hard_limit: int = 4) -> None:
        self.soft_limit = soft_limit
        self.hard_limit = hard_limit

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        _, receipt = evaluate_stagnation_gate(
            ctx.no_progress_steps,
            soft_limit=self.soft_limit,
            hard_limit=self.hard_limit,
            tried_operators=ctx.tried_operators,
            candidate_sha256=ctx.candidate_sha256,
            requirement_revision=ctx.requirement_revision,
        )
        return receipt


class ExperimentIsolationGate:
    """P0-8 / E-10 实验防泄漏硬门禁。"""

    gate_id = "experiment_isolation"
    stage = "experience"
    priority = 5

    def evaluate(self, ctx: GateEvaluationContext) -> GateReceipt:
        if ctx.run_spec is None or ctx.experiment_operation is None:
            return GateReceipt(
                gate_id=self.gate_id,
                stage="runtime",
                verdict=GateVerdict.ALLOW,
                reason="未声明实验隔离检查项，默认放行。",
            )
        _, receipt = evaluate_experiment_isolation_gate(
            ctx.run_spec,
            operation=ctx.experiment_operation,
            target_run_id=ctx.extra.get("target_run_id"),
            target_session_id=ctx.extra.get("target_session_id"),
            target_created_at=ctx.extra.get("target_created_at"),
        )
        return receipt


@dataclass(frozen=True)
class GateChainResult:
    passed: bool
    receipts: tuple[GateReceipt, ...]
    blocking_receipt: GateReceipt | None
    attribution: dict[str, Any]


class GateChain:
    """可组合、按优先级执行的 fail-closed 多态门禁责任链。"""

    def __init__(self, gates: list[Gate] | None = None) -> None:
        self._gates: list[Gate] = sorted(list(gates or ()), key=lambda g: (g.priority, g.gate_id))

    @classmethod
    def default_municipal_chain(cls) -> "GateChain":
        return cls(
            [
                ExperimentIsolationGate(),
                MonotonicRollbackGate(),
                LockCompatibilityGate(),
                CrossModalAgreementGate(),
                DeterministicConvergenceGate(),
                StopPolicyGate(),
                StagnationPolicyGate(),
            ]
        )

    @property
    def gate_ids(self) -> tuple[str, ...]:
        return tuple(g.gate_id for g in self._gates)

    def register(self, gate: Gate) -> "GateChain":
        """返回追加/替换同 ID 门禁后的新不可变视图链（支持链式配置）。"""
        filtered = [g for g in self._gates if g.gate_id != gate.gate_id]
        filtered.append(gate)
        return GateChain(filtered)

    def without(self, *gate_ids: str) -> "GateChain":
        """论文消融专用：声明式关闭指定门禁，不改任何业务代码。"""
        drop = set(gate_ids)
        return GateChain([g for g in self._gates if g.gate_id not in drop])

    def evaluate_all(self, ctx: GateEvaluationContext, *, fail_fast: bool = False) -> GateChainResult:
        """依次执行全部门禁；任意门禁抛异常按 fail-closed 转成 BLOCK 凭证，绝不漏放。"""
        receipts: list[GateReceipt] = []
        first_blocker: GateReceipt | None = None
        for gate in self._gates:
            try:
                rec = gate.evaluate(ctx)
            except Exception as exc:  # fail-closed：门禁自身异常视同阻断
                rec = GateReceipt(
                    gate_id=getattr(gate, "gate_id", "unknown_gate"),
                    stage="runtime",
                    verdict=GateVerdict.BLOCK,
                    candidate_sha256=ctx.candidate_sha256,
                    requirement_revision=ctx.requirement_revision,
                    reason=f"门禁执行异常（fail-closed 阻断）：{exc}",
                )
            receipts.append(rec)
            if not rec.passed and first_blocker is None:
                first_blocker = rec
                if fail_fast:
                    break
        return GateChainResult(
            passed=first_blocker is None,
            receipts=tuple(receipts),
            blocking_receipt=first_blocker,
            attribution=summarize_gate_interceptions(receipts),
        )


__all__ = [
    "CompletionGate",
    "CrossModalAgreementGate",
    "DeterministicConvergenceGate",
    "ExperimentIsolationGate",
    "Gate",
    "GateChain",
    "GateChainResult",
    "GateEvaluationContext",
    "LockCompatibilityGate",
    "MonotonicRollbackGate",
    "StagnationPolicyGate",
    "StopPolicyGate",
]
