"""可组合动作策略规则（ActionPolicyRule Protocol）——消除 PolicyEngine 巨型 if/elif 链。

遵循开闭原则（OCP）：
- 新增工程约束或审批门规则时，只需实现 `ActionPolicyRule(Protocol)` 并通过
  `PolicyEngine.with_rule(rule)` 注册，无需修改核心评估循环；
- 保留 100% 确定性与 fail-closed 语义：任意一条规则返回 `ForbiddenAction` 即禁止该动作，
  规则抛异常按 fail-closed 禁止。
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict

from openbimagent.harness.spec import ExecutionMandate


class ForbiddenAction(BaseModel):
    model_config = ConfigDict(frozen=True)

    action: str
    reason: str
    gate_id: str = "policy_engine"


@dataclass(frozen=True)
class ActionRuleContext:
    """单次 PolicyEngine.evaluate 的只读工程态上下文快照。"""

    state: dict[str, Any]
    validation: dict[str, Any]
    has_candidate: bool
    executable: bool
    blocking_count: int
    confirmed_current: bool
    delivery: dict[str, Any]
    delivery_running: bool
    pending_locks: tuple[dict[str, Any], ...]
    has_lock_conflicts: bool
    requirement_revision: int
    candidate_sha256: str | None
    mandate: ExecutionMandate | None
    mandate_valid: bool
    mandate_reason: str
    offline: bool
    allow_experience_read: bool


@runtime_checkable
class ActionPolicyRule(Protocol):
    """单条动作策略规则协议：返回 None 表示该规则放行，返回 ForbiddenAction 表示阻断。"""

    rule_id: str
    priority: int

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None: ...


class MandateActionRule:
    """H-8 ExecutionMandate 授权与子 Agent 深度上限校验规则。"""

    rule_id = "mandate_action"
    priority = 10

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None:
        if ctx.mandate is None:
            return None
        if action not in ctx.mandate.allowed_actions:
            return ForbiddenAction(
                action=action,
                reason=f"当前 ExecutionMandate（depth={ctx.mandate.depth}）未授权动作 {action}",
                gate_id="execution_mandate",
            )
        if not ctx.mandate_valid and action not in {"clarify", "stop", "escalate", "reconfirm_locks"}:
            return ForbiddenAction(
                action=action,
                reason=ctx.mandate_reason,
                gate_id="execution_mandate",
            )
        if action == "invoke_subagent" and ctx.mandate.depth >= 1:
            return ForbiddenAction(
                action=action,
                reason="子 Agent 深度已达上限 1 层，禁止嵌套派发",
                gate_id="subagent_depth_cap",
            )
        if action == "export_host" and not ctx.mandate.can_write_host:
            return ForbiddenAction(
                action=action,
                reason="当前授权禁止直接写宿主（子 Agent 不可写宿主）",
                gate_id="execution_mandate",
            )
        return None


class HostMutexRule:
    """宿主写入互斥门：交付执行中禁止并发修改或重复提交。"""

    rule_id = "host_mutex"
    priority = 20

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None:
        if ctx.delivery_running and action not in {"stop", "escalate"}:
            return ForbiddenAction(
                action=action,
                reason="当前版本正在执行宿主写操作，完成前禁止修改或重复提交",
                gate_id="host_mutex",
            )
        return None


class ExperimentOfflineRule:
    """P0-5 / P0-8 / E-10 离线与实验隔离规则。"""

    rule_id = "experiment_offline"
    priority = 30

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None:
        if action == "retrieve_experience" and not ctx.allow_experience_read:
            return ForbiddenAction(
                action=action,
                reason="当前实验组/配置禁止检索经验库（P0-8/E-10 隔离门）",
                gate_id="experiment_isolation",
            )
        if action == "visual_critic" and ctx.offline:
            return ForbiddenAction(
                action=action,
                reason="engine=offline 禁止调用真实视觉模型（P0-5）",
                gate_id="experiment_isolation",
            )
        return None


class CandidatePrerequisiteRule:
    """候选前置条件规则：修复/优化/渲染/视觉检查必须存在有效候选。"""

    rule_id = "candidate_prerequisite"
    priority = 40

    _NEEDS_CANDIDATE = frozenset(
        {"deterministic_repair", "global_optimize", "sandbox_branch", "render_views", "visual_critic"}
    )

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None:
        if action in self._NEEDS_CANDIDATE and not ctx.has_candidate:
            return ForbiddenAction(
                action=action,
                reason="尚未保存有效管网候选草稿",
                gate_id="policy_engine",
            )
        return None


class LockConflictRule:
    """P0-7 需求变更旧锁复核与冲突阻断规则。"""

    rule_id = "lock_conflict"
    priority = 50

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None:
        if action == "reconfirm_locks" and not ctx.pending_locks:
            return ForbiddenAction(
                action=action,
                reason="当前没有待复核的需求变更旧锁",
                gate_id="policy_engine",
            )
        if action == "confirm" and ctx.has_lock_conflicts:
            return ForbiddenAction(
                action=action,
                reason="存在未解决的需求变更锁冲突，必须先完成旧锁复核",
                gate_id="lock_compatibility",
            )
        return None


class HumanConfirmationRule:
    """确定性域门禁 + 人工确认门禁（含 review_token 绑定约束）。"""

    rule_id = "human_confirmation"
    priority = 60

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None:
        if action == "confirm":
            if not ctx.executable or ctx.blocking_count > 0:
                return ForbiddenAction(
                    action=action,
                    reason=f"存在 {ctx.blocking_count} 项未解决阻断违规（含 FAIL/UNKNOWN），禁止人工确认",
                    gate_id="domain_gate",
                )
        elif action == "export_host" and not ctx.confirmed_current:
            return ForbiddenAction(
                action=action,
                reason="必须先对当前修订版完成人工确认并绑定 review_token 后才能导出宿主",
                gate_id="human_confirmation_gate",
            )
        return None


class DeliveryRetryRule:
    """IFC 重试交付门禁：必须已确认且存在可复用的宿主回执。"""

    rule_id = "delivery_retry"
    priority = 70

    def check(self, action: str, ctx: ActionRuleContext) -> ForbiddenAction | None:
        if action != "retry_ifc":
            return None
        if not ctx.confirmed_current:
            return ForbiddenAction(
                action=action,
                reason="重试 IFC 需要当前版本已人工确认",
                gate_id="human_confirmation_gate",
            )
        if not ctx.delivery.get("receipt"):
            return ForbiddenAction(
                action=action,
                reason="缺少可复用的宿主回执，请先执行导出",
                gate_id="delivery_gate",
            )
        return None


def default_action_policy_rules() -> tuple[ActionPolicyRule, ...]:
    """返回标准市政工程动作策略规则集（按 priority 升序）。"""
    return (
        MandateActionRule(),
        HostMutexRule(),
        ExperimentOfflineRule(),
        CandidatePrerequisiteRule(),
        LockConflictRule(),
        HumanConfirmationRule(),
        DeliveryRetryRule(),
    )


__all__ = [
    "ActionPolicyRule",
    "ActionRuleContext",
    "CandidatePrerequisiteRule",
    "DeliveryRetryRule",
    "ExperimentOfflineRule",
    "ForbiddenAction",
    "HostMutexRule",
    "HumanConfirmationRule",
    "LockConflictRule",
    "MandateActionRule",
    "default_action_policy_rules",
]
