"""Agent 内核:极简循环、SSE 事件类型、权限四档模型与插件微内核注册中心。

对应文档:ARCHITECTURE.md §0 原则 4(极简内核);COMPONENTS.md §2.1(loop)、§7(权限)。
"""

from __future__ import annotations

import importlib
from typing import Any

from openbimagent.core.plugin import (
    BIMPlugin,
    BIMPluginContext,
    BIMProfile,
    CapabilityOverride,
    CapabilityPolicyDecision,
    CapabilityPolicyRule,
    PluginLifecycleState,
    PluginPolicyForbiddenError,
    PluginPolicyPromptRequiredError,
    PluginRegistry,
)
from openbimagent.core.plugin_loader import (
    MANIFEST_FILENAME,
    PLUGINS_DIR_ENV,
    PluginLoaderError,
    load_external_plugins,
)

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
    if name in _BOOTSTRAP_EXPORTS:
        return getattr(importlib.import_module("openbimagent.bootstrap"), name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


__all__ = [
    "AcademicBenchmarkPlugin",
    "BIMPlugin",
    "BIMPluginContext",
    "BIMProfile",
    "CADHostBlenderPlugin",
    "CADHostVectorworksPlugin",
    "CapabilityOverride",
    "CapabilityPolicyDecision",
    "CapabilityPolicyRule",
    "MANIFEST_FILENAME",
    "MemoryPlugin",
    "MunicipalDirectPlugin",
    "MunicipalUtilityPlugin",
    "PLUGINS_DIR_ENV",
    "PluginLifecycleState",
    "PluginLoaderError",
    "PluginPolicyForbiddenError",
    "PluginPolicyPromptRequiredError",
    "PluginRegistry",
    "RuleCompliancePlugin",
    "SpatialGraphPlugin",
    "create_default_plugin_registry",
    "default_plugin_registry",
    "load_external_plugins",
]
