"""领域求解器、水力引擎与 IDS 校验器的纯底层多态端口（Ports & Strategy Registries）。

严格遵循六边形架构与零循环依赖原则：
- 本模块位于全局 DAG 最底层，不导入任何 `utility`、`deliver`、`harness`、`server` 具体实现；
- 具体适配器（HiGHS MILP、PySWMM / 内置逐步变流、IfcTester / 内置 IDS XML）由上层模块通过
  `DomainEngineRegistry.register_default_*` 注册，或由 `AppContainer` 显式构造注入。
"""

from __future__ import annotations

import threading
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
        self._lock = threading.RLock()

    def register(self, impl: Any, *, priority: int = 50) -> None:
        with self._lock:
            self._entries = [(p, x) for p, x in self._entries if x.name != impl.name]
            self._entries.append((priority, impl))
            self._entries.sort(key=lambda pair: (pair[0], pair[1].name))

    def entries(self) -> list[tuple[int, Any]]:
        with self._lock:
            return list(self._entries)

    def names(self) -> list[str]:
        with self._lock:
            return [x.name for _, x in self._entries]

    def resolve(self, preferred: str | None = None) -> Any:
        with self._lock:
            snapshot = list(self._entries)
        if preferred:
            for _, impl in snapshot:
                if impl.name == preferred:
                    if not impl.is_available():
                        raise RuntimeError(f"{self.kind} 策略 {preferred!r} 当前环境不可用")
                    return impl
            raise KeyError(f"未注册的 {self.kind} 策略 {preferred!r}；可用: {[x.name for _, x in snapshot]}")
        for _, impl in snapshot:
            if impl.is_available():
                return impl
        raise RuntimeError(f"没有可用的 {self.kind} 策略（已注册: {[x.name for _, x in snapshot]}）")


class DomainEngineRegistry:
    """集中管理三大领域多态策略注册表（纯容器，零对上层实现包的反向导入）。"""

    _default_lock = threading.RLock()
    _default_optimizers: list[tuple[int, Any]] = []
    _default_hydraulics: list[tuple[int, Any]] = []
    _default_ids_validators: list[tuple[int, Any]] = []

    def __init__(self) -> None:
        self.optimizers = _StrategyRegistry("global_optimizer")
        self.hydraulics = _StrategyRegistry("hydraulic_engine")
        self.ids_validators = _StrategyRegistry("ids_validator")

    @classmethod
    def register_default_optimizer(cls, impl: Any, *, priority: int = 50) -> None:
        with cls._default_lock:
            cls._default_optimizers = [(p, x) for p, x in cls._default_optimizers if x.name != impl.name]
            cls._default_optimizers.append((priority, impl))

    @classmethod
    def register_default_hydraulic(cls, impl: Any, *, priority: int = 50) -> None:
        with cls._default_lock:
            cls._default_hydraulics = [(p, x) for p, x in cls._default_hydraulics if x.name != impl.name]
            cls._default_hydraulics.append((priority, impl))

    @classmethod
    def register_default_ids_validator(cls, impl: Any, *, priority: int = 50) -> None:
        with cls._default_lock:
            cls._default_ids_validators = [(p, x) for p, x in cls._default_ids_validators if x.name != impl.name]
            cls._default_ids_validators.append((priority, impl))

    @classmethod
    def default(cls) -> "DomainEngineRegistry":
        reg = cls()
        with cls._default_lock:
            for prio, impl in cls._default_optimizers:
                reg.optimizers.register(impl, priority=prio)
            for prio, impl in cls._default_hydraulics:
                reg.hydraulics.register(impl, priority=prio)
            for prio, impl in cls._default_ids_validators:
                reg.ids_validators.register(impl, priority=prio)
        return reg


__all__ = [
    "DomainEngineRegistry",
    "GlobalOptimizerPort",
    "HydraulicEnginePort",
    "IdsValidatorPort",
]
