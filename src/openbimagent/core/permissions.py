"""权限三态(ask/allow/deny)+ 工具 glob 匹配。

对应文档:
- docs/architecture/COMPONENTS.md §7 安全与权限(定稿)
- docs/architecture/COMPONENTS.md §2.4 agents frontmatter 的 permissions 字段

默认策略:读 allow、MCP 写 ask、`execute_*_code` ask;
execute_blender_code / run_script 另走 AST allowlist + 操作前快照 + 危险 API 审批(§7)。
"""

from __future__ import annotations

import fnmatch
import json
import os
import shlex
import threading
from enum import StrEnum
from pathlib import Path
from typing import Any, Mapping


class Permission(StrEnum):
    """权限三态:ask=弹审批,allow=直接放行,deny=硬拒。"""

    ASK = "ask"
    ALLOW = "allow"
    DENY = "deny"


class LocalPermissionMode(StrEnum):
    """全局运行权限四档切换（对标 Claude/Codex Harness）。"""

    REQUEST_REVIEW = "request_review"
    DEFAULT = "default"
    AUTO = "auto"
    TURBO = "turbo"


LOCAL_PERMISSION_MODE_META: dict[LocalPermissionMode, dict[str, str]] = {
    LocalPermissionMode.REQUEST_REVIEW: {
        "label": "Requests Review",
        "title": "全程人工审批",
        "description": "所有命令与工具调用（含读文件与 API 查询）均需人工逐条审批确认",
        "risk": "strict",
    },
    LocalPermissionMode.DEFAULT: {
        "label": "Default",
        "title": "标准审批门禁",
        "description": "只读与 API 查询自动放行；写入、脚本执行、外部目录与高危命令弹窗审批",
        "risk": "balanced",
    },
    LocalPermissionMode.AUTO: {
        "label": "Auto",
        "title": "工作区自治（高危保留审批）",
        "description": "工作区内读写、typed execute_plan 与安全测试命令自动放行；自由脚本、外部目录与破坏性命令仍需审批",
        "risk": "elevated",
    },
    LocalPermissionMode.TURBO: {
        "label": "Turbo",
        "title": "极速全放行（组织 DENY 锁仍生效）",
        "description": "跳过本地交互式审批弹窗以加速批量求解，但组织级 DENY 锁与核心自我保护路径硬约束始终有效",
        "risk": "high",
    },
}


def normalize_permission_mode(mode: LocalPermissionMode | str | None) -> LocalPermissionMode:
    """将用户输入/持久化的权限档位严格归一化为 LocalPermissionMode。"""
    if mode is None:
        return LocalPermissionMode.DEFAULT
    if isinstance(mode, LocalPermissionMode):
        return mode
    raw = str(mode).strip().lower()
    if not raw:
        return LocalPermissionMode.DEFAULT
    aliases = {
        "plan": LocalPermissionMode.REQUEST_REVIEW.value,
        "agent": LocalPermissionMode.DEFAULT.value,
        "yolo": LocalPermissionMode.TURBO.value,
    }
    raw = aliases.get(raw, raw)
    return LocalPermissionMode(raw)


DEFAULT_RULES: dict[str, Permission] = {
    "read": Permission.ALLOW,
    "mcp_*": Permission.ASK,
    "execute_*_code": Permission.ASK,
}
"""全局默认规则(COMPONENTS §7);角色 frontmatter 的 permissions 在此基础上覆盖。"""


def _is_glob(pattern: str) -> bool:
    return any(ch in pattern for ch in "*?[")


def check_permission(tool_name: str, rules: Mapping[str, Permission] | None = None) -> Permission:
    """按工具名查权限:精确名 > glob(fnmatch 风格,最长 pattern 优先)> 默认 ask。

    tool_name 可带参数摘要(如 ``bash:rm -rf /``),此时同时试全名与基名(``:`` 前段),
    规则如 ``bash:rm *`` 可精确拦截危险命令。合并顺序:DEFAULT_RULES ← 角色 frontmatter 覆盖。

    规则值一律归一化为 Permission 枚举(字符串 "ask" 也强制成 Permission.ASK):
    否则调用方传入字符串规则时 ``perm is Permission.ASK`` 判空会**静默跳过审批门**
    (fail-open 漏洞);非法值在归一化时直接抛错(fail-loud)。
    """
    merged: dict[str, Permission] = {
        key: (value if isinstance(value, Permission) else Permission(value))
        for key, value in {**DEFAULT_RULES, **(rules or {})}.items()
    }
    base = tool_name.split(":", 1)[0]
    # 优先级:精确全名 > glob 全名(最长 pattern)> 精确基名 > glob 基名(最长 pattern)> 默认 ask
    if tool_name in merged and not _is_glob(tool_name):
        return merged[tool_name]
    for key in (tool_name, base):
        if key != tool_name and key in merged and not _is_glob(key):
            return merged[key]
        best: Permission | None = None
        best_len = -1
        for pattern, perm in merged.items():
            if _is_glob(pattern) and fnmatch.fnmatchcase(key, pattern) and len(pattern) > best_len:
                best, best_len = perm, len(pattern)
        if best is not None:
            return best
    return Permission.ASK


_DANGEROUS_SHELL_TOKENS = (";", "&&", "||", "|", ">", "<", "`", "$(", "\n", "\r")
_DANGEROUS_BASH_FIRST_TOKENS = frozenset(
    {
        "rm",
        "del",
        "rmdir",
        "erase",
        "rd",
        "mv",
        "move",
        "curl",
        "wget",
        "powershell",
        "pwsh",
        "iwr",
        "invoke-webrequest",
        "chmod",
        "chown",
        "kill",
        "taskkill",
        "shutdown",
        "format",
        "mkfs",
        "dd",
    }
)
_SAFE_BASH_FIRST_TOKENS = frozenset(
    {
        "pytest",
        "ruff",
        "ls",
        "dir",
        "pwd",
        "echo",
        "cat",
        "type",
        "head",
        "tail",
        "which",
        "where",
        "findstr",
        "rg",
        "grep",
    }
)


