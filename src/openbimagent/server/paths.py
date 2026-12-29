"""Server 公共路径与共享工作流存储槽位（无横向耦合，消除 server 子模块循环依赖）。"""

from __future__ import annotations

import os
import threading
from pathlib import Path
from typing import Any, Callable

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_SESSIONS_DIR = _REPO_ROOT / "out" / "sessions"


class WorkflowError(ValueError):
    """Revision-bound municipal workflow domain error with HTTP status code."""

    def __init__(self, message: str, status: int = 409):
        super().__init__(message)
        self.status = status


def sessions_dir() -> Path:
    override = os.environ.get("OPENBIMAGENT_SESSIONS_DIR")
    return Path(override) if override else _DEFAULT_SESSIONS_DIR


_sessions_dir = sessions_dir

_WORKFLOW_LOCK = threading.Lock()
_DEFAULT_WORKFLOW_STORE: Any = None
_WORKFLOW_STORE_FACTORY: Callable[[Path], Any] | None = None
_LLM_RESOLVER: Callable[[], Any] | None = None


def register_llm_resolver(resolver: Callable[[], Any]) -> None:
    global _LLM_RESOLVER
    with _WORKFLOW_LOCK:
        _LLM_RESOLVER = resolver


def resolve_registered_llm() -> Any:
    with _WORKFLOW_LOCK:
        fn = _LLM_RESOLVER
    if fn is None:
        import importlib

        mod = importlib.import_module("openbimagent.server.chat")
        fn = mod._resolve_llm
    return fn()


def set_default_workflow_store(store: Any) -> None:
    global _DEFAULT_WORKFLOW_STORE
    with _WORKFLOW_LOCK:
        _DEFAULT_WORKFLOW_STORE = store


def get_default_workflow_store() -> Any:
    with _WORKFLOW_LOCK:
        return _DEFAULT_WORKFLOW_STORE


def register_workflow_store_factory(factory: Callable[[Path], Any]) -> None:
    global _WORKFLOW_STORE_FACTORY
    with _WORKFLOW_LOCK:
        _WORKFLOW_STORE_FACTORY = factory


def get_or_create_workflow_store(root: Path | None = None) -> Any:
    store = get_default_workflow_store()
    if store is not None:
        return store
    with _WORKFLOW_LOCK:
        factory = _WORKFLOW_STORE_FACTORY
    if factory is None:
        import importlib

        mod = importlib.import_module("openbimagent.server.municipal_workflow")
        factory = mod.MunicipalWorkflowStore
    target_root = root if root is not None else (sessions_dir() / "municipal")
    return factory(target_root)


__all__ = [
    "_DEFAULT_SESSIONS_DIR",
    "_sessions_dir",
    "WorkflowError",
    "get_default_workflow_store",
    "get_or_create_workflow_store",
    "register_workflow_store_factory",
    "sessions_dir",
    "set_default_workflow_store",
]
