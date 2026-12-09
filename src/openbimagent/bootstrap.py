"""系统级插件装配与默认组合根 (Composition Root)。

将具体的领域/宿主/评测插件实现与默认 `PluginRegistry` 装配集中于顶层模块，
避免微内核 `openbimagent.core.plugin` 反向依赖 `utility` / `assembly` / `benchmark`。
"""

from __future__ import annotations

from openbimagent.core.plugin import (
    DEFAULT_CAPABILITY_POLICIES,
    BIMPlugin,
    BIMPluginContext,
    BIMProfile,
    CapabilityOverride,
    PluginRegistry,
    UISlotSpec,
)
from openbimagent.core.plugin_loader import load_external_plugins


class MunicipalUtilityPlugin(BIMPlugin):
    """市政管线综合求解器核心插件。"""

    plugin_id = "plugin.core.municipal_utility"
    name = "市政管网确定性求解器"
    version = "1.5.0"
    description = "提供重力流、多节点管网、A* 标高自适应走廊、水力流速与规则自愈求解器"
    provides_capabilities = (
        "solver:straight_gravity",
        "solver:network_gravity",
        "solver:grid_route",
        "solver:hydraulic",
        "solver:self_healing",
        "solver:utility_physics",
        "repair:municipal_candidate",
    )
    declared_slots = (
        UISlotSpec(
            slot_key="workbench:tab.compiled_ir",
            plugin_id="plugin.core.municipal_utility",
            title="Compiled IR",
            description="CompiledUtilityIR v1.0 不可变几何与拓扑定义",
            target_area="workbench",
            icon="code",
        ),
        UISlotSpec(
            slot_key="chat:card.hydraulic_calc",
            plugin_id="plugin.core.municipal_utility",
            title="水力核算卡片",
            description="Manning 均匀流速与容量裕量核算结果卡片",
            target_area="chat",
            icon="activity",
        ),
    )

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.utility import (
            get_physics_solver,
            get_repair_strategy,
            solve_grid_route,
            solve_hydraulic_network,
            solve_network_gravity_utility,
            solve_self_healing_route,
            solve_straight_gravity_utility,
        )

        self.register_handler("solver:straight_gravity", solve_straight_gravity_utility)
        self.register_handler("solver:network_gravity", solve_network_gravity_utility)
        self.register_handler("solver:grid_route", solve_grid_route)
        self.register_handler("solver:hydraulic", solve_hydraulic_network)
        self.register_handler("solver:self_healing", solve_self_healing_route)

        def _utility_physics_cap(request=None):
            port = get_physics_solver("straight_gravity")
            return port if request is None else port.solve(request)

        def _repair_cap(candidate=None, **kw):
            strategy = get_repair_strategy("cegis_pareto_sandbox")
            return strategy if candidate is None else strategy.propose(candidate, **kw)

        self.register_handler("solver:utility_physics", _utility_physics_cap)
        self.register_handler("repair:municipal_candidate", _repair_cap)


class RuleCompliancePlugin(BIMPlugin):
    """国家标准自动合规审查 (ACC) 插件。"""

    plugin_id = "plugin.core.rule_compliance"
    name = "GB 50289-2016 规范审查引擎"
    version = "1.1.0"
    description = "提供管线综合间距、覆土深度、最小坡度与防淤流速 4 态判定与签名证据包"
    provides_capabilities = (
        "rules:gb50289",
        "evidence:municipal_bundle",
    )
    declared_slots = (
        UISlotSpec(
            slot_key="workbench:tab.rules_tree",
            plugin_id="plugin.core.rule_compliance",
            title="GB 50289 规则树",
            description="国家标准四态审查判定树与证据溯源",
            target_area="workbench",
            icon="check-circle",
        ),
        UISlotSpec(
            slot_key="workbench:tab.artifacts",
            plugin_id="plugin.core.rule_compliance",
            title="交付工件清单",
            description="IFC4X3 / IDS 1.0 / VWX 不可变清单",
            target_area="workbench",
            icon="file-text",
        ),
    )

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.utility import (
            compile_municipal_rule_evidence_bundle,
            compile_municipal_rule_set,
        )

        self.register_handler("rules:gb50289", compile_municipal_rule_set)
        self.register_handler("evidence:municipal_bundle", compile_municipal_rule_evidence_bundle)


