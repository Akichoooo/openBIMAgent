"""工作台 I/O 端点 Facade：共享状态/锁/路径解析 + 委托 server.workbench 子路由挂载。

设计约束：
- API key **只写不回显**：GET 仅暴露 ``key_set`` 布尔；``llm_baseline.local.toml`` 与 ``.env`` 均已被 gitignore。
- 管道角色 provider key 写入进程环境（即时生效）并持久化到 ``.env``（供 CLI/重启加载）。
- 路径与全局符号保留于本模块命名空间，确保测试对 ``openbimagent.server.workbench_io.*``
  的任何 ``monkeypatch.setattr`` 均可由 ``server.workbench.*`` 子路由动态感知。
"""

from __future__ import annotations

import json
import os
import re
import sys
import threading
import tomllib
from pathlib import Path
from typing import Any

import httpx  # noqa: F401 — 测试或调用方经由本模块命名空间 monkeypatch
from fastapi import FastAPI

from openbimagent.server.workbench import register_workbench_routes

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_BASELINE = _REPO_ROOT / "config" / "llm_baseline.local.toml"
_CUSTOM_PROVIDERS_FILE = _REPO_ROOT / "config" / "custom_providers.local.json"
_UPLOAD_INDEX = "index.json"
_MAX_UPLOAD_BYTES = 64 * 1024 * 1024

_providers_lock = threading.RLock()
_baseline_lock = threading.RLock()
_env_lock = threading.RLock()
_uploads_lock = threading.RLock()

_PRESET_PROVIDERS: list[dict[str, Any]] = []
_DEFAULT_CUSTOM_PROVIDERS: list[dict[str, Any]] = []

#: 第三方 MCP server 配置持久化文件（gitignore 的 .local.json）
_MCP_SERVERS_FILE = _REPO_ROOT / "config" / "mcp_servers.local.json"
_mcp_lock = threading.Lock()
_INITIAL_MCP_ENV: str | None = None
_INITIAL_MCP_ENV_CAPTURED = False

#: 管道角色（models.toml [providers.*].api_key_env）允许经设置页写入的环境变量白名单
_PROVIDER_ENV_KEYS = (
    "GLM_API_KEY",
    "GEMINI_API_KEY",
    "AGENTROUTER_API_KEY",
    "FREETOKENFAUCET_API_KEY",
)
_PLACEHOLDER_PREFIX = "sk-replace-me"


def _custom_providers_file() -> Path:
    override = os.environ.get("OPENBIMAGENT_CUSTOM_PROVIDERS")
    return Path(override) if override else _CUSTOM_PROVIDERS_FILE


def _read_custom_providers() -> list[dict[str, Any]]:
    path = _custom_providers_file()
    if not path.is_file():
        return []
    try:
        with _providers_lock:
            data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, list) else []
    except (json.JSONDecodeError, OSError):
        return []


def _write_custom_providers(providers: list[dict[str, Any]]) -> None:
    path = _custom_providers_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(providers, ensure_ascii=False, indent=2)
    with _providers_lock:
        tmp = path.with_suffix(".tmp")
        tmp.write_text(content, encoding="utf-8")
        tmp.replace(path)


def _find_provider(provider_id: str) -> tuple[dict[str, Any] | None, bool]:
    """返回 (provider, is_preset)。"""
    for p in _PRESET_PROVIDERS:
        if p.get("id") == provider_id:
            return p, True
    for p in _read_custom_providers():
        if p.get("id") == provider_id:
            return p, False
    return None, False


def _baseline_path() -> Path:
    override = os.environ.get("OPENBIMAGENT_LLM_BASELINE")
    return Path(override) if override else _DEFAULT_BASELINE


def _env_file() -> Path:
    override = os.environ.get("OPENBIMAGENT_ENV_FILE")
    return Path(override) if override else _REPO_ROOT / ".env"


def _uploads_dir() -> Path:
    override = os.environ.get("OPENBIMAGENT_UPLOADS_DIR")
    return Path(override) if override else _REPO_ROOT / "out" / "uploads"


def _toml_quote(value: str) -> str:
    escaped = (
        value.replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\n", "\\n")
        .replace("\r", "\\r")
        .replace("\t", "\\t")
    )
    return f'"{escaped}"'


