"""物理求解器与 CEGIS 候选修复策略的双正交抽象端口（Ports & Protocols）。"""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any, Protocol, Sequence, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field


@dataclass(frozen=True)
class SolverDescriptor:
    """物理求解器元信息描述。"""

    strategy_id: str
    solver_name: str
    solver_version: str
    description: str = ""


class PhysicsSolveRequest(BaseModel):
    """前向物理求解统一请求信封。"""

    model_config = ConfigDict(extra="forbid", arbitrary_types_allowed=True)

    solver_input: dict[str, Any]
    domain_requirements: dict[str, Any] | None = None
    municipal_rule_set: Any = None
    design_limits: Any = None
    schema_gate: Any = None
    constraint_overlay: Any = None
    metadata: dict[str, Any] = Field(default_factory=dict)


@runtime_checkable
class UtilityPhysicsSolverPort(Protocol):
    """正交端口 1：前向坐标/高程物理求解器端口。"""

    def descriptor(self) -> SolverDescriptor: ...

    def validate_declaration(self, phase: dict[str, Any]) -> None: ...

    def solve(self, request: PhysicsSolveRequest | dict[str, Any]) -> Any: ...


@runtime_checkable
class CandidateRepairStrategyPort(Protocol):
    """正交端口 2：CEGIS 反例驱动局部修复策略端口。"""

    strategy_id: str

    def propose(
        self,
        candidate: Any,
        *,
        operator_priority: list[str] | None = None,
        rule_context: Any = None,
        locked_paths: tuple[str, ...] | list[str] = (),
        exception_approvals: Sequence[Any] | None = None,
        max_operator_trials: int | None = None,
    ) -> dict[str, Any]: ...


_REPAIR_PORT_LOCK = threading.RLock()
_REPAIR_STRATEGY_PORTS: dict[str, CandidateRepairStrategyPort] = {}


def register_repair_strategy(strategy_id: str, adapter: CandidateRepairStrategyPort) -> None:
    """在最底层端口注册可插拔 CEGIS 修复策略适配器（零环依赖）。"""
    with _REPAIR_PORT_LOCK:
        _REPAIR_STRATEGY_PORTS[strategy_id] = adapter


def get_repair_strategy(
    strategy_id: str | CandidateRepairStrategyPort | None = None,
) -> CandidateRepairStrategyPort:
    if strategy_id is None:
        key = "cegis_pareto_sandbox"
    elif not isinstance(strategy_id, str):
        return strategy_id
    else:
        key = strategy_id
    with _REPAIR_PORT_LOCK:
        adapter = _REPAIR_STRATEGY_PORTS.get(key)
    if adapter is None:
        raise ValueError(f"未知修复策略: {key!r} (可选: {sorted(_REPAIR_STRATEGY_PORTS)})")
    return adapter


def list_repair_strategies() -> list[str]:
    with _REPAIR_PORT_LOCK:
        return sorted(_REPAIR_STRATEGY_PORTS)


__all__ = [
    "CandidateRepairStrategyPort",
    "PhysicsSolveRequest",
    "SolverDescriptor",
    "UtilityPhysicsSolverPort",
    "field",
    "get_repair_strategy",
    "list_repair_strategies",
    "register_repair_strategy",
]