def _is_safe_auto_bash(command: str) -> bool:
    """AUTO 模式下识别只读与常规验证类安全 bash 命令；高危/链式/未知命令保留审批。"""
    cmd = (command or "").strip()
    if not cmd:
        return False
    if any(tok in cmd for tok in _DANGEROUS_SHELL_TOKENS):
        return False
    try:
        tokens = shlex.split(cmd, posix=True)
    except ValueError:
        return False
    if not tokens:
        return False
    head = tokens[0].rsplit("/", 1)[-1].rsplit("\\", 1)[-1].lower()
    if head in _DANGEROUS_BASH_FIRST_TOKENS:
        return False
    if head in _SAFE_BASH_FIRST_TOKENS:
        return True
    if head == "git":
        sub = tokens[1].lower() if len(tokens) > 1 else ""
        return sub in {"status", "diff", "log", "show", "branch"}
    if head in {"python", "python3", "py"}:
        if len(tokens) >= 3 and tokens[1] == "-m":
            return tokens[2].lower() in {"pytest", "ruff", "unittest"}
        return False
    if head in {"npm", "npx"}:
        joined = " ".join(t.lower() for t in tokens[:3])
        return joined in {"npm test", "npm run test", "npx tsc"}
    return False


def check_permission_with_mode(
    tool_name: str,
    rules: Mapping[str, Permission] | None = None,
    mode: LocalPermissionMode | str = LocalPermissionMode.DEFAULT,
    *,
    is_external: bool = False,
    args: Mapping[str, Any] | None = None,
) -> Permission:
    """结合四档 LocalPermissionMode 与显式规则评估最终三态权限。

    不变量：任何显式 DENY 规则在四档模式下均恒定生效（绝不被 AUTO / TURBO 越权覆盖）。
    """
    normalized = normalize_permission_mode(mode)
    explicit = check_permission(tool_name, rules)
    if explicit is Permission.DENY:
        return Permission.DENY
    base = tool_name.split(":", 1)[0]

    if normalized is LocalPermissionMode.REQUEST_REVIEW:
        return Permission.ASK

    if normalized is LocalPermissionMode.DEFAULT:
        if is_external or base == "external_directory":
            ext_perm = check_permission("external_directory", rules)
            return Permission.DENY if ext_perm is Permission.DENY else ext_perm
        return explicit

    if normalized is LocalPermissionMode.TURBO:
        return Permission.ALLOW

    # LocalPermissionMode.AUTO: 工作区内安全操作 + typed execute_plan 自动放行；
    # 自由脚本执行、外部目录与高危/未知 shell 命令保留人工审批。
    if is_external or base == "external_directory":
        return Permission.ASK
    if base == "bash":
        raw_cmd = ""
        if args and isinstance(args.get("command"), str):
            raw_cmd = str(args.get("command") or "")
        elif ":" in tool_name:
            raw_cmd = tool_name.split(":", 1)[1]
        return Permission.ALLOW if _is_safe_auto_bash(raw_cmd) else Permission.ASK
    if base in {"execute_code", "execute_vs_code", "execute_blender_code"}:
        return Permission.ASK
    if base == "mcp_call":
        mcp_tool = str((args or {}).get("tool") or "")
        if not mcp_tool and ":" in tool_name:
            mcp_tool = tool_name.split(":", 1)[1].split(".")[-1]
        if mcp_tool in {"execute_vs_code", "execute_blender_code", "execute_code"} or mcp_tool.endswith("_code"):
            return Permission.ASK
        return Permission.ALLOW
    if base in {
        "read",
        "write",
        "edit",
        "vision_check",
        "deliver",
        "subagent",
        "execute_plan",
        "execute_blender_plan",
        "execute_vectorworks_plan",
    }:
        return Permission.ALLOW
    return explicit


_PERM_MODE_LOCK = threading.RLock()
_PROCESS_PERMISSION_MODE: LocalPermissionMode | None = None


def _permission_mode_file() -> Path | None:
    override = os.environ.get("OPENBIMAGENT_PERMISSIONS_FILE")
    return Path(override) if override else None


def get_process_permission_mode() -> LocalPermissionMode:
    """读取当前进程全局权限档位（如设置了持久化文件则同步回读）。"""
    global _PROCESS_PERMISSION_MODE
    with _PERM_MODE_LOCK:
        path = _permission_mode_file()
        if path is not None and path.is_file():
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(data, dict) and data.get("permission_mode"):
                    _PROCESS_PERMISSION_MODE = normalize_permission_mode(data["permission_mode"])
            except (OSError, json.JSONDecodeError, ValueError):
                pass
        return _PROCESS_PERMISSION_MODE or LocalPermissionMode.DEFAULT


def set_process_permission_mode(mode: LocalPermissionMode | str) -> LocalPermissionMode:
    """设置全局运行权限档位（可选持久化到 OPENBIMAGENT_PERMISSIONS_FILE）。"""
    global _PROCESS_PERMISSION_MODE
    normalized = normalize_permission_mode(mode)
    with _PERM_MODE_LOCK:
        _PROCESS_PERMISSION_MODE = normalized
        path = _permission_mode_file()
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(
                json.dumps({"permission_mode": normalized.value}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        return normalized


def reset_process_permission_mode() -> LocalPermissionMode:
    """恢复默认全局权限档位。"""
    return set_process_permission_mode(LocalPermissionMode.DEFAULT)
