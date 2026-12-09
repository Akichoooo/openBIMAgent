"""多态可插拔物理求解器适配器（Straight / Network / DirectPassthrough / Noop）。"""

from __future__ import annotations

import threading
from copy import deepcopy
from dataclasses import replace
from typing import Any

from openbimagent.ports.solver_ports import (
    PhysicsSolveRequest,
    SolverDescriptor,
    UtilityPhysicsSolverPort,
)
from openbimagent.domain_gate import GateStatus, evaluate_domain_gate
from openbimagent.utility.design_limits import MunicipalDesignLimits, compile_municipal_design_limits
from openbimagent.utility.network_solver import (
    NETWORK_UTILITY_SOLVER_NAME,
    NETWORK_UTILITY_SOLVER_VERSION,
    solve_network_gravity_utility,
)
from openbimagent.utility.rules import MUNICIPAL_RULE_SET_VERSION
from openbimagent.utility.solver import (
    UTILITY_SOLVER_INPUT_VERSION,
    UTILITY_SOLVER_NAME,
    UTILITY_SOLVER_VERSION,
    UtilitySolverResult,
    solve_straight_gravity_utility,
)


def _as_request(request: PhysicsSolveRequest | dict[str, Any]) -> PhysicsSolveRequest:
    if isinstance(request, PhysicsSolveRequest):
        return request
    return PhysicsSolveRequest.model_validate(request)


def _validate_rule_fields(phase: dict[str, Any], *, strict_name_version: bool) -> None:
    if strict_name_version:
        solver_name = str(phase.get("solver") or "")
        if solver_name != UTILITY_SOLVER_NAME:
            raise ValueError(f"不支持的领域 Solver: {solver_name!r}")
        declared_version = str(phase.get("solver_version") or "")
        if declared_version != UTILITY_SOLVER_VERSION:
            raise ValueError(
                f"Solver 版本不匹配: playbook={declared_version!r}, runtime={UTILITY_SOLVER_VERSION!r}"
            )
    expected_schema = "utility_solver_input.schema.json"
    declared_schema = str(phase.get("input_schema") or "")
    if declared_schema != expected_schema:
        raise ValueError(
            f"Solver 输入 Schema 不匹配: playbook={declared_schema!r}, expected={expected_schema!r}"
        )
    declared_rule_source = str(phase.get("rule_source") or "")
    if not declared_rule_source:
        raise ValueError("Solver 必须声明受信任 rule_source")
    declared_rule_set_schema = str(phase.get("rule_set_schema") or "")
    expected_rule_set_schema = "municipal_rule_set.schema.json"
    if declared_rule_set_schema != expected_rule_set_schema:
        raise ValueError(
            "Solver Rule Set Schema 不匹配: "
            f"playbook={declared_rule_set_schema!r}, expected={expected_rule_set_schema!r}"
        )
    if UTILITY_SOLVER_INPUT_VERSION != "0.4" or MUNICIPAL_RULE_SET_VERSION != "1.2":
        raise ValueError(
            "Runtime Solver/Rule Set 协议版本未受支持: "
            f"input={UTILITY_SOLVER_INPUT_VERSION!r}, rules={MUNICIPAL_RULE_SET_VERSION!r}"
        )


def _overlay_audit_records(overlay: Any) -> list[dict[str, Any]]:
    if overlay is None:
        return []
    if hasattr(overlay, "effective_limits"):
        return list(overlay.effective_limits().get("human_experience_overrides") or [])
    if isinstance(overlay, dict):
        return list(overlay.get("human_experience_overrides") or [])
    return []


def resolve_design_limits_with_overlay(
    overlay: Any,
    *,
    base_limits: MunicipalDesignLimits | None = None,
    diameter_mm: float = 300.0,
) -> MunicipalDesignLimits | None:
    """结合人工工程经验覆层计算有效设计限值（尊重用户已确认经验或严寒地区加深覆土）。"""
    if overlay is None and base_limits is None:
        return None
    resolved_base: MunicipalDesignLimits = (
        base_limits
        if isinstance(base_limits, MunicipalDesignLimits)
        else compile_municipal_design_limits(diameter_mm=diameter_mm)
    )
    if overlay is None:
        return resolved_base
    effective = overlay.effective_limits() if hasattr(overlay, "effective_limits") else dict(overlay)
    driveway_override = effective.get("trafficRoadCoverMinM")
    sidewalk_override = effective.get("pedestrianCoverMinM")
    slope_override = effective.get("minSlopeDrainage")
    spacing_override = effective.get("maxManholeSpacingM")

    def _override(limit: Any, new_val: Any) -> Any:
        if limit is None or new_val is None:
            return limit
        return replace(
            limit,
            limit_value=float(new_val),
            confidence="high",
            enforcement="production",
            source_clause=f"{limit.source_clause} [ProjectConstraintOverlay]",
        )

    return replace(
        resolved_base,
        min_slope_sewage_d300_concrete=_override(resolved_base.min_slope_sewage_d300_concrete, slope_override),
        max_manhole_spacing=_override(resolved_base.max_manhole_spacing, spacing_override),
        min_cover_depth_driveway=_override(resolved_base.min_cover_depth_driveway, driveway_override),
        min_cover_depth_sidewalk=_override(resolved_base.min_cover_depth_sidewalk, sidewalk_override),
    )


