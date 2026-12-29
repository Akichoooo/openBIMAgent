"""多态 Provider 方言适配器协议与注册表（纯底层模块，零反向依赖 dialects.py）。

遵循依赖倒置（DIP）与开闭原则（OCP）：
- 本模块只定义 `DialectChatRequest`、`DialectAdapter` 协议、`CallableDialectAdapter`、
  `UnknownDialectError` 与 `DialectRegistry`，不反向导入 `providers/dialects.py`，保证零循环依赖；
- `providers/dialects.py` 在加载时向内置模板注册表注册 4 种标准方言适配器（动态引用自身
  `_chat_*` 符号，100% 兼容所有测试 monkeypatch）；外部或测试亦可随时向独立/默认注册表注册自定义方言。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


class DialectError(RuntimeError):
    """方言层调用失败（连接/协议/参数/未注册方言）；熔断与降级的判定输入。"""


UnknownDialectError = DialectError


@dataclass(frozen=True)
class DialectChatRequest:
    """统一的多态方言调用请求载荷。"""

    model: str
    messages: list[dict[str, Any]]
    base_url: str | None = None
    api_key: str | None = None
    tools: list[dict[str, Any]] | None = None
    tool_choice: str | dict[str, Any] | None = None
    timeout_s: int = 120
    cancel_event: threading.Event | None = None
    cancel_reason: str | None = None
    default_headers: dict[str, str] | None = None
    extra_params: dict[str, Any] | None = None
    on_delta: Any = None
    diagnostics: dict[str, Any] | None = None


@runtime_checkable
class DialectAdapter(Protocol):
    """API 方言多态适配器接口。"""

    dialect_id: str

    def chat(self, req: DialectChatRequest) -> dict[str, Any]: ...


class CallableDialectAdapter:
    """将普通函数包装为 DialectAdapter 的轻量适配器。"""

    def __init__(self, dialect_id: str, handler: Callable[[DialectChatRequest], dict[str, Any]]) -> None:
        self.dialect_id = dialect_id
        self._handler = handler

    def chat(self, req: DialectChatRequest) -> dict[str, Any]:
        return self._handler(req)


class DialectRegistry:
    """线程安全的方言多态注册表（支持按 Enum 或字符串键解析、热替换自定义方言）。"""

    _builtin_lock = threading.RLock()
    _builtin_adapters: dict[str, DialectAdapter] = {}

    def __init__(self) -> None:
        self._adapters: dict[str, DialectAdapter] = {}
        self._lock = threading.RLock()

    @classmethod
    def register_builtin(cls, adapter: DialectAdapter) -> None:
        key = str(adapter.dialect_id).strip()
        if not key:
            raise ValueError("dialect_id 不能为空")
        with cls._builtin_lock:
            cls._builtin_adapters[key] = adapter
        _DEFAULT_DIALECT_REGISTRY.register(adapter)

    @classmethod
    def default(cls) -> "DialectRegistry":
        reg = cls()
        with cls._builtin_lock:
            for adapter in cls._builtin_adapters.values():
                reg.register(adapter)
        return reg

    def register(self, adapter: DialectAdapter) -> None:
        key = str(adapter.dialect_id).strip()
        if not key:
            raise ValueError("dialect_id 不能为空")
        with self._lock:
            self._adapters[key] = adapter

    def unregister(self, dialect_id: str) -> bool:
        with self._lock:
            return self._adapters.pop(str(dialect_id).strip(), None) is not None

    def names(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._adapters.keys()))

    def resolve(self, dialect: Any) -> DialectAdapter:
        key = str(getattr(dialect, "value", dialect)).strip()
        with self._lock:
            adapter = self._adapters.get(key)
        if adapter is None:
            raise UnknownDialectError(f"不支持的方言: {dialect!r}（已注册: {', '.join(self.names())}）")
        return adapter


_DEFAULT_DIALECT_REGISTRY = DialectRegistry()


def default_dialect_registry() -> DialectRegistry:
    return _DEFAULT_DIALECT_REGISTRY


__all__ = [
    "CallableDialectAdapter",
    "DialectAdapter",
    "DialectChatRequest",
    "DialectError",
    "DialectRegistry",
    "UnknownDialectError",
    "default_dialect_registry",
]
