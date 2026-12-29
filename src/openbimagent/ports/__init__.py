"""纯粹底层多态抽象端口包（无任何对领域包 utility/contracts/assembly/deliver 的依赖，构成全局最底层 DAG）。"""

from openbimagent.ports.domain_engines import (
    DomainEngineRegistry,
    GlobalOptimizerPort,
    HydraulicEnginePort,
    IdsValidatorPort,
)
from openbimagent.ports.solver_ports import (
    CandidateRepairStrategyPort,
    PhysicsSolveRequest,
    SolverDescriptor,
    UtilityPhysicsSolverPort,
    get_repair_strategy,
    list_repair_strategies,
    register_repair_strategy,
)

__all__ = [
    "CandidateRepairStrategyPort",
    "DomainEngineRegistry",
    "GlobalOptimizerPort",
    "HydraulicEnginePort",
    "IdsValidatorPort",
    "PhysicsSolveRequest",
    "SolverDescriptor",
    "UtilityPhysicsSolverPort",
    "get_repair_strategy",
    "list_repair_strategies",
    "register_repair_strategy",
]
