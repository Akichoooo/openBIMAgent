"""统一工具与能力治理兼容适配器（Step 4 治理收口）。

把原先分散在三处的治理逻辑收口到同一套判定原语：
1. 组织级 requirements DENY 锁 (`core.requirements.is_org_denied`)；
2. 进程级 toolset 预设白名单 (`core.toolset.is_allowed`)；
3. 插件 CapabilityPolicyRule (`FORBIDDEN` / `PROMPT`)；
4. AgentLoop 工具权限规则 (`core.permissions.check_permission` + `lookup_api`/`execute_plan` ceiling)；
5. `HookBus` 生命周期钩子 (`pre_tool` veto / `post_tool` audit)。

保持轻量适配语义，不强行合并 AgentLoop 与 PluginRegistry 各自的底层执行契约。
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Callable, TypeVar

from openbimagent.core.hooks import HookBus, default_hook_bus
from openbimagent.core.permissions import (
    LocalPermissionMode,
    Permission,
    check_permission_with_mode,
    normalize_permission_mode,
)
from openbimagent.core.requirements import is_org_denied
from openbimagent.core.toolset import current_toolset
from openbimagent.core.toolset import is_allowed as toolset_is_allowed

T = TypeVar("T")


class GovernanceDecision(str, Enum):
    """统一治理判定结果。"""

    ALLOW = "allow"
    PROMPT = "prompt"
    DENY = "deny"
    UNAVAILABLE = "unavailable"


@dataclass(frozen=True)
class GovernanceVerdict:
    """单次能力或工具调用前的治理评估结果。"""

    decision: GovernanceDecision
    code: str
    reason: str = ""
    permission_key: str = ""
    org_locked: bool = False
    approval_required: bool = False
    policy_pattern: str | None = None


def build_tool_permission_key(name: str, args: dict[str, Any]) -> str:
    """生成工具权限查找键：bash 带命令，mcp_call 带 server.tool，其余用工具名。"""
    if name == "bash":
        return f"bash:{args.get('command', '')}"
    if name == "mcp_call":
        return f"mcp_call:{args.get('server', '')}.{args.get('tool', '')}"
    return name


class ToolGovernanceAdapter:
    """统一封装能力策略、工具权限与 HookBus 的轻量治理适配器。"""

    def evaluate_capability(
        self,
        capability: str,
        *,
        registry: Any = None,
        confirm: bool = False,
        allow_prompt: bool = True,
    ) -> GovernanceVerdict:
        """评估插件能力调用：org_locked -> toolset -> capability_policy。"""
        if is_org_denied(capability):
            return GovernanceVerdict(
                decision=GovernanceDecision.DENY,
                code="org_denied",
                reason=f"能力 '{capability}' 被组织 requirements 锁定 DENY",
                permission_key=capability,
                org_locked=True,
            )
        if not toolset_is_allowed(capability):
            return GovernanceVerdict(
                decision=GovernanceDecision.DENY,
                code="toolset_denied",
                reason=f"工具集 {current_toolset()} 不允许能力 {capability}",
                permission_key=capability,
            )
        policy = registry.capability_policy_for(capability) if registry is not None else None
        if policy is not None:
            decision_value = getattr(policy.decision, "value", str(policy.decision))
            if decision_value == "forbidden":
                return GovernanceVerdict(
                    decision=GovernanceDecision.DENY,
                    code="policy_denied",
                    reason=f"能力 '{capability}' 被策略禁止 (pattern={policy.pattern}): {policy.justification}",
                    permission_key=capability,
                    policy_pattern=policy.pattern,
                )
            if decision_value == "prompt":
                if not allow_prompt:
                    return GovernanceVerdict(
                        decision=GovernanceDecision.UNAVAILABLE,
                        code="approval_binding_required",
                        reason="Direct invocation has no bound approval; use the run approval workflow",
                        permission_key=capability,
                        approval_required=True,
                        policy_pattern=policy.pattern,
                    )
                if not confirm:
                    return GovernanceVerdict(
                        decision=GovernanceDecision.PROMPT,
                        code="prompt_required",
                        reason=(
                            f"能力 '{capability}' 需人工确认 (pattern={policy.pattern}): "
                            f"{policy.justification}；调用方须显式传 confirm=True"
                        ),
                        permission_key=capability,
                        approval_required=True,
                        policy_pattern=policy.pattern,
                    )
        return GovernanceVerdict(
            decision=GovernanceDecision.ALLOW,
            code="allow",
            permission_key=capability,
        )

    def evaluate_tool_call(
        self,
        name: str,
        args: dict[str, Any],
        permission_rules: dict[str, Permission] | None = None,
        *,
        permission_key: str | None = None,
        permission_mode: LocalPermissionMode | str = LocalPermissionMode.DEFAULT,
    ) -> GovernanceVerdict:
        """评估 AgentLoop 工具调用：org_locked -> permission_mode + role permission -> read/write ceiling。"""
        perm_key = permission_key or build_tool_permission_key(name, args)
        if is_org_denied(perm_key):
            return GovernanceVerdict(
                decision=GovernanceDecision.DENY,
                code="org_denied",
                reason=f"工具 {perm_key} 被组织 requirements 锁定 DENY(F8,覆盖角色配置)。",
                permission_key=perm_key,
                org_locked=True,
            )
        mode = normalize_permission_mode(permission_mode)
        perm = check_permission_with_mode(
            perm_key,
            permission_rules,
            mode=mode,
            is_external=(name == "external_directory"),
            args=args,
        )
        if mode is LocalPermissionMode.DEFAULT:
            if name == "mcp_call" and args.get("tool") == "lookup_api" and perm is Permission.ASK:
                perm = Permission.ALLOW
            if name == "mcp_call" and args.get("tool") == "execute_plan" and perm is Permission.ALLOW:
                perm = Permission.ASK
        elif mode is LocalPermissionMode.AUTO:
            mcp_tool = str(args.get("tool") or "")
            if (
                name == "mcp_call"
                and (mcp_tool in {"execute_vs_code", "execute_blender_code", "execute_code"} or mcp_tool.endswith("_code"))
                and perm is Permission.ALLOW
            ):
                perm = Permission.ASK

        if perm is Permission.DENY:
            return GovernanceVerdict(
                decision=GovernanceDecision.DENY,
                code="permission_denied",
                reason=f"工具 {perm_key} 被权限规则拒绝(deny)。",
                permission_key=perm_key,
            )
        if perm is Permission.ASK:
            return GovernanceVerdict(
                decision=GovernanceDecision.PROMPT,
                code="approval_required",
                reason=f"工具 {perm_key} 需要人工审批确认。",
                permission_key=perm_key,
                approval_required=True,
            )
        return GovernanceVerdict(
            decision=GovernanceDecision.ALLOW,
            code="allow",
            permission_key=perm_key,
        )

    def run_with_hooks(
        self,
        fn: Callable[[], T],
        *,
        hook_context: dict[str, Any],
        hook_bus: HookBus | None = None,
    ) -> T:
        """执行工具/能力前后统一触发 pre_tool 否决检查与 post_tool 审计发射。"""
        bus = hook_bus or default_hook_bus()
        bus.check("pre_tool", **hook_context)
        try:
            result = fn()
        except Exception as exc:
            bus.emit("post_tool", **hook_context, error=str(exc))
            raise
        bus.emit("post_tool", **hook_context, result=type(result).__name__)
        return result


_DEFAULT_GOVERNANCE_ADAPTER = ToolGovernanceAdapter()


def default_governance_adapter() -> ToolGovernanceAdapter:
    """获取默认全局工具与能力治理适配器。"""
    return _DEFAULT_GOVERNANCE_ADAPTER


__all__ = [
    "GovernanceDecision",
    "GovernanceVerdict",
    "ToolGovernanceAdapter",
    "build_tool_permission_key",
    "default_governance_adapter",
]
