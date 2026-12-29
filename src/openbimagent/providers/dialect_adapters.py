"""多态 Provider 方言适配器（DialectAdapter Protocol + DialectRegistry）。

替代 `providers/dialects.py::chat()` 中的硬编码 4 路 `if/elif` 分发链：
- 内置 4 种方言均实现 `DialectAdapter` 协议，并在调用时动态委托到 `dialects._chat_*`
  （保证 100% 兼容所有既有单测对 `_chat_*` 的 monkeypatch）；
- 新接入方言（如 Bedrock / Azure / Ollama 原生协议或测试桩方言）只需实现
  `DialectAdapter` 并注册到 `DialectRegistry`，无需修改 `dialects.py`。
"""

from __future__ import annotations

import threading
from dataclasses import dataclass
from typing import Any, Protocol, runtime_checkable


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


class OpenAICompletionsAdapter:
    dialect_id = "openai-completions"

    def chat(self, req: DialectChatRequest) -> dict[str, Any]:
        import openbimagent.providers.dialects as dialects_mod

        return dialects_mod._chat_openai_completions(
            model=req.model,
            messages=req.messages,
            base_url=req.base_url,
            api_key=req.api_key,
            tools=req.tools,
            tool_choice=req.tool_choice,
            timeout_s=req.timeout_s,
            cancel_event=req.cancel_event,
            cancel_reason=req.cancel_reason,
            default_headers=req.default_headers,
            extra_params=req.extra_params,
            on_delta=req.on_delta,
            diagnostics=req.diagnostics,
        )


class GoogleGenAIAdapter:
    dialect_id = "google-genai"

    def chat(self, req: DialectChatRequest) -> dict[str, Any]:
        import openbimagent.providers.dialects as dialects_mod

        return dialects_mod._chat_google_genai(
            model=req.model,
            messages=req.messages,
            base_url=req.base_url,
            api_key=req.api_key,
            tools=req.tools,
            tool_choice=req.tool_choice,
            timeout_s=req.timeout_s,
            cancel_event=req.cancel_event,
            cancel_reason=req.cancel_reason,
            default_headers=req.default_headers,
            on_delta=req.on_delta,
            diagnostics=req.diagnostics,
        )


class AnthropicAdapter:
    dialect_id = "anthropic"

    def chat(self, req: DialectChatRequest) -> dict[str, Any]:
        import openbimagent.providers.dialects as dialects_mod

        return dialects_mod._chat_anthropic(
            model=req.model,
            messages=req.messages,
            base_url=req.base_url,
            api_key=req.api_key,
            tools=req.tools,
            tool_choice=req.tool_choice,
            timeout_s=req.timeout_s,
            cancel_event=req.cancel_event,
            cancel_reason=req.cancel_reason,
            default_headers=req.default_headers,
            extra_params=req.extra_params,
            on_delta=req.on_delta,
            diagnostics=req.diagnostics,
        )


class OpenAIResponsesAdapter:
    dialect_id = "openai-responses"

    def chat(self, req: DialectChatRequest) -> dict[str, Any]:
        import openbimagent.providers.dialects as dialects_mod

        return dialects_mod._chat_openai_responses(
            model=req.model,
            messages=req.messages,
            base_url=req.base_url,
            api_key=req.api_key,
            tools=req.tools,
            tool_choice=req.tool_choice,
            timeout_s=req.timeout_s,
            cancel_event=req.cancel_event,
            cancel_reason=req.cancel_reason,
            default_headers=req.default_headers,
            extra_params=req.extra_params,
            on_delta=req.on_delta,
            diagnostics=req.diagnostics,
        )


class DialectRegistry:
    """线程安全的方言多态注册表（支持按 Enum 或字符串键解析、热替换自定义方言）。"""

    def __init__(self) -> None:
        self._adapters: dict[str, DialectAdapter] = {}
        self._lock = threading.RLock()

    @classmethod
    def default(cls) -> "DialectRegistry":
        reg = cls()
        reg.register(OpenAICompletionsAdapter())
        reg.register(GoogleGenAIAdapter())
        reg.register(AnthropicAdapter())
        reg.register(OpenAIResponsesAdapter())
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
            from openbimagent.providers.dialects import DialectError

            raise DialectError(f"不支持的方言: {dialect!r}（已注册: {', '.join(self.names())}）")
        return adapter


_DEFAULT_DIALECT_REGISTRY = DialectRegistry.default()


def default_dialect_registry() -> DialectRegistry:
    return _DEFAULT_DIALECT_REGISTRY


__all__ = [
    "AnthropicAdapter",
    "DialectAdapter",
    "DialectChatRequest",
    "DialectRegistry",
    "GoogleGenAIAdapter",
    "OpenAICompletionsAdapter",
    "OpenAIResponsesAdapter",
    "default_dialect_registry",
]