class CADHostBlenderPlugin(BIMPlugin):
    """Blender 5.2 真实三维 CAD 宿主驱动插件。"""

    plugin_id = "plugin.host.blender_mcp"
    name = "Blender 3D CAD 宿主驱动"
    version = "5.2.1"
    description = "基于 Blender MCP 的高保真 3D 几何建模、材质赋予与离线渲染快照"
    provides_capabilities = (
        "cad_host:blender",
        "cad_host:blender.execute",
    )
    declared_slots = (
        UISlotSpec(
            slot_key="header:status.blender_mcp",
            plugin_id="plugin.host.blender_mcp",
            title="Blender MCP",
            description="Blender 5.2.0 LTS 宿主连接状态指示灯",
            target_area="header",
            icon="box",
        ),
        UISlotSpec(
            slot_key="workbench:tab.viewport_3d",
            plugin_id="plugin.host.blender_mcp",
            title="3D 视口",
            description="WebGL Three.js 交互式 3D 管道与视口渲染",
            target_area="workbench",
            icon="eye",
        ),
    )

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.assembly.blender_plan import BlenderBuilder

        self.register_handler("cad_host:blender", lambda ir, **kw: BlenderBuilder().build(ir, **kw))

        def _execute_real(ir, output_path=None, **_ignored):
            from openbimagent.assembly.blender_host_executor import execute_blender_export

            return execute_blender_export(ir, output_path=output_path)

        self.register_handler("cad_host:blender.execute", _execute_real)


class CADHostVectorworksPlugin(BIMPlugin):
    """Vectorworks 2024 工程 CAD 宿主驱动插件。"""

    plugin_id = "plugin.host.vectorworks_mcp"
    name = "Vectorworks 2024 CAD 宿主驱动"
    version = "2024.0.1"
    description = "基于 Vectorworks MCP 的工程施工图、2D/3D 混合图元与 VWX 原生工件生成"
    provides_capabilities = (
        "cad_host:vectorworks",
        "cad_host:vectorworks.execute",
    )
    declared_slots = (
        UISlotSpec(
            slot_key="header:status.vwx_mcp",
            plugin_id="plugin.host.vectorworks_mcp",
            title="Vectorworks MCP",
            description="Vectorworks 2024 工程 CAD 宿主状态指示灯",
            target_area="header",
            icon="layers",
        ),
    )

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.assembly.vectorworks_plan import VectorworksBuilder

        self.register_handler("cad_host:vectorworks", lambda ir, **kw: VectorworksBuilder().build(ir, **kw))

        def _execute_real(ir, output_path=None, **_ignored):
            from openbimagent.assembly.vectorworks_host_executor import execute_vectorworks_export

            return execute_vectorworks_export(ir, output_path=output_path)

        self.register_handler("cad_host:vectorworks.execute", _execute_real)


class SpatialGraphPlugin(BIMPlugin):
    """三维空间拓扑图谱引擎插件。"""

    plugin_id = "plugin.engine.spatial_graph"
    name = "3D Spatial Graph 空间图谱引擎"
    version = "1.0.0"
    description = "提供空间邻域检索、三维管线垂直交叉分析与水力 DAG 有向无环性验证"
    provides_capabilities = (
        "graph:spatial_3d",
        "graph:dag_verifier",
    )
    declared_slots = (
        UISlotSpec(
            slot_key="workbench:tab.spatial_graph",
            plugin_id="plugin.engine.spatial_graph",
            title="空间图谱 & 自愈",
            description="3D 拓扑图谱 DAG 分析与规则自愈闭环时间线",
            target_area="workbench",
            icon="share-2",
        ),
    )

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.utility import SpatialBIMGraph

        self.register_handler("graph:spatial_3d", SpatialBIMGraph.build_from_ir)
        self.register_handler("graph:dag_verifier", lambda ir: SpatialBIMGraph.build_from_ir(ir).check_hydraulic_dag())


class AcademicBenchmarkPlugin(BIMPlugin):
    """BIMBench-Municipal 学术实验与消融评测插件。"""

    plugin_id = "plugin.benchmark.academic_suite"
    name = "BIMBench 学术实验套件"
    version = "2026.1.0"
    description = "自动化执行 B1–B10 消融实验与论文标准量化对比指标生成"
    requires_capabilities = (
        "solver:self_healing",
        "rules:gb50289",
    )
    provides_capabilities = ("benchmark:academic_ablation",)
    declared_slots = ()

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.benchmark.academic_bench import run_academic_benchmark

        self.register_handler("benchmark:academic_ablation", run_academic_benchmark)


