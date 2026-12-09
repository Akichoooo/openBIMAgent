"""openBIMAgent 微内核插件系统与能力调度中枢 (Plugin Core & Capability Dispatcher)。

对标 DeepSeek-Harness 的 Cordis 微内核与 UI-Slots 架构：
  - BIMPlugin 插件基础规范与可逆生命周期 (setup / teardown)
  - 原子性注册与回滚保护 (Atomic Registration & Rollback)
  - 运行时能力调度中枢 (Runtime Capability Dispatch: registry.invoke())
  - BIMProfile 声明式领域专家组合与依赖校验
  - Profile 补丁层 (CapabilityOverride)：激活重定向能力绑定、停用自动还原 (patch layer)
  - 声明式 UI-Slots 前后端插槽映射
  - 能力策略门 (CapabilityPolicy)：三态 allow/prompt/forbidden + 最长前缀匹配
    (对标 Codex execpolicy：声明式规则、justification 进拒绝信息、prompt 需显式确认)
"""

from __future__ import annotations

import logging
import threading
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable

logger = logging.getLogger(__name__)


class PluginLifecycleState(StrEnum):
    """插件运行时状态。"""

    UNLOADED = "unloaded"
    LOADED = "loaded"
    ACTIVE = "active"
    DISABLED = "disabled"
    ERROR = "error"


@dataclass
class BIMPluginContext:
    """插件生命周期上下文。"""

    registry: PluginRegistry
    config: dict[str, Any] = field(default_factory=dict)
    state: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class UISlotSpec:
    """UI 插槽规格声明。"""

    slot_key: str
    plugin_id: str
    title: str
    description: str
    target_area: str  # "header" | "sidebar" | "chat" | "workbench" | "viewport"
    icon: str = "box"


class BIMPlugin:
    """openBIMAgent 标准插件基类。
    
    所有领域专家包 (Domain Packs)、求解器 (Solvers)、CAD 宿主驱动 (Hosts)
    及 UI 扩展均继承此类，并提供可执行的能力处理函数。
    """

    plugin_id: str
    name: str
    version: str = "1.0.0"
    description: str = ""
    author: str = "openBIMAgent Team"
    provides_capabilities: tuple[str, ...] = ()
    requires_capabilities: tuple[str, ...] = ()
    declared_slots: tuple[UISlotSpec, ...] = ()

    def __init__(self) -> None:
        self.state: PluginLifecycleState = PluginLifecycleState.LOADED
        self.error_message: str | None = None
        self._handlers: dict[str, Callable[..., Any]] = {}

    def setup(self, ctx: BIMPluginContext) -> None:
        """插件挂载初始化钩子。"""
        self.state = PluginLifecycleState.ACTIVE

    def teardown(self, ctx: BIMPluginContext) -> None:
        """插件卸载清理钩子（释放 socket、子进程、清理临时资源）。"""
        self.state = PluginLifecycleState.UNLOADED

    def register_handler(self, capability: str, handler: Callable[..., Any]) -> None:
        """注册能力执行处理器。"""
        self._handlers[capability] = handler

    def invoke_capability(self, capability: str, *args: Any, **kwargs: Any) -> Any:
        """执行插件提供的具体能力。"""
        if self.state != PluginLifecycleState.ACTIVE:
            raise RuntimeError(f"插件 {self.plugin_id} 当前非 ACTIVE 状态 ({self.state.value})，无法调度能力 {capability}")

        handler = self._handlers.get(capability)
        if handler is None:
            raise NotImplementedError(f"插件 {self.plugin_id} 声明了能力 {capability}，但未注册具体执行 Handler")

        return handler(*args, **kwargs)

    def has_handler(self, capability: str) -> bool:
        """检查插件是否已为指定能力注册执行 Handler（Profile 补丁层校验用）。"""
        return capability in self._handlers

    def get_info(self) -> dict[str, Any]:
        """导出插件元数据信息。"""
        return {
            "plugin_id": self.plugin_id,
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "author": self.author,
            "state": self.state.value,
            "provides_capabilities": list(self.provides_capabilities),
            "requires_capabilities": list(self.requires_capabilities),
            "declared_slots": [
                {
                    "slot_key": s.slot_key,
                    "title": s.title,
                    "description": s.description,
                    "target_area": s.target_area,
                    "icon": s.icon,
                }
                for s in self.declared_slots
            ],
        }


