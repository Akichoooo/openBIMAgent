"""可插拔 CEGIS 候选修复策略适配器（Pareto 5-Operator Sandbox / SingleOperator / Noop）。"""

from __future__ import annotations

from typing import Any, Sequence

from openbimagent.ports.solver_ports import (
    get_repair_strategy,
    list_repair_strategies,
    register_repair_strategy,
)


class CegisSandboxRepairAdapter:
    """默认 CEGIS 5 算子帕累托沙箱局部修复适配器。"""

    strategy_id = "cegis_pareto_sandbox"

    def propose(
        self,
        candidate: Any,
        *,
        operator_priority: list[str] | None = None,
        rule_context: Any = None,
        locked_paths: tuple[str, ...] | list[str] = (),
        exception_approvals: Sequence[Any] | None = None,
        max_operator_trials: int | None = None,
    ) -> dict[str, Any]:
        from openbimagent.utility.candidate import evaluate_repair_sandbox

        ledger = evaluate_repair_sandbox(
            candidate,
            operator_priority=operator_priority,
            rule_context=rule_context,
            locked_paths=locked_paths,
            exception_approvals=exception_approvals,
            max_operator_trials=max_operator_trials,
        )
        return {**ledger, "repair_strategy_id": self.strategy_id}


class SingleOperatorRepairAdapter:
    """单算子消融基线：仅试算优先序第 1 位单个算子，不进行多算子组合。"""

    strategy_id = "single_operator"

    def propose(
        self,
        candidate: Any,
        *,
        operator_priority: list[str] | None = None,
        rule_context: Any = None,
        locked_paths: tuple[str, ...] | list[str] = (),
        exception_approvals: Sequence[Any] | None = None,
        max_operator_trials: int | None = None,
    ) -> dict[str, Any]:
        from openbimagent.utility.candidate import evaluate_repair_sandbox

        trials = 1 if max_operator_trials is None else min(1, max(1, int(max_operator_trials)))
        ledger = evaluate_repair_sandbox(
            candidate,
            operator_priority=operator_priority,
            rule_context=rule_context,
            locked_paths=locked_paths,
            exception_approvals=exception_approvals,
            max_operator_trials=trials,
        )
        return {**ledger, "repair_strategy_id": self.strategy_id}


class NoopRepairAdapter:
    """禁用 CEGIS 局部修复基线：只评测当前候选基线，不生成任何修改补丁。"""

    strategy_id = "noop_repair"

    def propose(
        self,
        candidate: Any,
        *,
        operator_priority: list[str] | None = None,
        rule_context: Any = None,
        locked_paths: tuple[str, ...] | list[str] = (),
        exception_approvals: Sequence[Any] | None = None,
        max_operator_trials: int | None = None,
    ) -> dict[str, Any]:
        from openbimagent.utility.candidate import _solver_payload, check_candidate_state, freeze_rule_context
        from openbimagent.utility.contracts import StrictFrozenModel

        context = (
            freeze_rule_context()
            if rule_context is None
            else (
                rule_context
                if isinstance(rule_context, StrictFrozenModel)
                else None
            )
        )
        payload0 = _solver_payload(candidate)
        baseline_report = check_candidate_state(
            payload0,
            rule_context=rule_context if context is None else context,
            exception_approvals=exception_approvals,
        )
        baseline = {
            "violation_count": baseline_report["violation_count"],
            "unmitigated_violation_count": baseline_report["unmitigated_violation_count"],
            "hard_clash_count": baseline_report["hard_clash_count"],
            "unknown_count": baseline_report["unknown_count"],
            "pending_exception_count": baseline_report.get("pending_exception_count", 0),
            "engineering_slope_deficit_count": baseline_report.get("engineering_slope_deficit_count", 0),
            "total_cost_score": baseline_report["engineering_cost"]["total_cost_score"],
            "exception_applied": baseline_report["exception_applied"],
            "executable": baseline_report["executable"],
            "engineering_cost": baseline_report["engineering_cost"],
        }
        return {
            "baseline": baseline,
            "pareto_proposals": [],
            "winning_operator": None,
            "winner_patches": [],
            "operator_priority_used": [],
            "max_operator_trials": max_operator_trials,
            "operator_trials_executed": 0,
            "repair_strategy_id": self.strategy_id,
        }


register_repair_strategy("cegis_pareto_sandbox", CegisSandboxRepairAdapter())
register_repair_strategy("single_operator", SingleOperatorRepairAdapter())
register_repair_strategy("noop_repair", NoopRepairAdapter())


__all__ = [
    "CegisSandboxRepairAdapter",
    "NoopRepairAdapter",
    "SingleOperatorRepairAdapter",
    "get_repair_strategy",
    "list_repair_strategies",
    "register_repair_strategy",
]
