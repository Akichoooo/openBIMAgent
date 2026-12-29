"""纯粹底层多态抽象端口包（无任何对领域包 utility/contracts/assembly 的依赖，构成全局最底层 DAG）。"""

from openbimagent.ports.domain_engines import (
    BuiltinGraduallyVariedHydraulicAdapter,
    BuiltinIdsSubsetValidatorAdapter,
    DomainEngineRegistry,
    GlobalOptimizerPort,
    HighsMilpOptimizerAdapter,
    HydraulicEnginePort,
    IdsValidatorPort,
    IfcTesterIdsValidatorAdapter,
    PySwmmHydraulicAdapter,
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
    "BuiltinGraduallyVariedHydraulicAdapter",
    "BuiltinIdsSubsetValidatorAdapter",
    "CandidateRepairStrategyPort",
    "DomainEngineRegistry",
    "GlobalOptimizerPort",
    "HighsMilpOptimizerAdapter",
    "HydraulicEnginePort",
    "IdsValidatorPort",
    "IfcTesterIdsValidatorAdapter",
    "PhysicsSolveRequest",
    "PySwmmHydraulicAdapter",
    "SolverDescriptor",
    "UtilityPhysicsSolverPort",
    "get_repair_strategy",
    "list_repair_strategies",
    "register_repair_strategy",
]