@dataclass(frozen=True)
class CapabilityOverride:
    """Profile 补丁层单元：把某项能力的提供者重定向到另一插件。

    对标 DSH Cordis patch layer 语义——不 fork 插件树，激活 Profile 时重定向
    能力绑定，停用时自动还原原绑定。典型用途：消融实验把
    ``solver:self_healing`` 补丁到单轮直连基线。
    """

    capability: str
    plugin_id: str
    reason: str = ""


class CapabilityPolicyDecision(StrEnum):
    """能力策略三态决策（对标 Codex execpolicy decision）。"""

    ALLOW = "allow"
    PROMPT = "prompt"  # 需人工确认：invoke 必须显式 confirm=True
    FORBIDDEN = "forbidden"


@dataclass(frozen=True)
class CapabilityPolicyRule:
    """能力策略规则：精确能力名或 ``前缀:*`` 通配。

    - ``rules:gb50289`` 仅匹配同名能力；``host:*`` 匹配一切 host: 前缀能力
    - 多条规则命中时取特异性最强（前缀最长）的一条；平局视为配置错误
    - justification 会原样进入拒绝信息（对标 execpolicy 的审批提示语义）
    """

    pattern: str
    decision: CapabilityPolicyDecision
    justification: str

    def matches(self, capability: str) -> bool:
        if self.pattern.endswith("*"):
            return capability.startswith(self.pattern[:-1])
        return capability == self.pattern

    @property
    def specificity(self) -> int:
        prefix_len = len(self.pattern[:-1]) if self.pattern.endswith("*") else len(self.pattern)
        return prefix_len * 2 + (0 if self.pattern.endswith("*") else 1)


class PluginPolicyForbiddenError(PermissionError):
    """能力被策略禁止 (forbidden / org_denied / toolset_denied)。"""

    def __init__(self, message: str = "", *, code: str = "policy_denied") -> None:
        super().__init__(message)
        self.code = code


class PluginPolicyPromptRequiredError(PermissionError):
    """能力需人工确认 (prompt)：invoke 必须显式 confirm=True。"""


# 默认治理策略：真机 CAD 宿主写入需人工确认（求解/规则/图谱等离线确定性能力放行）。
# 测试改写单例策略表后用本常量恢复，避免测试间策略状态泄漏。
DEFAULT_CAPABILITY_POLICIES: tuple[CapabilityPolicyRule, ...] = (
    CapabilityPolicyRule(
        pattern="cad_host:blender.execute",
        decision=CapabilityPolicyDecision.PROMPT,
        justification="真实 CAD 宿主受控写盘（启动 headless Blender 执行 typed plan），需人工确认",
    ),
    CapabilityPolicyRule(
        pattern="cad_host:vectorworks.execute",
        decision=CapabilityPolicyDecision.PROMPT,
        justification="真实 CAD 宿主受控写盘（VW 宿主 runner 执行 typed plan），需人工确认",
    ),
    CapabilityPolicyRule(
        pattern="memory:record",
        decision=CapabilityPolicyDecision.PROMPT,
        justification="写入跨会话长期记忆（MEMORY.md/USER.md 持久化），需人工确认",
    ),
    CapabilityPolicyRule(
        pattern="memory:delete",
        decision=CapabilityPolicyDecision.PROMPT,
        justification="删除长期记忆条目（跨会话持久化数据减损），需人工确认",
    ),
    CapabilityPolicyRule(
        pattern="mcp:*",
        decision=CapabilityPolicyDecision.PROMPT,
        justification="外部第三方 MCP server 工具（进程/网络面未知），fail-closed 需人工确认",
    ),
)


@dataclass(frozen=True)
class BIMProfile:
    """声明式工程专家 Profile（组合多个插件为一个专业领域方案）。

    overrides 为可选补丁层：激活 Profile 时重定向能力绑定，
    停用 Profile 时还原为激活前的原绑定。
    """

    profile_id: str
    name: str
    description: str
    plugin_ids: tuple[str, ...]
    overrides: tuple[CapabilityOverride, ...] = ()


