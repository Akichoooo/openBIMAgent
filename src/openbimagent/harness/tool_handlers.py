"""多态工具处理器接口（ToolHandler Protocol + ToolHandlerRegistry）。

打通 `ToolGateway`（H-7 统一鉴权/校验/超时/幂等/审计网关）与 `AgentLoop` 工具调度：
- 每个工具实现 `ToolHandler(Protocol)`，显式声明 `name`、`writes_host`、`timeout_s`、`arg_model`；
- `ToolHandlerRegistry` 负责多态注册、按需批量绑定到 `ToolGateway`，并生成可供 `AgentLoop`
  直接调用的标准化工具分发函数，消除散落的工具名 `if/elif` 分支。
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Protocol, runtime_checkable

from pydantic import BaseModel

from openbimagent.harness.policy import ToolGateway, ToolGatewayResult
from openbimagent.harness.spec import ExecutionMandate, RunContext


@dataclass(frozen=True)
class ToolHandlerContext:
    """传递给多态 ToolHandler 的只读执行上下文。"""

    run_context: RunContext | None = None
    session_id: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@runtime_checkable
class ToolHandler(Protocol):
    """统一工具处理器多态协议。"""

    name: str
    writes_host: bool
    timeout_s: float
    arg_model: type[BaseModel] | None

    def execute(self, args: dict[str, Any], ctx: ToolHandlerContext) -> dict[str, Any]: ...


class FunctionToolHandler:
    """将纯函数适配器包装为标准 ToolHandler 的轻量适配器。"""

    def __init__(
        self,
        *,
        name: str,
        fn: Callable[[dict[str, Any], ToolHandlerContext], dict[str, Any]],
        writes_host: bool = False,
        timeout_s: float = 90.0,
        arg_model: type[BaseModel] | None = None,
    ) -> None:
        self.name = name
        self._fn = fn
        self.writes_host = writes_host
        self.timeout_s = max(1.0, float(timeout_s))
        self.arg_model = arg_model

    def execute(self, args: dict[str, Any], ctx: ToolHandlerContext) -> dict[str, Any]:
        return self._fn(args, ctx)


class ToolHandlerRegistry:
    """统一工具多态注册表，支持一键绑定到 ToolGateway 或派发单次调用。"""

    def __init__(self) -> None:
        self._handlers: dict[str, ToolHandler] = {}
        self._lock = threading.RLock()

    def register(self, handler: ToolHandler) -> None:
        name = str(handler.name).strip()
        if not name:
            raise ValueError("ToolHandler.name 不能为空")
        with self._lock:
            self._handlers[name] = handler

    def get(self, name: str) -> ToolHandler | None:
        with self._lock:
            return self._handlers.get(name)

    def names(self) -> tuple[str, ...]:
        with self._lock:
            return tuple(sorted(self._handlers.keys()))

    def bind_gateway(
        self,
        gateway: ToolGateway,
        *,
        ctx: ToolHandlerContext | None = None,
    ) -> ToolGateway:
        """将所有已注册的 ToolHandler 批量挂载到 ToolGateway。"""
        effective_ctx = ctx or ToolHandlerContext()
        with self._lock:
            items = list(self._handlers.values())
        for handler in items:
            gateway.register(
                handler.name,
                lambda raw_args, _h=handler: _h.execute(raw_args, effective_ctx),
                arg_model=handler.arg_model,
                timeout_s=handler.timeout_s,
                writes_host=handler.writes_host,
            )
        return gateway

    def build_gateway(
        self,
        *,
        run_context: RunContext | None = None,
        session_id: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> ToolGateway:
        gw = ToolGateway(run_context=run_context)
        ctx = ToolHandlerContext(
            run_context=run_context,
            session_id=session_id,
            extra=dict(extra or {}),
        )
        return self.bind_gateway(gw, ctx=ctx)

    def dispatch(
        self,
        name: str,
        args: dict[str, Any] | None = None,
        *,
        run_context: RunContext | None = None,
        mandate: ExecutionMandate | None = None,
        idempotency_key: str | None = None,
    ) -> ToolGatewayResult:
        gw = self.build_gateway(run_context=run_context)
        return gw.invoke(name, args, mandate=mandate, idempotency_key=idempotency_key)


__all__ = [
    "FunctionToolHandler",
    "ToolHandler",
    "ToolHandlerContext",
    "ToolHandlerRegistry",
]