def _resolve_effective_design_limits(req: PhysicsSolveRequest) -> MunicipalDesignLimits | None:
    diameter_mm = float(req.solver_input.get("diameter_mm") or 300.0)
    return resolve_design_limits_with_overlay(
        req.constraint_overlay,
        base_limits=req.design_limits,
        diameter_mm=diameter_mm,
    )


class StraightGravitySolverAdapter:
    """默认前向求解适配器：两井直管顺坡重力流求解器。"""

    strategy_id = "straight_gravity"

    def descriptor(self) -> SolverDescriptor:
        return SolverDescriptor(
            strategy_id=self.strategy_id,
            solver_name=UTILITY_SOLVER_NAME,
            solver_version=UTILITY_SOLVER_VERSION,
            description="确定性两井一直管重力流顺坡求解器",
        )

    def validate_declaration(self, phase: dict[str, Any]) -> None:
        _validate_rule_fields(phase, strict_name_version=True)

    def solve(self, request: PhysicsSolveRequest | dict[str, Any]) -> UtilitySolverResult:
        req = _as_request(request)
        effective_limits = _resolve_effective_design_limits(req)
        res = solve_straight_gravity_utility(
            req.solver_input,
            domain_requirements=req.domain_requirements,
            municipal_rule_set=req.municipal_rule_set,
            design_limits=effective_limits,
            schema_gate=req.schema_gate,
        )
        overrides = _overlay_audit_records(req.constraint_overlay)
        return res.model_copy(
            update={
                "solver_name": UTILITY_SOLVER_NAME,
                "solver_version": UTILITY_SOLVER_VERSION,
                "diagnostics": {
                    **res.diagnostics,
                    "strategy_id": self.strategy_id,
                    **({"human_experience_overrides": overrides} if overrides else {}),
                },
            }
        )


class NetworkGravitySolverAdapter:
    """多节点 DAG 重力流管网物理求解器适配器。"""

    strategy_id = "network_gravity"

    def descriptor(self) -> SolverDescriptor:
        return SolverDescriptor(
            strategy_id=self.strategy_id,
            solver_name=NETWORK_UTILITY_SOLVER_NAME,
            solver_version=NETWORK_UTILITY_SOLVER_VERSION,
            description="确定性多节点 DAG 重力流管网与纵坡拓扑求解器",
        )

    def validate_declaration(self, phase: dict[str, Any]) -> None:
        _validate_rule_fields(phase, strict_name_version=False)

    def solve(self, request: PhysicsSolveRequest | dict[str, Any]) -> UtilitySolverResult:
        req = _as_request(request)
        payload = deepcopy(req.solver_input)
        if "start" in payload and "end" in payload and "nodes" not in payload:
            # 将两井直管输入无损适应为双节点单管段 DAG 网络输入
            start = payload["start"]
            end = payload["end"]
            seg: dict[str, Any] = {
                "segment_id": "seg-001",
                "start_node_id": start["node_id"],
                "end_node_id": end["node_id"],
                "diameter_mm": payload.get("diameter_mm", 300.0),
                "material": payload.get("material", "concrete"),
                "design_slope": payload.get("design_slope", 0.003),
                "surface_context": payload.get("surface_context", "driveway"),
            }
            for opt in ("inner_diameter_mm", "outer_diameter_mm", "wall_thickness_mm"):
                if payload.get(opt) is not None:
                    seg[opt] = payload[opt]
            payload = {
                "protocol_version": "0.1",
                "request_id": payload["request_id"],
                "source_ir_sha256": payload["source_ir_sha256"],
                "coordinate_reference": payload["coordinate_reference"],
                "system_id": f"{payload['request_id']}-wastewater",
                "system_name": "污水重力系统",
                "nodes": [
                    {**start, "node_type": "manhole", "invert_anchor_m": payload.get("start_invert_m")},
                    {**end, "node_type": "manhole", "invert_anchor_m": None},
                ],
                "segments": [seg],
                "collision_context": payload.get("collision_context"),
            }
        effective_limits = _resolve_effective_design_limits(req)
        res = solve_network_gravity_utility(
            payload,
            domain_requirements=req.domain_requirements,
            municipal_rule_set=req.municipal_rule_set,
            design_limits=effective_limits,
            schema_gate=req.schema_gate,
        )
        overrides = _overlay_audit_records(req.constraint_overlay)
        return res.model_copy(
            update={
                "solver_name": NETWORK_UTILITY_SOLVER_NAME,
                "solver_version": NETWORK_UTILITY_SOLVER_VERSION,
                "diagnostics": {
                    **res.diagnostics,
                    "strategy_id": self.strategy_id,
                    **({"human_experience_overrides": overrides} if overrides else {}),
                },
            }
        )


