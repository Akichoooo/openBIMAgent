"""向后兼容重导出：真实多态端口定义已迁至 openbimagent.ports.solver_ports（零包环依赖）。"""

from openbimagent.ports.solver_ports import (
    CandidateRepairStrategyPort,
    PhysicsSolveRequest,
    SolverDescriptor,
    UtilityPhysicsSolverPort,
    field,
    get_repair_strategy,
    list_repair_strategies,
    register_repair_strategy,
)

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