class PluginRegistry:
    """插件注册中心与微内核调度器 (Microkernel Core)。"""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._plugins: dict[str, BIMPlugin] = {}
        self._profiles: dict[str, BIMProfile] = {}
        self._active_profiles: list[str] = []
        self._base_capabilities: dict[str, str] = {}  # plugin register 时的原始能力映射
        self._capabilities: dict[str, str] = {}  # capability_name -> plugin_id
        self._profile_patches: dict[str, dict[str, str | None]] = {}  # profile_id -> 激活前原绑定
        self._capability_policies: tuple[CapabilityPolicyRule, ...] = ()  # 已按特异性降序
        self._context = BIMPluginContext(registry=self)

    def _recompute_capabilities_locked(self) -> None:
        """基于插件原始绑定，按当前激活 Profile 顺序重放 overrides 重建能力路由表。"""
        rebuilt = dict(self._base_capabilities)
        for active_id in self._active_profiles:
            prof = self._profiles.get(active_id)
            if prof is None:
                continue
            for ov in prof.overrides:
                rebuilt[ov.capability] = ov.plugin_id
        self._capabilities = rebuilt

    def register(self, plugin: BIMPlugin, check_dependencies: bool = False) -> None:
        """原子性注册并挂载插件。
        
        保证：setup 成功后才提交能力映射，setup 失败时完全回滚，避免脏状态残留。
        """
        with self._lock:
            if plugin.plugin_id in self._plugins:
                raise ValueError(f"Plugin ID 已存在: {plugin.plugin_id}")

            if check_dependencies and plugin.requires_capabilities:
                missing = [req for req in plugin.requires_capabilities if req not in self._capabilities]
                if missing:
                    raise ValueError(f"插件 {plugin.plugin_id} 缺少前置依赖能力: {missing}")

            # 1. 尝试执行 setup 初始化
            try:
                plugin.setup(self._context)
            except Exception as exc:
                plugin.state = PluginLifecycleState.ERROR
                plugin.error_message = str(exc)
                logger.exception("插件 setup 失败，已执行原子回滚: %s: %s", plugin.plugin_id, exc)
                raise

            # 2. setup 成功后原子提交
            self._plugins[plugin.plugin_id] = plugin
            for cap in plugin.provides_capabilities:
                self._base_capabilities[cap] = plugin.plugin_id
            self._recompute_capabilities_locked()

            logger.info("插件原子加载成功: %s (v%s)", plugin.plugin_id, plugin.version)

    def unregister(self, plugin_id: str) -> None:
        """安全卸载插件并清理能力映射与资源。"""
        with self._lock:
            plugin = self._plugins.get(plugin_id)
            if plugin is None:
                return

            try:
                plugin.teardown(self._context)
            except Exception as exc:
                logger.error("插件 teardown 异常: %s: %s", plugin_id, exc)

            for cap in plugin.provides_capabilities:
                if self._base_capabilities.get(cap) == plugin_id:
                    del self._base_capabilities[cap]
            self._recompute_capabilities_locked()

            del self._plugins[plugin_id]
            logger.info("插件卸载完成: %s", plugin_id)

    def set_capability_policies(self, rules: tuple[CapabilityPolicyRule, ...] | list[CapabilityPolicyRule]) -> None:
        """整体替换能力策略表（失败关闭：任一规则非法或存在平局冲突即拒绝整表）。

        默认无策略 = 全部 allow（开放内核、治理显式开启）。策略属治理层，
        与 Profile 补丁层（组合层）正交：Profile 改绑定不改权限，策略改权限不改绑定。
        """
        validated: list[CapabilityPolicyRule] = []
        seen_rules: dict[str, CapabilityPolicyRule] = {}
        for rule in rules:
            pattern = rule.pattern
            if not pattern or (pattern.endswith("*") and len(pattern) < 2):
                raise ValueError(f"能力策略 pattern 非法（非空，'*' 只能作前缀通配尾符）: {pattern!r}")
            if "*" in pattern[:-1]:
                raise ValueError(f"能力策略 pattern 只允许尾部 '*': {pattern!r}")
            if not isinstance(rule.decision, CapabilityPolicyDecision):
                raise ValueError(f"能力策略 decision 非法: {rule.decision!r}")
            if not rule.justification or not rule.justification.strip():
                raise ValueError(f"能力策略 {pattern!r} 缺少 justification（拒绝信息必须可解释）")
            if pattern in seen_rules:
                if seen_rules[pattern].decision != rule.decision:
                    raise ValueError(f"策略规则存在平局冲突: {pattern!r}")
                raise ValueError(f"能力策略 pattern 重复: {pattern!r}")
            for prev in validated:
                if prev.specificity == rule.specificity and prev.decision != rule.decision:
                    p1 = prev.pattern.rstrip("*")
                    p2 = pattern.rstrip("*")
                    if prev.matches(p2) or rule.matches(p1):
                        raise ValueError(f"策略规则存在平局冲突: {prev.pattern!r} vs {pattern!r}")
            seen_rules[pattern] = rule
            validated.append(rule)
        with self._lock:
            self._capability_policies = tuple(
                sorted(validated, key=lambda item: (-item.specificity, item.pattern))
            )
        logger.info("能力策略表已更新: %d 条", len(validated))

    def capability_policy_for(self, capability: str) -> CapabilityPolicyRule | None:
        """返回命中的能力策略（特异性最强优先）；无策略表时返回 None。"""
        for rule in self._capability_policies:
            if rule.matches(capability):
                return rule
        return None

    def invoke(self, capability: str, *args: Any, confirm: bool = False, **kwargs: Any) -> Any:
        """通过微内核调度并执行某项能力 (Capability Dispatch)。

        策略门（对标 Codex execpolicy 三态）：
        - forbidden：直接拒绝，justification 进异常信息
        - prompt：必须显式 ``confirm=True`` 方可执行（人工确认语义）
        - allow / 无策略：直接放行
        """
        from openbimagent.core.governance import GovernanceDecision, default_governance_adapter

        gov = default_governance_adapter()
        with self._lock:
            verdict = gov.evaluate_capability(
                capability,
                registry=self,
                confirm=confirm,
                allow_prompt=True,
            )
            if verdict.decision is GovernanceDecision.DENY:
                raise PluginPolicyForbiddenError(verdict.reason, code=verdict.code)
            if verdict.decision is GovernanceDecision.PROMPT:
                raise PluginPolicyPromptRequiredError(verdict.reason)

            plugin_id = self._capabilities.get(capability)
            if plugin_id is None:
                raise ValueError(f"未找到提供能力 '{capability}' 的可用活跃插件。当前已提供能力: {list(self._capabilities.keys())}")

            plugin = self._plugins.get(plugin_id)
            if plugin is None or plugin.state != PluginLifecycleState.ACTIVE:
                raise RuntimeError(f"提供能力 '{capability}' 的插件 '{plugin_id}' 不可用 (state={getattr(plugin, 'state', None)})")

        # P1-2 hooks：pre_tool 可否决（fail-closed），post_tool 观测（成功/异常都触发）
        return gov.run_with_hooks(
            lambda: plugin.invoke_capability(capability, *args, **kwargs),
            hook_context={"capability": capability, "plugin_id": plugin_id, "confirm": confirm},
        )

    def get_plugin(self, plugin_id: str) -> BIMPlugin | None:
        """获取指定插件实例。"""
        return self._plugins.get(plugin_id)

    def list_plugins(self) -> list[BIMPlugin]:
        """获取所有已注册插件。"""
        return list(self._plugins.values())

    def has_capability(self, capability: str) -> bool:
        """检查指定能力是否已由某个插件提供。"""
        return capability in self._capabilities

    def get_provider_for_capability(self, capability: str) -> BIMPlugin | None:
        """获取提供某项能力的插件。"""
        pid = self._capabilities.get(capability)
        return self._plugins.get(pid) if pid else None

    def register_profile(self, profile: BIMProfile) -> None:
        """注册一个工程专家 Profile。"""
        with self._lock:
            self._profiles[profile.profile_id] = profile

    def get_profile(self, profile_id: str) -> BIMProfile | None:
        """获取 Profile。"""
        return self._profiles.get(profile_id)

    def list_profiles(self) -> list[BIMProfile]:
        """获取所有 Profiles。"""
        return list(self._profiles.values())

    def activate_profile(self, profile_id: str) -> list[str]:
        """激活一个 Profile：校验插件可用性，并应用补丁层能力重定向。"""
        with self._lock:
            profile = self._profiles.get(profile_id)
            if profile is None:
                raise ValueError(f"Profile 未找到: {profile_id}")

            missing_plugins: list[str] = []
            for pid in profile.plugin_ids:
                p = self._plugins.get(pid)
                if p is None or p.state != PluginLifecycleState.ACTIVE:
                    missing_plugins.append(pid)

            if missing_plugins:
                raise ValueError(f"Profile '{profile_id}' 包含不可用插件: {missing_plugins}")

            # 补丁层失败关闭校验：目标插件必须在 Profile 内、活跃且具备能力 Handler
            for ov in profile.overrides:
                if ov.plugin_id not in profile.plugin_ids:
                    raise ValueError(
                        f"Profile '{profile_id}' 补丁目标插件 {ov.plugin_id} 未列入 plugin_ids"
                    )
                target = self._plugins.get(ov.plugin_id)
                if target is None or target.state != PluginLifecycleState.ACTIVE:
                    raise ValueError(f"Profile '{profile_id}' 补丁目标插件不可用: {ov.plugin_id}")
                if not target.has_handler(ov.capability):
                    raise ValueError(
                        f"Profile '{profile_id}' 补丁目标 {ov.plugin_id} 未注册能力 {ov.capability} 的 Handler"
                    )

            # 更新激活顺序并基于原始绑定重放所有活跃 Profile（支持非 LIFO 停用精确还原）
            if profile_id in self._active_profiles:
                self._active_profiles.remove(profile_id)
            else:
                saved: dict[str, str | None] = {}
                for ov in profile.overrides:
                    if ov.capability not in saved:
                        saved[ov.capability] = self._capabilities.get(ov.capability)
                self._profile_patches[profile_id] = saved
            self._active_profiles.append(profile_id)
            self._recompute_capabilities_locked()
            for ov in profile.overrides:
                logger.info(
                    "Profile '%s' 补丁生效: %s -> %s (%s)",
                    profile_id,
                    ov.capability,
                    ov.plugin_id,
                    ov.reason or "无说明",
                )

            return list(profile.plugin_ids)

    def deactivate_profile(self, profile_id: str) -> None:
        """停用一个 Profile，并基于原始绑定重放剩余活跃 Profile 以精确还原能力绑定。"""
        with self._lock:
            was_active = profile_id in self._active_profiles
            if was_active:
                self._active_profiles.remove(profile_id)
            saved = self._profile_patches.pop(profile_id, None)
            if not was_active and saved is None:
                return
            self._recompute_capabilities_locked()
            logger.info("Profile '%s' 已停用并重算能力映射", profile_id)

    def export_inventory(self) -> dict[str, Any]:
        """导出 DSH 兼容的完整插件清单与 UI 插槽配置。"""
        active_plugins = [p for p in self._plugins.values() if p.state == PluginLifecycleState.ACTIVE]
        all_slots: list[dict[str, Any]] = []
        for p in active_plugins:
            for s in p.declared_slots:
                all_slots.append(
                    {
                        "slot_key": s.slot_key,
                        "plugin_id": p.plugin_id,
                        "title": s.title,
                        "description": s.description,
                        "target_area": s.target_area,
                        "icon": s.icon,
                    }
                )

        return {
            "plugin_count": len(self._plugins),
            "active_plugins": [p.get_info() for p in active_plugins],
            "total_capabilities": len(self._capabilities),
            "capabilities_map": dict(self._capabilities),
            "capability_policies": [
                {
                    "pattern": rule.pattern,
                    "decision": rule.decision.value,
                    "justification": rule.justification,
                }
                for rule in self._capability_policies
            ],
            "ui_slots": all_slots,
            "profiles": [
                {
                    "profile_id": pf.profile_id,
                    "name": pf.name,
                    "description": pf.description,
                    "plugin_ids": list(pf.plugin_ids),
                    "overrides": [
                        {
                            "capability": ov.capability,
                            "plugin_id": ov.plugin_id,
                            "reason": ov.reason,
                        }
                        for ov in pf.overrides
                    ],
                }
                for pf in self._profiles.values()
            ],
        }


_BOOTSTRAP_EXPORTS: frozenset[str] = frozenset({
    "AcademicBenchmarkPlugin",
    "CADHostBlenderPlugin",
    "CADHostVectorworksPlugin",
    "MemoryPlugin",
    "MunicipalDirectPlugin",
    "MunicipalUtilityPlugin",
    "NoopPhysicsAblationPlugin",
    "RuleCompliancePlugin",
    "SpatialGraphPlugin",
    "create_default_plugin_registry",
    "default_plugin_registry",
})


def __getattr__(name: str) -> Any:
    """PEP 562 惰性兼容转发：保持旧路径可用，同时不形成微内核反向依赖。"""
    if name in _BOOTSTRAP_EXPORTS:
        import importlib

        bootstrap = importlib.import_module("openbimagent.bootstrap")
        return getattr(bootstrap, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