def _write_toml_flat(path: Path, data: dict[str, Any]) -> None:
    """扁平 key=value TOML 序列化（llm_baseline.local.toml 为扁平结构）。"""
    lines: list[str] = []
    for key, value in data.items():
        if isinstance(value, bool):
            lines.append(f"{key} = {'true' if value else 'false'}")
        elif isinstance(value, (int, float)):
            lines.append(f"{key} = {value}")
        else:
            lines.append(f"{key} = {_toml_quote(str(value))}")
    with _baseline_lock:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def _read_baseline_raw() -> dict[str, Any]:
    path = _baseline_path()
    with _baseline_lock:
        if not path.is_file():
            return {}
        try:
            return tomllib.loads(path.read_text(encoding="utf-8"))
        except (tomllib.TOMLDecodeError, OSError):
            return {}


def _mcp_config_path() -> Path:
    override = os.environ.get("OPENBIMAGENT_MCP_CONFIG_FILE")
    return Path(override) if override else _MCP_SERVERS_FILE


def _read_mcp_config() -> dict[str, Any]:
    """持久化文件优先；回退进程环境 OPENBIMAGENT_MCP_SERVERS（条目含元数据键）。"""
    from openbimagent.mcp_clients.external import load_mcp_servers_config

    return load_mcp_servers_config()


def _apply_mcp_env(config: dict[str, Any]) -> None:
    """把保存的配置同步到进程环境（重启后由 external.attach_external_servers_from_env 挂载）。"""
    global _INITIAL_MCP_ENV, _INITIAL_MCP_ENV_CAPTURED
    if not _INITIAL_MCP_ENV_CAPTURED:
        _INITIAL_MCP_ENV = os.environ.get("OPENBIMAGENT_MCP_SERVERS")
        _INITIAL_MCP_ENV_CAPTURED = True
    os.environ["OPENBIMAGENT_MCP_SERVERS"] = json.dumps(config, ensure_ascii=False)


def _mcp_tools_payload() -> dict[str, list[str]]:
    """已挂载 server 的工具名清单（读全局 default_plugin_registry；只读不探测，失败降级为空）。"""
    tools: dict[str, list[str]] = {}
    try:
        from openbimagent.core.plugin import default_plugin_registry

        inv = default_plugin_registry.export_inventory()
        for cap, pid in (inv.get("capabilities_map") or {}).items():
            if str(pid).startswith("plugin.external.mcp."):
                tools.setdefault(str(pid).removeprefix("plugin.external.mcp."), []).append(str(cap))
    except Exception:  # noqa: BLE001 — registry 不可用时降级为空
        return {}
    return tools


def _settings_payload() -> dict[str, Any]:
    raw = _read_baseline_raw()
    key = str(raw.get("api_key", "")).strip()
    key_set = bool(key) and not key.startswith(_PLACEHOLDER_PREFIX)
    return {
        "status": "success",
        "baseline": {
            "configured": key_set,
            "model": raw.get("model"),
            "base_url": raw.get("base_url"),
            "api_key_set": key_set,
            "path": str(_baseline_path()),
        },
        "provider_keys": [{"env": name, "key_set": bool(os.environ.get(name))} for name in _PROVIDER_ENV_KEYS],
    }


def _update_env_file(updates: dict[str, str]) -> None:
    """把 key 写入 .env（同名键替换行，其余行保留；剔除键值中的换行符防止注入）。"""
    clean_updates: dict[str, str] = {}
    for raw_key, raw_val in updates.items():
        clean_key = re.sub(r"[\r\n=]+", "", str(raw_key)).strip()
        clean_val = re.sub(r"[\r\n]+", "", str(raw_val))
        if clean_key:
            clean_updates[clean_key] = clean_val
    if not clean_updates:
        return
    with _env_lock:
        existing: list[str] = []
        env_file = _env_file()
        if env_file.is_file():
            existing = env_file.read_text(encoding="utf-8").splitlines()
        remaining = [ln for ln in existing if not any(ln.startswith(f"{k}=") for k in clean_updates)]
        remaining.extend(f"{k}={v}" for k, v in clean_updates.items())
        env_file.write_text("\n".join(remaining) + "\n", encoding="utf-8")


def _safe_filename(name: str) -> str:
    base = Path(name).name.strip().replace(" ", "_")
    return re.sub(r"[^\w.\-一-鿿]", "", base) or "file.bin"


def _read_upload_index(uploads: Path) -> list[dict[str, Any]]:
    index = uploads / _UPLOAD_INDEX
    if not index.is_file():
        return []
    try:
        data = json.loads(index.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []
    return data if isinstance(data, list) else []


def add_workbench_io(app: FastAPI) -> None:
    """注册设置、宿主、记忆、上传与工程约束/权限端点（委托 server.workbench 子路由）。"""
    register_workbench_routes(app, sys.modules[__name__])
