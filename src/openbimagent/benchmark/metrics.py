"""Benchmark 公共度量模型与格式化工具。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class MethodBenchmarkMetrics:
    """单个方法的量化评测指标与非混用口径声明。"""

    method_name: str
    total_cases: int
    topology_valid_rate: float | None
    rule_compliance_rate: float | None
    hydraulic_valid_rate: float | None
    avg_latency_ms: float
    avg_tool_calls: float
    avg_token_count: int
    measured: bool = True
    provenance: str = ""
    invert_error_mean_m: float | None = None
    invert_error_max_m: float | None = None
    slope_error_mean: float | None = None
    benchmark_suite: str = ""
    verdict_accuracy_rate: float | None = None
    ifc_ids_compliance_rate: float | None = None
    domain_gate_pass_rate: float | None = None
    route_feasible_rate: float | None = None
    route_convergence_rate: float | None = None
    topology_metric_kind: str = "unspecified"
    rule_metric_kind: str = "unspecified"
    hydraulic_metric_kind: str = "unspecified"


def _fmt_rate_md(value: float | None, tag: str = "") -> str:
    if value is None:
        return "N/A"
    return f"{value:.1f}% ({tag})" if tag else f"{value:.1f}%"


def _fmt_rate_tex(value: float | None) -> str:
    return "--" if value is None else f"{value:.1f}"


__all__ = [
    "MethodBenchmarkMetrics",
    "_fmt_rate_md",
    "_fmt_rate_tex",
]