class MunicipalDirectPlugin(BIMPlugin):
    """消融实验直连基线插件：关闭冲突驱动自愈的单轮求解。"""

    plugin_id = "plugin.ablation.direct_solver"
    name = "无自愈直连求解基线"
    version = "1.0.0"
    description = "消融对照组：max_iterations=1 单轮直连求解，关闭缓冲区膨胀与重规划自愈循环"
    provides_capabilities = ("solver:direct_no_healing",)

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.utility.repair_adapters import get_repair_strategy
        from openbimagent.utility.self_healing_route import solve_self_healing_route
        from openbimagent.utility.solver_adapters import get_physics_solver

        def _direct_no_healing(
            *,
            network_input,
            route_input,
            rule_set=None,
            synthetic_obstacles=(),
            max_iterations=1,
        ):
            return solve_self_healing_route(
                network_input=network_input,
                route_input=route_input,
                rule_set=rule_set,
                synthetic_obstacles=synthetic_obstacles,
                max_iterations=1,
            )

        self.register_handler("solver:direct_no_healing", _direct_no_healing)
        self.register_handler("solver:self_healing", _direct_no_healing)
        self.register_handler(
            "solver:utility_physics",
            lambda request=None: get_physics_solver("direct_passthrough")
            if request is None
            else get_physics_solver("direct_passthrough").solve(request),
        )
        self.register_handler(
            "repair:municipal_candidate",
            lambda candidate=None, **kw: get_repair_strategy("noop_repair")
            if candidate is None
            else get_repair_strategy("noop_repair").propose(candidate, **kw),
        )


class NoopPhysicsAblationPlugin(BIMPlugin):
    """消融实验旁路基线插件：绕过物理求解并保持 Domain Gate fail-closed (UNKNOWN)。"""

    plugin_id = "plugin.ablation.noop_physics"
    name = "旁路物理求解消融基线"
    version = "1.0.0"
    description = "消融对照组：旁路前向物理求解，输出 compiled_ir=None 供门禁对比测试"
    provides_capabilities = ("solver:noop_physics",)

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.utility.repair_adapters import get_repair_strategy
        from openbimagent.utility.solver_adapters import get_physics_solver

        self.register_handler(
            "solver:noop_physics",
            lambda request=None: get_physics_solver("noop")
            if request is None
            else get_physics_solver("noop").solve(request),
        )
        self.register_handler(
            "solver:utility_physics",
            lambda request=None: get_physics_solver("noop")
            if request is None
            else get_physics_solver("noop").solve(request),
        )
        self.register_handler(
            "repair:municipal_candidate",
            lambda candidate=None, **kw: get_repair_strategy("noop_repair")
            if candidate is None
            else get_repair_strategy("noop_repair").propose(candidate, **kw),
        )


class MemoryPlugin(BIMPlugin):
    """长期记忆能力；写入/删除由注册表的 prompt 策略保护。"""

    plugin_id = "plugin.core.memory"
    name = "轻量记忆层"
    version = "1.0.0"
    description = "MEMORY.md/USER.md 持久化记忆；写入和删除需人工确认"
    provides_capabilities = ("memory:record", "memory:recall", "memory:delete")

    def setup(self, ctx: BIMPluginContext) -> None:
        super().setup(ctx)
        from openbimagent.core.memory import default_memory_store

        def _record(file: str = "memory", entry: str = "") -> dict:
            return default_memory_store().append(file, entry)

        def _recall(max_entries: int = 8) -> dict:
            store = default_memory_store()
            return {"memory": store.tail("memory", max_entries), "user": store.tail("user", max_entries)}

        def _delete(file: str = "memory", line: int = 0) -> dict:
            deleted = default_memory_store().delete_line(file, int(line))
            return {"deleted": deleted, "file": file, "line": int(line)}

        self.register_handler("memory:record", _record)
        self.register_handler("memory:recall", _recall)
        self.register_handler("memory:delete", _delete)


