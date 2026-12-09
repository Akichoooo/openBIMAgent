"""纯内核端口协议层（Ports & Protocol Contracts）：消除 `core <-> orchestrator / deliver / mcp_clients` 循环依赖。"""

from __future__ import annotations

import importlib
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

AGENTS_DIR = Path(__file__).resolve().parents[3] / "agents"


class SubagentRuntimeError(RuntimeError):
    """请求、角色或运行时配置无效。"""


@runtime_checkable
class SubagentRuntimePort(Protocol):
    """Subagent 运行时抽象端口，面向 `core.loop` 与 `orchestrator.ipc` 解耦。"""

    def run(self, request: Any, *, parent_session: Any = None) -> Any: ...

    def submit(self, request: Any, *, parent_session: Any = None) -> Any: ...

    def status(self, request_id: str) -> Any: ...

    def cancel(self, request_id: str) -> bool: ...

    def join(self, request_id: str, *, timeout_s: float | None = None) -> Any: ...

    def resume(
        self,
        request_id: str,
        *,
        instruction: str,
        idempotency_key: str,
        requested_by: Any = None,
    ) -> tuple[Any, Any]: ...

    def steer(
        self,
        request_id: str,
        *,
        instruction: str,
        requested_by: Any = None,
    ) -> Any: ...

    def decide_approval(
        self,
        approval_id: str,
        *,
        approved: bool,
        decided_by: Any = None,
        reason: str = "",
    ) -> Any: ...


@runtime_checkable
class DeliverManifestPort(Protocol):
    """交付物不可变 Manifest 提交端口。"""

    def __call__(
        self,
        *,
        workdir: Path,
        artifacts: list[dict[str, Any]],
        idempotency_key: str,
        domain_gate_status: str,
        request_id: str,
        source_attempt_id: str,
        domain_gate_required: bool = True,
        lineage_id: str | None = None,
        attempt_number: int | None = None,
        resumed_from_request_id: str | None = None,
    ) -> Any: ...


@runtime_checkable
class ApiLookupPort(Protocol):
    """离线宿主 API 签名只读检索端口。"""

    def __call__(self, query: str, *, limit: int = 5) -> list[dict[str, Any]]: ...


_DEFAULT_DELIVER_MANIFEST_FN: Callable[..., Any] | None = None
_DEFAULT_API_LOOKUP_FN: Callable[..., list[dict[str, Any]]] | None = None
_DEFAULT_PROVIDER_REGISTRY_GETTER: Callable[[], Any] | None = None


def register_deliver_manifest_port(fn: Callable[..., Any]) -> None:
    global _DEFAULT_DELIVER_MANIFEST_FN
    _DEFAULT_DELIVER_MANIFEST_FN = fn


def resolve_deliver_manifest_port() -> Callable[..., Any]:
    if _DEFAULT_DELIVER_MANIFEST_FN is not None:
        return _DEFAULT_DELIVER_MANIFEST_FN
    return importlib.import_module("openbimagent.deliver.manifest").commit_delivery_manifest


def register_api_lookup_port(fn: Callable[..., list[dict[str, Any]]]) -> None:
    global _DEFAULT_API_LOOKUP_FN
    _DEFAULT_API_LOOKUP_FN = fn


def resolve_api_lookup_port() -> Callable[..., list[dict[str, Any]]]:
    if _DEFAULT_API_LOOKUP_FN is not None:
        return _DEFAULT_API_LOOKUP_FN
    return importlib.import_module("openbimagent.mcp_clients.vectorworks").lookup_vs_signatures


def resolve_default_provider_registry() -> Any:
    if _DEFAULT_PROVIDER_REGISTRY_GETTER is not None:
        return _DEFAULT_PROVIDER_REGISTRY_GETTER()
    return importlib.import_module("openbimagent.providers.registry").get_default_registry()


def build_subagent_request(**kwargs: Any) -> Any:
    cls = importlib.import_module("openbimagent.orchestrator.contracts").SubagentRequest
    return cls.create(**kwargs)


__all__ = [
    "AGENTS_DIR",
    "ApiLookupPort",
    "DeliverManifestPort",
    "SubagentRuntimeError",
    "SubagentRuntimePort",
    "build_subagent_request",
    "register_api_lookup_port",
    "register_deliver_manifest_port",
    "resolve_api_lookup_port",
    "resolve_default_provider_registry",
    "resolve_deliver_manifest_port",
]