class DirectPassthroughSolverAdapter:
    """无自适应调整的直通对照求解基线：按表层最小覆土直接顺坡推算，如实计算 RuleEvidence。"""

    strategy_id = "direct_passthrough"

    def descriptor(self) -> SolverDescriptor:
        return SolverDescriptor(
            strategy_id=self.strategy_id,
            solver_name="municipal-direct-passthrough-solver",
            solver_version="1.0.0",
            description="消融直通基线：不做自适应覆土寻优/迭代修复，诚实核算规则证据",
        )

    def validate_declaration(self, phase: dict[str, Any]) -> None:
        _validate_rule_fields(phase, strict_name_version=False)

    def solve(self, request: PhysicsSolveRequest | dict[str, Any]) -> UtilitySolverResult:
        req = _as_request(request)
        payload = deepcopy(req.solver_input)
        if payload.get("start_invert_m") is None and isinstance(payload.get("start"), dict):
            # 直通基线不做全局低点反推，直接按起点地表下 0.7m 放置，暴露真实下游/坡度缺陷
            ground = float(payload["start"].get("ground_elevation_m", 0.0))
            inner = payload.get("inner_diameter_mm")
            outer = payload.get("outer_diameter_mm")
            wall = payload.get("wall_thickness_mm")
            if inner is not None and outer is not None:
                crown = (float(inner) + float(outer)) / 2000.0
            elif outer is not None and wall is not None:
                crown = (float(outer) - float(wall)) / 1000.0
            elif inner is not None and wall is not None:
                crown = (float(inner) + float(wall)) / 1000.0
            else:
                crown = 0.0
            payload["start_invert_m"] = ground - 0.7 - crown
        effective_limits = _resolve_effective_design_limits(req)
        res = solve_straight_gravity_utility(
            payload,
            domain_requirements=req.domain_requirements,
            municipal_rule_set=req.municipal_rule_set,
            design_limits=effective_limits,
            schema_gate=req.schema_gate,
        )
        overrides = _overlay_audit_records(req.constraint_overlay)
        return res.model_copy(
            update={
                "solver_name": "municipal-direct-passthrough-solver",
                "solver_version": "1.0.0",
                "diagnostics": {
                    **res.diagnostics,
                    "strategy_id": self.strategy_id,
                    "cegis_enabled": False,
                    **({"human_experience_overrides": overrides} if overrides else {}),
                },
            }
        )


class NoopPhysicsSolverAdapter:
    """旁路物理求解器适配器：跳过坐标求解，fail-closed 将需核验规则判为 UNKNOWN。"""

    strategy_id = "noop"

    def descriptor(self) -> SolverDescriptor:
        return SolverDescriptor(
            strategy_id=self.strategy_id,
            solver_name="municipal-noop-physics-solver",
            solver_version="1.0.0",
            description="旁路物理求解基线：不输出 CompiledUtilityIR，强制 fail-closed 为 UNKNOWN",
        )

    def validate_declaration(self, phase: dict[str, Any]) -> None:
        _validate_rule_fields(phase, strict_name_version=False)

    def solve(self, request: PhysicsSolveRequest | dict[str, Any]) -> UtilitySolverResult:
        req = _as_request(request)
        gate = evaluate_domain_gate(req.domain_requirements, {})
        if req.domain_requirements and gate.status is GateStatus.SKIPPED:
            gate = evaluate_domain_gate(req.domain_requirements, None)
        return UtilitySolverResult(
            compiled_ir=None,
            domain_gate=gate,
            solver_name="municipal-noop-physics-solver",
            solver_version="1.0.0",
            diagnostics={"strategy_id": self.strategy_id, "bypassed": True},
        )


_SOLVER_LOCK = threading.RLock()
_PHYSICS_SOLVERS: dict[str, UtilityPhysicsSolverPort] = {
    "straight_gravity": StraightGravitySolverAdapter(),
    "network_gravity": NetworkGravitySolverAdapter(),
    "direct_passthrough": DirectPassthroughSolverAdapter(),
    "noop": NoopPhysicsSolverAdapter(),
}


def register_physics_solver(strategy_id: str, adapter: UtilityPhysicsSolverPort) -> None:
    with _SOLVER_LOCK:
        _PHYSICS_SOLVERS[strategy_id] = adapter


def get_physics_solver(strategy_id: str | None = None) -> UtilityPhysicsSolverPort:
    key = strategy_id or "straight_gravity"
    with _SOLVER_LOCK:
        adapter = _PHYSICS_SOLVERS.get(key)
    if adapter is None:
        raise ValueError(f"未知物理求解器策略: {strategy_id!r} (可选: {sorted(_PHYSICS_SOLVERS)})")
    return adapter


def list_physics_solvers() -> list[SolverDescriptor]:
    with _SOLVER_LOCK:
        return [adapter.descriptor() for adapter in _PHYSICS_SOLVERS.values()]


__all__ = [
    "DirectPassthroughSolverAdapter",
    "NetworkGravitySolverAdapter",
    "NoopPhysicsSolverAdapter",
    "StraightGravitySolverAdapter",
    "get_physics_solver",
    "list_physics_solvers",
    "register_physics_solver",
]