def create_default_plugin_registry() -> PluginRegistry:
    """初始化装载所有核心系统插件与标准 Profiles（开启严格依赖校验）。"""
    registry = PluginRegistry()

    registry.register(MunicipalUtilityPlugin(), check_dependencies=True)
    registry.register(RuleCompliancePlugin(), check_dependencies=True)
    registry.register(CADHostBlenderPlugin(), check_dependencies=True)
    registry.register(CADHostVectorworksPlugin(), check_dependencies=True)
    registry.register(SpatialGraphPlugin(), check_dependencies=True)
    registry.register(AcademicBenchmarkPlugin(), check_dependencies=True)
    registry.register(MunicipalDirectPlugin(), check_dependencies=True)
    registry.register(NoopPhysicsAblationPlugin(), check_dependencies=True)
    registry.register(MemoryPlugin(), check_dependencies=True)

    registry.set_capability_policies(DEFAULT_CAPABILITY_POLICIES)

    registry.register_profile(
        BIMProfile(
            profile_id="profile.municipal.complete",
            name="市政综合管网全流程专家",
            description="包含四大确定性求解器、GB 50289 规则库、空间图谱与 Blender/VWX 双宿主驱动",
            plugin_ids=(
                "plugin.core.municipal_utility",
                "plugin.core.rule_compliance",
                "plugin.host.blender_mcp",
                "plugin.host.vectorworks_mcp",
                "plugin.engine.spatial_graph",
                "plugin.benchmark.academic_suite",
            ),
        )
    )

    registry.register_profile(
        BIMProfile(
            profile_id="profile.academic.evaluation",
            name="学术评测与消融实验方案",
            description="专注 Benchmark 场景复现、规则自愈验证与论文图表数据输出",
            plugin_ids=(
                "plugin.core.municipal_utility",
                "plugin.core.rule_compliance",
                "plugin.engine.spatial_graph",
                "plugin.benchmark.academic_suite",
            ),
        )
    )

    registry.register_profile(
        BIMProfile(
            profile_id="profile.ablation.no_self_healing",
            name="消融实验:关闭规则自愈",
            description="将 solver:self_healing 能力补丁重定向至单轮直连求解器，用于 BIMBench 消融对照；停用后自动还原自愈能力",
            plugin_ids=(
                "plugin.core.municipal_utility",
                "plugin.core.rule_compliance",
                "plugin.ablation.direct_solver",
            ),
            overrides=(
                CapabilityOverride(
                    capability="solver:self_healing",
                    plugin_id="plugin.ablation.direct_solver",
                    reason="消融: max_iterations=1 单轮直连，关闭冲突驱动自愈循环",
                ),
            ),
        )
    )

    registry.register_profile(
        BIMProfile(
            profile_id="profile.municipal_direct_no_cegis",
            name="消融实验:直通求解无 CEGIS 修复",
            description="将前向物理求解切至 direct_passthrough，且将候选修复切至 noop_repair（关闭 CEGIS）",
            plugin_ids=(
                "plugin.core.municipal_utility",
                "plugin.core.rule_compliance",
                "plugin.ablation.direct_solver",
            ),
            overrides=(
                CapabilityOverride(
                    capability="solver:utility_physics",
                    plugin_id="plugin.ablation.direct_solver",
                    reason="消融: 切至 direct_passthrough 无自适应直通求解基线",
                ),
                CapabilityOverride(
                    capability="repair:municipal_candidate",
                    plugin_id="plugin.ablation.direct_solver",
                    reason="消融: 关闭 CEGIS 五算子修复（noop_repair）",
                ),
            ),
        )
    )

    registry.register_profile(
        BIMProfile(
            profile_id="profile.municipal_noop_physics",
            name="消融实验:旁路物理求解",
            description="将前向物理求解切至 noop，验证 fail-closed 门禁阻断能力",
            plugin_ids=(
                "plugin.core.municipal_utility",
                "plugin.core.rule_compliance",
                "plugin.ablation.noop_physics",
            ),
            overrides=(
                CapabilityOverride(
                    capability="solver:utility_physics",
                    plugin_id="plugin.ablation.noop_physics",
                    reason="消融: 旁路物理求解 (noop)",
                ),
            ),
        )
    )

    load_external_plugins(registry)
    return registry


default_plugin_registry = create_default_plugin_registry()

__all__ = [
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
]
