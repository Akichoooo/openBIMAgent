"""领域求解器、水力引擎与 IDS 校验器的多态端口（Ports & Strategy Registries）。

遵循 Hexagonal Architecture（端口与适配器）：
- 业务与编排层仅依赖 `GlobalOptimizerPort` / `HydraulicEnginePort` / `IdsValidatorPort`；
- 各具体实现（HiGHS MILP / OR-Tools CP-SAT、PySWMM / 内置逐步变流、IfcTester / 内置 IDS 子集）
  通过注册表按优先级或显式名称多态解析，允许外部插件或测试零侵入注入替换。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Any, Protocol, runtime_checkable


@runtime_checkable
class GlobalOptimizerPort(Protocol):
    name: str

    def is_available(self) -> bool: ...

    def optimize(
        self,
        candidate: dict[str, Any],
        *,
        locked_paths: list[str] | tuple[str, ...] = (),
        allow_tier2_encasement: bool = False,
        max_burial_depth_m: float = 12.0,
        max_drop_height_m: float = 2.0,
    ) -> Any: ...


@runtime_checkable
class HydraulicEnginePort(Protocol):
    name: str

    def is_available(self) -> bool: ...

    def verify(
        self,
        candidate: dict[str, Any],
        *,
        segment_flows_m3_s: dict[str, float] | None = None,
        default_flow_m3_s: float = 0.015,
        manning_n: float = 0.013,
        work_dir: Path | None = None,
    ) -> Any: ...


@runtime_checkable
class IdsValidatorPort(Protocol):
    name: str

    def is_available(self) -> bool: ...

    def validate(self, ifc_path: Path, ids_path: Path) -> dict[str, Any]: ...


class _StrategyRegistry:
    """通用多态策略注册表：支持按优先级自动选择首个可用实现，或按名称精确指定。"""

    def __init__(self, kind: str) -> None:
        self.kind = kind
        self._entries: list[tuple[int, Any]] = []

    def register(self, impl: Any, *, priority: int = 50) -> None:
        self._entries = [(p, x) for p, x in self._entries if x.name != impl.name]
        self._entries.append((priority, impl))
        self._entries.sort(key=lambda pair: (pair[0], pair[1].name))

    def names(self) -> list[str]:
        return [x.name for _, x in self._entries]

    def resolve(self, preferred: str | None = None) -> Any:
        if preferred:
            for _, impl in self._entries:
                if impl.name == preferred:
                    if not impl.is_available():
                        raise RuntimeError(f"{self.kind} 策略 {preferred!r} 当前环境不可用")
                    return impl
            raise KeyError(f"未注册的 {self.kind} 策略 {preferred!r}；可用: {self.names()}")
        for _, impl in self._entries:
            if impl.is_available():
                return impl
        raise RuntimeError(f"没有可用的 {self.kind} 策略（已注册: {self.names()}）")


class HighsMilpOptimizerAdapter:
    name = "scipy.highs.milp"

    def is_available(self) -> bool:
        return importlib.util.find_spec("scipy") is not None

    def optimize(
        self,
        candidate: dict[str, Any],
        *,
        locked_paths: list[str] | tuple[str, ...] = (),
        allow_tier2_encasement: bool = False,
        max_burial_depth_m: float = 12.0,
        max_drop_height_m: float = 2.0,
    ) -> Any:
        from openbimagent.utility.global_optimizer import optimize_municipal_network_globally

        return optimize_municipal_network_globally(
            candidate,
            locked_paths=locked_paths,
            allow_tier2_encasement=allow_tier2_encasement,
            max_burial_depth_m=max_burial_depth_m,
            max_drop_height_m=max_drop_height_m,
        )


class BuiltinGraduallyVariedHydraulicAdapter:
    name = "builtin_gradually_varied_hydraulic"

    def is_available(self) -> bool:
        return True

    def verify(
        self,
        candidate: dict[str, Any],
        *,
        segment_flows_m3_s: dict[str, float] | None = None,
        default_flow_m3_s: float = 0.015,
        manning_n: float = 0.013,
        work_dir: Path | None = None,
    ) -> Any:
        from openbimagent.utility.swmm_hydraulic import run_dynamic_hydraulic_verification

        return run_dynamic_hydraulic_verification(
            candidate,
            segment_flows_m3_s=segment_flows_m3_s,
            default_flow_m3_s=default_flow_m3_s,
            manning_n=manning_n,
            work_dir=work_dir,
        )


class PySwmmHydraulicAdapter(BuiltinGraduallyVariedHydraulicAdapter):
    name = "epa_swmm5_pyswmm_dynwave"

    def is_available(self) -> bool:
        return importlib.util.find_spec("pyswmm") is not None


class IfcTesterIdsValidatorAdapter:
    name = "ifctester_official"

    def is_available(self) -> bool:
        return importlib.util.find_spec("ifctester") is not None

    def validate(self, ifc_path: Path, ids_path: Path) -> dict[str, Any]:
        from openbimagent.deliver.ifc_fittings import validate_ids_with_ifctester

        return validate_ids_with_ifctester(ifc_path, ids_path)


class BuiltinIdsSubsetValidatorAdapter:
    name = "builtin_ids_1_0_subset"

    def is_available(self) -> bool:
        return True

    def validate(self, ifc_path: Path, ids_path: Path) -> dict[str, Any]:
        from openbimagent.deliver.ifc_fittings import validate_ids_with_ifctester

        return validate_ids_with_ifctester(ifc_path, ids_path)


class DomainEngineRegistry:
    """集中管理三大领域多态策略注册表（注入 AppContainer，杜绝模块全局硬编码）。"""

    def __init__(self) -> None:
        self.optimizers = _StrategyRegistry("global_optimizer")
        self.hydraulics = _StrategyRegistry("hydraulic_engine")
        self.ids_validators = _StrategyRegistry("ids_validator")

    @classmethod
    def default(cls) -> "DomainEngineRegistry":
        reg = cls()
        reg.optimizers.register(HighsMilpOptimizerAdapter(), priority=20)
        reg.hydraulics.register(PySwmmHydraulicAdapter(), priority=10)
        reg.hydraulics.register(BuiltinGraduallyVariedHydraulicAdapter(), priority=50)
        reg.ids_validators.register(IfcTesterIdsValidatorAdapter(), priority=10)
        reg.ids_validators.register(BuiltinIdsSubsetValidatorAdapter(), priority=50)
        return reg


__all__ = [
    "BuiltinGraduallyVariedHydraulicAdapter",
    "BuiltinIdsSubsetValidatorAdapter",
    "DomainEngineRegistry",
    "GlobalOptimizerPort",
    "HighsMilpOptimizerAdapter",
    "HydraulicEnginePort",
    "IdsValidatorPort",
    "IfcTesterIdsValidatorAdapter",
    "PySwmmHydraulicAdapter",
]
