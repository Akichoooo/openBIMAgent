"""openBIMAgent 统一工程 Harness 内核。

收口 RunSpec / RunContext / RunAttempt / ExecutionMandate / 8+5 确定性门禁体系 /
PolicyEngine / RunController / ToolGateway / 轻量 Intent-Receipt / 统一 ExperienceService /
RunProjection 以及 MunicipalApplicationService，服务 API、Chat、Workbench 与 CLI。
"""

from __future__ import annotations

from openbimagent.harness.gates import (
    ActionableDiagnostic,
    GateReceipt,
    GateVerdict,
    LockCompatibilityReport,
    build_gate_status_rail,
    evaluate_convergence_gate,
    evaluate_cross_modal_agreement_gate,
    evaluate_experiment_isolation_gate,
    evaluate_lock_compatibility_gate,
    evaluate_monotonic_rollback_gate,
    evaluate_stagnation_gate,
    evaluate_stop_gate_policy,
    summarize_gate_interceptions,
)
from openbimagent.harness.spec import (
    BudgetExceededError,
    ExecutionMandate,
    OfflineModeViolationError,
    RunAttempt,
    RunContext,
    RunLimits,
    RunSpec,
    TokenLedger,
    TokenUsage,
    active_run_context,
    assert_online_provider_allowed,
    offline_engine_scope,
    run_context_scope,
)

__all__ = [
    "ActionableDiagnostic",
    "BudgetExceededError",
    "ExecutionMandate",
    "GateReceipt",
    "GateVerdict",
    "LockCompatibilityReport",
    "OfflineModeViolationError",
    "RunAttempt",
    "RunContext",
    "RunLimits",
    "RunSpec",
    "TokenLedger",
    "TokenUsage",
    "active_run_context",
    "assert_online_provider_allowed",
    "build_gate_status_rail",
    "evaluate_convergence_gate",
    "evaluate_cross_modal_agreement_gate",
    "evaluate_experiment_isolation_gate",
    "evaluate_lock_compatibility_gate",
    "evaluate_monotonic_rollback_gate",
    "evaluate_stagnation_gate",
    "evaluate_stop_gate_policy",
    "offline_engine_scope",
    "run_context_scope",
    "summarize_gate_interceptions",
]
