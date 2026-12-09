"""Save invalid engineering drafts; validate them against one frozen rule context.

This module stores no revisions or confirmation state and never changes a draft.
Executable means the declared small gravity network checks passed. Hydraulics,
structural design, exact pipe end solids and unprovided terrain are not evaluated.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections.abc import Sequence
from copy import deepcopy
from typing import Any, Literal

from pydantic import Field, ValidationError, model_validator

from openbimagent.utility.contracts import CompiledUtilityIR, StrictFrozenModel
from openbimagent.utility.design_limits import MunicipalDesignLimits, compile_municipal_design_limits
from openbimagent.utility.geometry import (
    closest_segment_box_points,
    closest_segment_points,
    execution_geometry,
    resolve_dimensions,
    solve_network_chain_geometry,
)
from openbimagent.utility.network_solver import (
    EXCEPTION_MIN_COVER_M,
    INVERT_TOLERANCE_M,
    SUPPORTED_DIAMETER_MM,
    NetworkGravitySolverInput,
    lookup_pipe_normative_limits,
    solve_network_gravity_utility,
)
from openbimagent.utility.rules import MunicipalRuleSet, compile_municipal_rule_set
from openbimagent.utility.solver import AxisAlignedBoxObstacle, CollisionContext, UtilitySolverError
from openbimagent.utility.compiler import UtilityCompileError
from openbimagent.utility.spatial_graph import SpatialBIMGraph


class UtilityCandidate(StrictFrozenModel):
    protocol_version: Literal["1.0"] = "1.0"
    solver_input: dict[str, Any]

    @model_validator(mode="after")
    def _json_only(self) -> "UtilityCandidate":
        json.dumps(self.solver_input, allow_nan=False)
        return self

    def canonical_sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


class FrozenRuleContext(StrictFrozenModel):
    protocol_version: Literal["1.0"] = "1.0"
    municipal_rule_set: MunicipalRuleSet
    design_limits: MunicipalDesignLimits

    def canonical_sha256(self) -> str:
        return hashlib.sha256(json.dumps(self.model_dump(mode="json"), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def freeze_rule_context(constraint_overlay: Any = None) -> FrozenRuleContext:
    """Compile current sources once per run; callers may save and restore this JSON."""
    limits = compile_municipal_design_limits()
    if constraint_overlay is not None:
        from openbimagent.utility.solver_adapters import resolve_design_limits_with_overlay

        resolved = resolve_design_limits_with_overlay(constraint_overlay, base_limits=limits)
        if resolved is not None:
            limits = resolved
    return FrozenRuleContext(municipal_rule_set=compile_municipal_rule_set(), design_limits=limits)


class UtilityIssue(StrictFrozenModel):
    issue_id: str
    object_ids: tuple[str, ...] = ()
    rule_id: str
    check_name: str
    status: Literal["pass", "fail", "unknown"]
    severity: Literal["error", "warning", "info"]
    detail: str
    measured_value: float | str | bool | None = None
    required_value: float | str | bool | None = None
    unit: str | None = None
    evidence: dict[str, Any] = Field(default_factory=dict)
    field_path: str | None = None
    repairable_parameters: tuple[str, ...] = ()


CHECK_SCOPE = ("input_valid", "diameter_in_spec", "slope_in_spec", "cover_depth_in_spec", "manhole_spacing_in_spec", "clash_free", "pipe_geometry_known", "network_geometry_in_spec", "physical_obstacle_clearance")


class CoverExceptionApproval(StrictFrozenModel):
    """浅埋满包混凝土加固的绑定式人工技术例外审批记录（缺一不可，不可伪造）。"""

    protocol_version: Literal["1.0"] = "1.0"
    approval_id: str = Field(min_length=1, max_length=256)
    candidate_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rule_context_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rule_id: Literal["MU-ELEV-001", "MU-ELEV-002"]
    segment_ids: tuple[str, ...] = Field(min_length=1)
    surface_contexts: tuple[Literal["driveway", "sidewalk"], ...] = Field(min_length=1)
    protection_measure: Literal["concrete_encasement"] = "concrete_encasement"
    approved_min_cover_m: float = Field(ge=EXCEPTION_MIN_COVER_M, lt=0.7)
    status: Literal["pending", "approved", "rejected", "revoked"] = "pending"
    approver_id: str = Field(min_length=1, max_length=256)
    rationale: str = Field(min_length=1, max_length=2048)

    @model_validator(mode="after")
    def _validate_non_blank_and_floor(self) -> "CoverExceptionApproval":
        for field_name in ("approval_id", "approver_id", "rationale"):
            if not getattr(self, field_name).strip():
                raise ValueError(f"CoverExceptionApproval.{field_name} 不得为空白")
        if any(not sid.strip() for sid in self.segment_ids):
            raise ValueError("CoverExceptionApproval.segment_ids 不得包含空白")
        if self.rule_id == "MU-ELEV-002" and "sidewalk" in self.surface_contexts and self.approved_min_cover_m >= 0.6:
            raise ValueError("人行道 MU-ELEV-002 特批覆土下限必须小于 0.6m")
        return self


def build_cover_exception_approval(
    candidate: UtilityCandidate | dict[str, Any],
    *,
    approval_id: str,
    rule_id: Literal["MU-ELEV-001", "MU-ELEV-002"] = "MU-ELEV-001",
    segment_ids: Sequence[str],
    surface_contexts: Sequence[Literal["driveway", "sidewalk"]] = ("driveway",),
    approved_min_cover_m: float = EXCEPTION_MIN_COVER_M,
    approver_id: str,
    rationale: str,
    rule_context: FrozenRuleContext | dict[str, Any] | None = None,
    status: Literal["pending", "approved", "rejected", "revoked"] = "approved",
) -> CoverExceptionApproval:
    """构造严格绑定当前候选哈希、冻结规则哈希、规则与适用范围的特批记录。"""
    draft = candidate if isinstance(candidate, UtilityCandidate) else UtilityCandidate(solver_input=deepcopy(_solver_payload(candidate)))
    context = freeze_rule_context() if rule_context is None else FrozenRuleContext.model_validate(rule_context)
    return CoverExceptionApproval(
        approval_id=approval_id,
        candidate_sha256=draft.canonical_sha256(),
        rule_context_sha256=context.canonical_sha256(),
        rule_id=rule_id,
        segment_ids=tuple(segment_ids),
        surface_contexts=tuple(surface_contexts),
        approved_min_cover_m=approved_min_cover_m,
        status=status,
        approver_id=approver_id,
        rationale=rationale,
    )


def _match_cover_exception_approval(
    *,
    approvals: tuple[CoverExceptionApproval, ...],
    candidate_sha256: str,
    rule_context_sha256: str,
    rule_id: str,
    segment_id: str,
    raw_seg: dict[str, Any],
    measured_value: float | str | bool | None,
) -> CoverExceptionApproval | None:
    if raw_seg.get("protection_measure") != "concrete_encasement":
        return None
    if not isinstance(measured_value, (int, float)) or isinstance(measured_value, bool):
        return None
    measured = float(measured_value)
    if not math.isfinite(measured) or measured < EXCEPTION_MIN_COVER_M - 1e-9:
        return None
    surface = str(raw_seg.get("surface_context") or "")
    claimed_id = str(raw_seg.get("exception_approval_id") or "").strip()
    for approval in approvals:
        if approval.status != "approved":
            continue
        if approval.candidate_sha256 != candidate_sha256:
            continue
        if approval.rule_context_sha256 != rule_context_sha256:
            continue
        if approval.rule_id != rule_id:
            continue
        if segment_id not in approval.segment_ids:
            continue
        if surface not in approval.surface_contexts:
            continue
        if claimed_id and claimed_id != approval.approval_id:
            continue
        floor = max(EXCEPTION_MIN_COVER_M, float(approval.approved_min_cover_m))
        if measured >= floor - 1e-9:
            return approval
    return None


class CandidateValidationResult(StrictFrozenModel):
    protocol_version: Literal["1.0"] = "1.0"
    candidate_sha256: str
    compiled_ir: CompiledUtilityIR | None = None
    issues: tuple[UtilityIssue, ...]
    rule_context: FrozenRuleContext
    rule_context_sha256: str
    executable: bool
    check_scope: tuple[str, ...] = CHECK_SCOPE
    not_evaluated: tuple[str, ...] = ("hydraulics", "structural_design", "exact_open_pipe_end_solids", "terrain_between_nodes")


def _pointer(loc: tuple[Any, ...]) -> str:
    return "/" + "/".join(str(part).replace("~", "~0").replace("/", "~1") for part in loc)


def validate_utility_candidate(
    candidate: UtilityCandidate | dict[str, Any],
    *,
    rule_context: FrozenRuleContext | dict[str, Any] | None = None,
    exception_approvals: Sequence[CoverExceptionApproval | dict[str, Any]] | None = None,
) -> CandidateValidationResult:
    draft = candidate if isinstance(candidate, UtilityCandidate) else UtilityCandidate.model_validate(candidate)
    context = freeze_rule_context() if rule_context is None else FrozenRuleContext.model_validate(rule_context)
    approvals = tuple(
        item if isinstance(item, CoverExceptionApproval) else CoverExceptionApproval.model_validate(item)
        for item in (exception_approvals or ())
    )
    candidate_sha = draft.canonical_sha256()
    context_sha = context.canonical_sha256()
    issues: list[UtilityIssue] = []
    compiled = None
    try:
        request = NetworkGravitySolverInput.model_validate(draft.solver_input)
    except ValidationError as exc:
        for index, error in enumerate(exc.errors(include_url=False, include_context=False)):
            loc = error["loc"]
            path = _pointer(loc)
            object_ids = ()
            if len(loc) > 1 and loc[0] in ("nodes", "segments") and isinstance(loc[1], int):
                item = draft.solver_input.get(loc[0], [])[loc[1]]
                object_ids = (str(item.get("node_id" if loc[0] == "nodes" else "segment_id", path)),) if isinstance(item, dict) else ()
            negative_slope = bool(loc) and loc[-1] == "design_slope"
            issues.append(UtilityIssue(issue_id=f"input-{index}", object_ids=object_ids, rule_id="MU-DRAIN-004" if negative_slope else "INPUT-CONTRACT", check_name="input_valid", status="fail", severity="error", detail=error["msg"], field_path=path, measured_value=error.get("input") if isinstance(error.get("input"), (str, float, int, bool)) else None, required_value=context.design_limits.min_slope_sewage_d300_concrete.limit_value if negative_slope and context.design_limits.min_slope_sewage_d300_concrete else None, repairable_parameters=(path,) if negative_slope else (), evidence={"error_type": error["type"]}))
    else:
        try:
            result = solve_network_gravity_utility(request, municipal_rule_set=context.municipal_rule_set, design_limits=context.design_limits)
            compiled = result.compiled_ir
        except (UtilitySolverError, UtilityCompileError, ValueError) as exc:
            issues.append(UtilityIssue(issue_id="solver-contract", rule_id="NETWORK-CONTRACT", check_name="input_valid", status="fail", severity="error", detail=str(exc)))
        if compiled is not None:
            segment_indices = {segment.segment_id: index for index, segment in enumerate(request.segments)}
            raw_segments_by_id = {
                str(seg.get("segment_id")): seg
                for seg in (draft.solver_input.get("segments") or [])
                if isinstance(seg, dict)
            }
            for item in compiled.evidence:
                index = segment_indices.get(item.subject_id)
                base = f"/segments/{index}" if index is not None else None
                field = {"slope_in_spec": "design_slope", "diameter_in_spec": "diameter_mm"}.get(item.check_name)
                paths = (f"{base}/{field}",) if base and field else ()
                if item.check_name == "cover_depth_in_spec":
                    paths = tuple(f"/nodes/{i}/invert_anchor_m" for i, node in enumerate(request.nodes) if node.invert_anchor_m is not None)
                evidence = item.model_dump(mode="json")
                if item.check_name == "clash_free":
                    evidence["clearance_metric"] = "normative_horizontal_surface_clearance"
                raw_seg = raw_segments_by_id.get(item.subject_id) or {}
                raw_constraints = draft.solver_input.get("constraints")
                if item.check_name == "cover_depth_in_spec" and item.status.value == "fail":
                    allow_proposal = (
                        isinstance(raw_constraints, dict)
                        and raw_constraints.get("allow_exception_approval") is True
                    )
                    protection_implemented = raw_seg.get("protection_measure") == "concrete_encasement"
                    within_floor = (
                        isinstance(item.measured_value, (int, float))
                        and not isinstance(item.measured_value, bool)
                        and math.isfinite(float(item.measured_value))
                        and float(item.measured_value) >= EXCEPTION_MIN_COVER_M - 1e-9
                    )
                    matched_approval = _match_cover_exception_approval(
                        approvals=approvals,
                        candidate_sha256=candidate_sha,
                        rule_context_sha256=context_sha,
                        rule_id=item.rule_id,
                        segment_id=item.subject_id,
                        raw_seg=raw_seg,
                        measured_value=item.measured_value,
                    )
                    approved = matched_approval is not None
                    if approved:
                        approval_status = "approved"
                    elif protection_implemented and within_floor:
                        approval_status = "pending_approval"
                    elif allow_proposal and within_floor:
                        approval_status = "proposal_allowed"
                    else:
                        approval_status = "not_applicable"
                    evidence["allow_exception_proposal"] = allow_proposal
                    evidence["protection_implemented"] = protection_implemented
                    evidence["protection_measure"] = raw_seg.get("protection_measure")
                    evidence["exception_floor_m"] = EXCEPTION_MIN_COVER_M
                    evidence["exception_approved"] = approved
                    evidence["exception_applied"] = approved
                    evidence["exception_approval_status"] = approval_status
                    evidence["exception_approval_id"] = (
                        matched_approval.approval_id if matched_approval is not None else None
                    )
                    if matched_approval is not None:
                        evidence["approved_min_cover_m"] = matched_approval.approved_min_cover_m
                        evidence["approver_id"] = matched_approval.approver_id
                    elif raw_seg.get("exception_approval_id"):
                        evidence["claimed_exception_approval_id"] = raw_seg.get("exception_approval_id")
                issues.append(UtilityIssue(issue_id=item.evidence_id, object_ids=(item.subject_id,), rule_id=item.rule_id, check_name=item.check_name, status=item.status.value, severity="info" if item.status.value == "pass" or item.check_name not in CHECK_SCOPE else "error", detail=item.detail, measured_value=item.measured_value, required_value=item.limit_value, unit=item.unit, evidence=evidence, field_path=paths[0] if len(paths) == 1 else None, repairable_parameters=paths))
            for segment in compiled.segments:
                try:
                    execution_geometry(segment)
                except ValueError as exc:
                    index = segment_indices[segment.segment_id]
                    issues.append(UtilityIssue(issue_id=f"geometry-{segment.segment_id}", object_ids=(segment.segment_id,), rule_id="PIPE-GEOMETRY", check_name="pipe_geometry_known", status="unknown", severity="error", detail=str(exc), field_path=f"/segments/{index}", evidence={"centerline_reference": segment.centerline_reference}))
            graph = SpatialBIMGraph.build_from_ir(compiled)
            connection_radii = {node.node_id: node.connection_radius_m for node in request.nodes if node.connection_radius_m is not None}
            for crossing in graph.find_crossings(connection_exemptions_m=connection_radii):
                issues.append(UtilityIssue(issue_id=f"pair-{crossing.segment_a}-{crossing.segment_b}", object_ids=(crossing.segment_a, crossing.segment_b), rule_id="PHYSICAL-NONOVERLAP", check_name="network_geometry_in_spec", status=crossing.status, severity="info" if crossing.status == "pass" else "error", detail=crossing.detail, measured_value=crossing.surface_clearance_m, required_value=0.0, unit="m", evidence={"axis_distance_3d_m": crossing.euclidean_min_distance_m, "horizontal_axis_distance_m": crossing.horizontal_distance_m, "connection_radii_m": connection_radii}))
            issues.extend(_physical_obstacle_issues(compiled, request.collision_context))
    executable = compiled is not None and not any(
        item.status != "pass" and item.check_name in CHECK_SCOPE and not (item.evidence or {}).get("exception_applied")
        for item in issues
    )
    return CandidateValidationResult(candidate_sha256=draft.canonical_sha256(), compiled_ir=compiled, issues=tuple(issues), rule_context=context, rule_context_sha256=context.canonical_sha256(), executable=executable)


def _physical_obstacle_issues(compiled: CompiledUtilityIR, context: CollisionContext | None) -> list[UtilityIssue]:
    """Keep 3D envelope nonoverlap independent of horizontal clearance rules."""
    if context is None:
        return [UtilityIssue(issue_id="physical-context", rule_id="PHYSICAL-OBSTACLE", check_name="physical_obstacle_clearance", status="unknown", severity="error", detail="Obstacle coverage is unknown; 3D physical nonoverlap cannot be established.")]
    issues = []
    for segment in compiled.segments:
        try:
            axis, outer = execution_geometry(segment)
        except ValueError:
            axis, outer = None, None
        for obstacle in context.obstacles:
            status = "unknown"
            surface = None
            detail = "Physical dimensions or axis position are unknown."
            evidence: dict[str, Any] = {"clearance_metric": "3d_outer_envelope", "envelope": "capsule with hemispherical end caps", "intersection_volume_computed": False}
            if axis is not None and outer is not None:
                points = [(point.x_m, point.y_m, point.z_m) for point in axis]
                if isinstance(obstacle, AxisAlignedBoxObstacle):
                    minimum = (obstacle.min_corner.x_m, obstacle.min_corner.y_m, obstacle.min_corner.z_m)
                    maximum = (obstacle.max_corner.x_m, obstacle.max_corner.y_m, obstacle.max_corner.z_m)
                    nearest = min((closest_segment_box_points(a, b, minimum, maximum) for a, b in zip(points, points[1:], strict=False)), key=lambda item: item.distance_m)
                    surface = nearest.distance_m - outer / 2000.0
                    interior_axis = 1e-8 < nearest.parameter < 1 - 1e-8
                    on_edges = sum(abs(value - low) < 1e-8 or abs(value - high) < 1e-8 for value, low, high in zip(nearest.box_point, minimum, maximum, strict=True)) >= 2
                    exact_interior_witness = interior_axis and not on_edges
                    evidence.update(axis_distance_m=nearest.distance_m, axis_parameter=nearest.parameter, axis_point=nearest.segment_point, obstacle_point=nearest.box_point)
                else:
                    start = (obstacle.start_center.x_m, obstacle.start_center.y_m, obstacle.start_center.z_m)
                    end = (obstacle.end_center.x_m, obstacle.end_center.y_m, obstacle.end_center.z_m)
                    nearest = min((closest_segment_points(a, b, start, end) for a, b in zip(points, points[1:], strict=False)), key=lambda item: item.distance_m)
                    surface = nearest.distance_m - (outer + obstacle.outer_diameter_mm) / 2000.0
                    exact_interior_witness = 1e-8 < nearest.first_parameter < 1 - 1e-8 and 1e-8 < nearest.second_parameter < 1 - 1e-8
                    evidence.update(axis_distance_m=nearest.distance_m, axis_parameter=nearest.first_parameter, obstacle_parameter=nearest.second_parameter)
                if surface >= -1e-6:
                    status = "pass"
                    detail = "Conservative 3D outer envelopes have no overlap within 1e-6 m tolerance; horizontal code clearance is evaluated separately."
                elif exact_interior_witness:
                    status = "fail"
                    detail = "Interior outer envelopes overlap in 3D; this is an envelope conflict and does not compute material intersection volume."
                else:
                    detail = "Conservative capsule end cap or box edge/corner envelope overlaps; exact pipe end/solid geometry is required to decide physical interference."
            issues.append(UtilityIssue(issue_id=f"physical-{segment.segment_id}-{obstacle.obstacle_id}", object_ids=(segment.segment_id, obstacle.obstacle_id), rule_id="PHYSICAL-OBSTACLE", check_name="physical_obstacle_clearance", status=status, severity="info" if status == "pass" else "error", detail=detail, measured_value=surface, required_value=0.0, unit="m", evidence=evidence))
    if not context.obstacles:
        issues.append(UtilityIssue(issue_id="physical-empty-context", rule_id="PHYSICAL-OBSTACLE", check_name="physical_obstacle_clearance", status="pass", severity="info", detail="The caller declares complete obstacle coverage and an empty obstacle list.", evidence={"clearance_metric": "3d_outer_envelope", "coverage": "complete"}))
    return issues


def compiled_to_candidate(ir: CompiledUtilityIR | dict[str, Any]) -> UtilityCandidate:
    """Import a compiled IR into an editable draft while preserving identities and provenance.

    No ground elevation, pipe physical dimension, obstacle, or connection radius is
    inferred. Fields unavailable in the compiled artifact are explicit ``None`` so
    the next validation report points at the exact fields requiring user input.
    """
    compiled = ir if isinstance(ir, CompiledUtilityIR) else CompiledUtilityIR.model_validate(ir)
    if len(compiled.systems) != 1 or compiled.systems[0].system_type.value != "wastewater" or compiled.systems[0].flow_regime.value != "gravity":
        raise ValueError("candidate import supports one wastewater gravity system only")
    if any(len(segment.centerline) != 2 for segment in compiled.segments):
        raise ValueError("candidate import cannot flatten polyline routes into straight pipes")
    system = compiled.systems[0]
    node_by_port = {port.port_id: node for node in compiled.nodes for port in node.ports}
    nodes: list[dict[str, Any]] = []
    for node in compiled.nodes:
        outgoing = [port for port in node.ports if getattr(port.direction, "value", port.direction) in ("outlet", "bidirectional")]
        outgoing_inverts = {port.position.z_m for port in outgoing}
        anchor = next(iter(outgoing_inverts)) if len(outgoing_inverts) == 1 else None
        nodes.append({
            "node_id": node.node_id,
            "node_type": getattr(node.node_type, "value", node.node_type),
            "x_m": node.position.x_m,
            "y_m": node.position.y_m,
            "ground_elevation_m": node.ground_elevation_m,
            "invert_anchor_m": anchor,
            "connection_radius_m": node.connection_radius_m,
        })
    segments: list[dict[str, Any]] = []
    for segment in compiled.segments:
        start_node = node_by_port[segment.start_port_id]
        end_node = node_by_port[segment.end_port_id]
        segments.append({
            "segment_id": segment.segment_id,
            "start_node_id": start_node.node_id,
            "end_node_id": end_node.node_id,
            "diameter_mm": segment.diameter_mm,
            "material": segment.material,
            "design_slope": segment.slope,
            "surface_context": None,
            "inner_diameter_mm": segment.inner_diameter_mm,
            "outer_diameter_mm": segment.outer_diameter_mm,
            "wall_thickness_mm": segment.wall_thickness_mm,
        })
    return UtilityCandidate(solver_input={
        "protocol_version": "0.1",
        "request_id": f"import-{compiled.ir_id}",
        "source_ir_sha256": compiled.source_ir_sha256,
        "coordinate_reference": compiled.coordinate_reference.model_dump(mode="json"),
        "system_id": system.system_id,
        "system_name": system.name,
        "nodes": nodes,
        "segments": segments,
        "collision_context": None,
    })


def path_is_locked(path: str, locked_paths: tuple[str, ...] | list[str]) -> bool:
    return any(path == lock or path.startswith(lock.rstrip("/") + "/") or lock.startswith(path.rstrip("/") + "/") for lock in locked_paths)


# =====================================================================================
# CEGIS 多分支拓扑修复沙箱：三级刚柔约束 + 工程综合造价 + 帕累托比选
# =====================================================================================
#
# 三级刚柔约束体系：
#   Tier 1（硬红线）—— 冻结规则上下文中的国标限值（最小坡度/覆土/井距/净距），
#       由 ``validate_utility_candidate`` 失败关闭判定，任何自动修复不得放宽；
#   Tier 2（国标受控特批）—— 区分三态：
#       (1) allow_exception_approval：仅授权提出满包混凝土加固方案；
#       (2) protection_measure == concrete_encasement：已落实工程加固方案但仍保持待审；
#       (3) exception_applied == True：仅当提供绑定当前候选哈希、规则上下文哈希、
#           规则 ID、管段 ID 与地面适用范围的 ``CoverExceptionApproval(status="approved")`` 时成立；
#           缺失绑定审批时保持 ``pending_approval`` 且 ``executable=False``。
#   Tier 3（工程偏好）—— 不违反 Tier 1/2 的前提下按 ``compute_engineering_cost``
#       的 J(S) 综合造价做帕累托比选（土方 vs 材料 vs 井数）。

SANDBOX_OPERATORS: tuple[str, ...] = (
    "op_slope_regrade",
    "op_drop_manhole",
    "op_lateral_detour",
    "op_insert_intermediate_manhole",
    "op_concrete_encasement_exception",
)
"""CEGIS 沙箱的 5 大工程拓扑修复算子（按默认优先级排序）。"""

CLASH_CHECK_NAMES = frozenset({"clash_free", "physical_obstacle_clearance", "network_geometry_in_spec"})

#: 材料造价加权（指数单位）：每米管、每座检查井、每座跌水井、每段满包加固。
_MATERIAL_WEIGHTS = {"pipe_per_m": 0.9, "manhole": 12.0, "drop_manhole": 8.0, "concrete_encasement": 15.0}


def _solver_payload(candidate: UtilityCandidate | dict[str, Any]) -> dict[str, Any]:
    """接受 UtilityCandidate、``{"solver_input": ...}`` 包装或裸 solver_input dict。"""
    if isinstance(candidate, UtilityCandidate):
        return candidate.solver_input
    if isinstance(candidate, dict):
        inner = candidate.get("solver_input")
        if isinstance(inner, dict):
            return inner
        return candidate
    raise TypeError(f"candidate 必须是 dict 或 UtilityCandidate，得到 {type(candidate)!r}")


def _finite(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None
    return float(value)


def _solve_network_geometry(payload: dict[str, Any]) -> dict[str, Any]:
    """对裸 solver_input dict 做与 Network Solver 同构的宽容标高传播。"""
    return solve_network_chain_geometry(payload, default_diameter_mm=SUPPORTED_DIAMETER_MM)


def _segment_crown_offset_m(segment: dict[str, Any]) -> float | None:
    try:
        inner, outer = resolve_dimensions(
            segment.get("inner_diameter_mm"), segment.get("outer_diameter_mm"), segment.get("wall_thickness_mm")
        )
    except ValueError:
        return None
    if inner is None or outer is None:
        return None
    return (inner + outer) / 2000.0


def _obstacle_surface_clearance_m(
    axis: list[tuple[float, float, float]], outer_diameter_mm: float, obstacle: dict[str, Any]
) -> float | None:
    """管轴线（含管顶偏置）与障碍物外包络的最近表面净距（m）；无法计算返回 None。"""
    outer_radius = outer_diameter_mm / 2000.0
    minimum_distance = None
    for a, b in zip(axis, axis[1:], strict=False):
        if obstacle.get("kind") == "aabb" and isinstance(obstacle.get("min_corner"), dict):
            low = obstacle["min_corner"]
            high = obstacle.get("max_corner") or {}
            try:
                nearest = closest_segment_box_points(
                    a, b,
                    (float(low["x_m"]), float(low["y_m"]), float(low["z_m"])),
                    (float(high["x_m"]), float(high["y_m"]), float(high["z_m"])),
                )
            except (KeyError, TypeError, ValueError):
                return None
            distance = nearest.distance_m
        else:
            start, end = obstacle.get("start_center"), obstacle.get("end_center")
            if not isinstance(start, dict) or not isinstance(end, dict):
                return None
            try:
                nearest = closest_segment_points(
                    a, b,
                    (float(start["x_m"]), float(start["y_m"]), float(start["z_m"])),
                    (float(end["x_m"]), float(end["y_m"]), float(end["z_m"])),
                )
            except (KeyError, TypeError, ValueError):
                return None
            distance = nearest.distance_m - (_finite(obstacle.get("outer_diameter_mm")) or 0.0) / 2000.0
        if minimum_distance is None or distance < minimum_distance:
            minimum_distance = distance
    if minimum_distance is None:
        return None
    return minimum_distance - outer_radius


def compute_engineering_cost(candidate: dict[str, Any]) -> dict[str, Any]:
    """工程综合造价函数 J(S)：土方开挖 + 管井/加固材料的加权指数与安全裕度。

    - ``excavation_cost_index``：逐段累加 ``L_e · (D_e + 0.6) · h̄_e²``，其中平均埋深
      ``h̄_e = max(0, z_ground - z̄_invert)``（管底平均高程与地面高程之差）；
    - ``material_cost_index``：总管长、检查井数、跌水井数（``manhole_type ==
      "drop_manhole"``）与满包混凝土加固段数（``protection_measure ==
      "concrete_encasement"``）的加权和；
    - ``total_cost_score = round(excavation + material, 4)``；
    - 同时返回最小覆土裕度与最小障碍物净距裕度（无数据时为 None）。
    """
    payload = _solver_payload(candidate)
    geometry = _solve_network_geometry(payload)
    nodes = {n.get("node_id"): n for n in payload.get("nodes") or [] if isinstance(n, dict) and n.get("node_id")}
    segments = [s for s in payload.get("segments") or [] if isinstance(s, dict)]
    excavation = 0.0
    total_length = 0.0
    cover_margins: list[float] = []
    clearance_margins: list[float] = []
    for segment in segments:
        solved = geometry["segments"].get(str(segment.get("segment_id")))
        surface = str(segment.get("surface_context") or "driveway")
        diameter_mm = _finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM
        crown = _segment_crown_offset_m(segment)
        if solved is not None:
            length = solved["length_m"]
            start_node, end_node = nodes.get(solved["start_node_id"]), nodes.get(solved["end_node_id"])
            if start_node and end_node:
                ground = ((_finite(start_node.get("ground_elevation_m")) or 0.0) + (_finite(end_node.get("ground_elevation_m")) or 0.0)) / 2.0
                mean_invert = (solved["start_invert_m"] + solved["end_invert_m"]) / 2.0
                mean_depth = max(0.0, ground - mean_invert)
                excavation += length * (diameter_mm / 1000.0 + 0.6) * mean_depth * mean_depth
            total_length += length
            if crown is not None and start_node and end_node:
                try:
                    norm = lookup_pipe_normative_limits(diameter_mm, surface)
                except ValueError:
                    norm = {"min_cover_m": 0.7}
                covers = (
                    (_finite(start_node.get("ground_elevation_m")) or 0.0) - solved["start_invert_m"],
                    (_finite(end_node.get("ground_elevation_m")) or 0.0) - solved["end_invert_m"],
                )
                cover_margins.append(min(covers) - crown - float(norm["min_cover_m"]))
    manhole_count = sum(1 for n in payload.get("nodes") or [] if isinstance(n, dict) and n.get("node_type") == "manhole")
    drop_count = sum(1 for n in payload.get("nodes") or [] if isinstance(n, dict) and n.get("manhole_type") == "drop_manhole")
    encased = sum(1 for s in segments if s.get("protection_measure") == "concrete_encasement")
    obstacles_raw = ((payload.get("collision_context") or {}).get("obstacles")) if isinstance(payload.get("collision_context"), dict) else None
    if geometry["ok"] and obstacles_raw:
        for segment in segments:
            solved = geometry["segments"].get(str(segment.get("segment_id")))
            crown = _segment_crown_offset_m(segment)
            diameter_mm = _finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM
            if solved is None or crown is None:
                continue
            start_node, end_node = nodes.get(solved["start_node_id"]), nodes.get(solved["end_node_id"])
            if not start_node or not end_node:
                continue
            try:
                inner, outer = resolve_dimensions(
                    segment.get("inner_diameter_mm"), segment.get("outer_diameter_mm"), segment.get("wall_thickness_mm")
                )
            except ValueError:
                continue
            axis_radius = (inner or diameter_mm) / 2000.0
            axis = [
                (_finite(start_node.get("x_m")) or 0.0, _finite(start_node.get("y_m")) or 0.0, solved["start_invert_m"] + axis_radius),
                (_finite(end_node.get("x_m")) or 0.0, _finite(end_node.get("y_m")) or 0.0, solved["end_invert_m"] + axis_radius),
            ]
            for obstacle in obstacles_raw:
                if not isinstance(obstacle, dict):
                    continue
                clearance = _obstacle_surface_clearance_m(axis, outer or diameter_mm, obstacle)
                if clearance is not None:
                    clearance_margins.append(clearance - 0.15)
    material = (
        _MATERIAL_WEIGHTS["pipe_per_m"] * total_length
        + _MATERIAL_WEIGHTS["manhole"] * manhole_count
        + _MATERIAL_WEIGHTS["drop_manhole"] * drop_count
        + _MATERIAL_WEIGHTS["concrete_encasement"] * encased
    )
    return {
        "excavation_cost_index": round(excavation, 4),
        "material_cost_index": round(material, 4),
        "total_cost_score": round(excavation + material, 4),
        "min_cover_margin_m": round(min(cover_margins), 4) if cover_margins else None,
        "min_clearance_margin_m": round(min(clearance_margins), 4) if clearance_margins else None,
        "total_length_m": round(total_length, 3),
        "manhole_count": manhole_count,
        "drop_manhole_count": drop_count,
        "concrete_encasement_count": encased,
    }


def _engineering_slope_deficit_count(payload: dict[str, Any]) -> int:
    """统计尚无高置信国标坡度定值且低于工程保守下限（design_min_slope）的管段数，仅用于沙箱提案排序。"""
    count = 0
    for segment in payload.get("segments") or []:
        if not isinstance(segment, dict):
            continue
        slope = _finite(segment.get("design_slope"))
        diameter = _finite(segment.get("diameter_mm"))
        if slope is None or diameter is None:
            continue
        try:
            norm = lookup_pipe_normative_limits(diameter)
        except ValueError:
            continue
        if not norm.get("min_slope_verified_for_verdict") and slope < float(norm["design_min_slope"]) - 1e-12:
            count += 1
    return count


def _sandbox_progress_key(report: dict[str, Any]) -> tuple[int, int, int, int]:
    """沙箱改进判断与排序的主序：裸违约 -> 碰撞 -> 已加固待审 -> 工程启发式坡度不足。"""
    return (
        int(report.get("unmitigated_violation_count", report["violation_count"])),
        int(report["hard_clash_count"]),
        int(report.get("pending_exception_count", 0)),
        int(report.get("engineering_slope_deficit_count", 0)),
    )


def check_candidate_state(
    candidate: dict[str, Any],
    *,
    rule_context: FrozenRuleContext | dict[str, Any] | None = None,
    exception_approvals: Sequence[CoverExceptionApproval | dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """与 ``validate_utility_candidate`` 统一真值的候选状态体检入口。

    - 未提供绑定当前候选哈希、规则上下文哈希、规则、管段与适用范围的
      ``CoverExceptionApproval(status="approved")`` 时，即使落实了
      ``concrete_encasement`` 也只计为已加固待审（``pending_exception_count``），
      ``exception_applied`` 保持 ``False``、``executable`` 保持 ``False``，
      且覆土失败仍如实计入 ``violation_count``。
    - ``unmitigated_violation_count`` 与 ``engineering_slope_deficit_count``
      仅供 CEGIS 沙箱区分拟定/保守改进与无作为，绝不掩盖 ``unknown`` 或未批准事实。
    """
    payload = _solver_payload(candidate)
    context = freeze_rule_context() if rule_context is None else FrozenRuleContext.model_validate(rule_context)
    result = validate_utility_candidate(
        UtilityCandidate(solver_input=deepcopy(payload)),
        rule_context=context,
        exception_approvals=exception_approvals,
    )
    issues: list[dict[str, Any]] = []
    violation_count = 0
    hard_clash_count = 0
    exception_applied = False
    pending_exception_count = 0
    protection_implemented_count = 0
    for issue in result.issues:
        item = issue.model_dump(mode="json")
        ev = item.get("evidence") or {}
        if item.get("status") == "fail" and item.get("check_name") == "cover_depth_in_spec":
            for key in (
                "allow_exception_proposal",
                "protection_implemented",
                "protection_measure",
                "exception_floor_m",
                "exception_approved",
                "exception_applied",
                "exception_approval_status",
                "exception_approval_id",
            ):
                if key in ev:
                    item[key] = ev[key]
            if ev.get("protection_implemented"):
                protection_implemented_count += 1
            if ev.get("exception_applied"):
                exception_applied = True
            measured = item.get("measured_value")
            within_floor = (
                isinstance(measured, (int, float))
                and not isinstance(measured, bool)
                and float(measured) >= EXCEPTION_MIN_COVER_M - 1e-9
            )
            if ev.get("protection_implemented") and within_floor and not ev.get("exception_applied"):
                pending_exception_count += 1
        is_violation = item.get("status") == "fail" and item.get("severity") != "info" and not item.get("exception_applied")
        if is_violation:
            violation_count += 1
            if item.get("check_name") in CLASH_CHECK_NAMES:
                hard_clash_count += 1
        issues.append(item)
    unknown_count = sum(1 for item in issues if item.get("status") == "unknown" and item.get("severity") != "info")
    unmitigated_violation_count = max(0, violation_count - pending_exception_count)
    return {
        "issues": issues,
        "violation_count": violation_count,
        "unmitigated_violation_count": unmitigated_violation_count,
        "hard_clash_count": hard_clash_count,
        "unknown_count": unknown_count,
        "exception_applied": exception_applied,
        "pending_exception_count": pending_exception_count,
        "protection_implemented_count": protection_implemented_count,
        "engineering_slope_deficit_count": _engineering_slope_deficit_count(payload),
        "executable": bool(result.executable),
        "candidate_sha256": result.candidate_sha256,
        "engineering_cost": compute_engineering_cost(payload),
    }


def _patches_for_list_replacement(path: str, old_list: list[Any], new_list: list[Any], reason: str) -> dict[str, Any]:
    return {"path": path, "old_value": deepcopy(old_list), "value": deepcopy(new_list), "reason": reason}


def _op_slope_regrade(payload: dict[str, Any], *, context: FrozenRuleContext, locked_paths: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """算子 1：顺坡传导调坡（含与既有行为完全兼容的均匀下调锚点级联）。"""
    patches: list[dict[str, Any]] = []
    slope_limit = context.design_limits.min_slope_sewage_d300_concrete
    segments = payload.get("segments")
    if not isinstance(segments, list):
        return patches
    regraded = False
    for index, segment in enumerate(segments):
        if not isinstance(segment, dict):
            continue
        value = _finite(segment.get("design_slope"))
        if value is None:
            continue
        diameter = _finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM
        if math.isclose(diameter, SUPPORTED_DIAMETER_MM, abs_tol=1e-9):
            if slope_limit is None or not slope_limit.usable_for_verdict:
                continue
            limit, rule_id, provenance = slope_limit.limit_value, slope_limit.rule_id, slope_limit.provenance()
        else:
            norm = lookup_pipe_normative_limits(diameter)
            limit = float(norm["design_min_slope"])
            rule_id = str(norm["design_min_slope_source"])
            if norm.get("min_slope_verified_for_verdict"):
                provenance = f"限值来源={rule_id}"
            else:
                provenance = (
                    f"限值来源={rule_id}（工程保守下限，仅用于候选修复；"
                    f"{norm['min_slope_source_rule']} 仍需水力计算复核）"
                )
        path = f"/segments/{index}/design_slope"
        if value < limit - 1e-12 and not path_is_locked(path, locked_paths):
            reason = (
                f"{rule_id}: raise slope to verified minimum; {provenance}"
                if math.isclose(diameter, SUPPORTED_DIAMETER_MM, abs_tol=1e-9)
                else f"{rule_id}: raise slope to conservative design target; {provenance}"
            )
            patches.append({
                "path": path, "old_value": value, "value": limit,
                "reason": reason,
            })
            segment["design_slope"] = limit
            regraded = True
    if regraded:
        geometry = _solve_network_geometry(payload)
        if geometry["ok"]:
            for node_index, node in enumerate(payload.get("nodes") or []):
                if not isinstance(node, dict):
                    continue
                anchor = _finite(node.get("invert_anchor_m"))
                natural = geometry["natural_invert"].get(str(node.get("node_id")))
                path = f"/nodes/{node_index}/invert_anchor_m"
                if (
                    anchor is not None
                    and natural is not None
                    and anchor > natural + INVERT_TOLERANCE_M
                    and not path_is_locked(path, locked_paths)
                ):
                    patches.append({
                        "path": path, "old_value": anchor, "value": natural,
                        "reason": f"op_slope_regrade: 坡度抬升后向下游未锁定节点传导重算 invert_anchor_m（原锚点 {anchor:.6f} 高于来流管底 {natural:.6f}）",
                    })
                    node["invert_anchor_m"] = natural
    # 端点覆土不足：所有显式锚点均未锁定时整体等量下调（保持跌水相对关系；与既有行为一致）。
    validation = validate_utility_candidate(UtilityCandidate(solver_input=payload), rule_context=context)
    if validation.compiled_ir is not None:
        cover_shortfall = max(
            (float(issue.required_value) - float(issue.measured_value)
             for issue in validation.issues
             if issue.check_name == "cover_depth_in_spec" and issue.status == "fail"
             and isinstance(issue.required_value, (int, float)) and not isinstance(issue.required_value, bool)
             and isinstance(issue.measured_value, (int, float)) and not isinstance(issue.measured_value, bool)),
            default=0.0,
        )
        if cover_shortfall > 1e-9:
            anchors = [
                (index, node["invert_anchor_m"])
                for index, node in enumerate(payload.get("nodes") or [])
                if isinstance(node, dict) and _finite(node.get("invert_anchor_m")) is not None
            ]
            if anchors and not any(path_is_locked(f"/nodes/{index}/invert_anchor_m", locked_paths) for index, _ in anchors):
                for index, value in anchors:
                    patches.append({
                        "path": f"/nodes/{index}/invert_anchor_m", "old_value": value, "value": value - cover_shortfall,
                        "reason": f"endpoint cover shortfall {cover_shortfall:.9g} m: lower every explicit anchor uniformly, preserving relative drops; does not verify terrain between nodes",
                    })
                    payload["nodes"][index]["invert_anchor_m"] = value - cover_shortfall
    return patches


def _node_cover_shortfalls(payload: dict[str, Any]) -> list[tuple[int, dict[str, Any], float]]:
    """覆土不足的未锁定节点：(节点下标, 节点, 缺口 m)。"""
    geometry = _solve_network_geometry(payload)
    if not geometry["ok"]:
        return []
    nodes = payload.get("nodes") or []
    segments = {str(s.get("segment_id")): s for s in payload.get("segments") or [] if isinstance(s, dict)}
    shortfalls: list[tuple[int, dict[str, Any], float]] = []
    for index, node in enumerate(nodes):
        if not isinstance(node, dict) or node.get("node_type") == "junction":
            continue
        outgoing_ids = [
            sid for sid, solved in geometry["segments"].items() if solved["start_node_id"] == node.get("node_id")
        ]
        worst = None
        for sid in outgoing_ids:
            segment = segments.get(sid)
            if segment is None:
                continue
            crown = _segment_crown_offset_m(segment)
            if crown is None:
                continue
            try:
                norm = lookup_pipe_normative_limits(
                    _finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM,
                    str(segment.get("surface_context") or "driveway"),
                )
            except ValueError:
                continue
            cover = (_finite(node.get("ground_elevation_m")) or 0.0) - geometry["outgoing_invert"][str(node.get("node_id"))] - crown
            shortfall = float(norm["min_cover_m"]) - cover
            if shortfall > 1e-9 and (worst is None or shortfall > worst):
                worst = shortfall
        if worst is not None:
            shortfalls.append((index, node, worst))
    return shortfalls


def _segments_locked_from(start_idx: int, locked_paths: tuple[str, ...] | list[str]) -> bool:
    """Return True if /segments or any /segments/{k}... lock with k >= start_idx would break on split/replace."""
    for lock in locked_paths:
        if lock.rstrip("/") == "/segments":
            return True
        if lock.startswith("/segments/"):
            rest = lock[len("/segments/"):]
            head = rest.split("/", 1)[0]
            if head.isdigit() and int(head) >= start_idx:
                return True
    return False


def _target_repair_improved(
    baseline_report: dict[str, Any],
    trial_report: dict[str, Any],
    *,
    cleared_segment_ids: set[str],
    obstacle_id: str | None = None,
    check_names: frozenset[str] = CLASH_CHECK_NAMES,
) -> bool:
    """Accept a local single-target repair if the repaired segment(s) clear check_names and global failures decrease."""
    for item in trial_report.get("issues") or []:
        if item.get("status") != "fail" or item.get("check_name") not in check_names:
            continue
        objs = {str(o) for o in (item.get("object_ids") or ())}
        if objs & cleared_segment_ids:
            return False
    base_hard = int(baseline_report.get("hard_clash_count", 0))
    new_hard = int(trial_report.get("hard_clash_count", 0))
    base_viol = int(baseline_report.get("violation_count", 0))
    new_viol = int(trial_report.get("violation_count", 0))
    if new_viol > base_viol:
        return False
    return new_hard < base_hard or (new_hard == base_hard and new_viol < base_viol)


def _op_drop_manhole(payload: dict[str, Any], *, context: FrozenRuleContext, locked_paths: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """算子 2：局部跌水井——覆土不足或跨越障碍物时，只下调未锁定节点并标记跌水。"""
    geometry = _solve_network_geometry(payload)
    if not geometry["ok"]:
        return []
    original_nodes = deepcopy(payload.get("nodes") or [])
    touched = False
    # 触发路径 A：节点出流侧覆土不足。
    for index, node, shortfall in _node_cover_shortfalls(payload):
        path = f"/nodes/{index}/invert_anchor_m"
        if path_is_locked(path, locked_paths):
            continue
        outgoing = geometry["outgoing_invert"].get(str(node.get("node_id")))
        if outgoing is None:
            continue
        delta = shortfall + 0.05
        node["invert_anchor_m"] = round(outgoing - delta, 6)
        node["manhole_type"] = "drop_manhole"
        node["drop_height_m"] = round(delta, 3)
        touched = True
    # 触发路径 B：管段与障碍物三维外包络冲突（跨越障碍物）——把起端未锁定节点
    # 压到障碍物底面以下（净距 = 最小净距 + 包络半径），CEGIS 逐级加余量验证。
    result = validate_utility_candidate(UtilityCandidate(solver_input=payload), rule_context=context)
    baseline_report = check_candidate_state(payload, rule_context=context)
    physical_targets = [
        (str(ids[0]) if ids else None, str(ids[1]) if len(ids) > 1 else None)
        for ids in (
            tuple(str(item) for item in issue.object_ids)
            for issue in result.issues
            if issue.status == "fail" and issue.check_name == "physical_obstacle_clearance"
        )
    ]
    obstacles_raw = payload.get("collision_context")
    obstacles = obstacles_raw.get("obstacles") if isinstance(obstacles_raw, dict) else None
    obstacle_by_id = {str(o.get("obstacle_id")): o for o in (obstacles or []) if isinstance(o, dict)}
    segments_by_id = {str(s.get("segment_id")): s for s in payload.get("segments") or [] if isinstance(s, dict)}
    for segment_id, obstacle_id in dict.fromkeys(physical_targets):
        segment = segments_by_id.get(segment_id or "")
        obstacle = obstacle_by_id.get(obstacle_id or "")
        if not isinstance(segment, dict) or not isinstance(obstacle, dict):
            continue
        start_index = next(
            (i for i, n in enumerate(payload.get("nodes") or [])
             if isinstance(n, dict) and str(n.get("node_id")) == str(segment.get("start_node_id"))),
            None,
        )
        if start_index is None or path_is_locked(f"/nodes/{start_index}/invert_anchor_m", locked_paths):
            continue
        clearance_line = _obstacle_bottom_z(obstacle)
        if clearance_line is None:
            continue
        try:
            inner, outer = resolve_dimensions(
                segment.get("inner_diameter_mm"), segment.get("outer_diameter_mm"), segment.get("wall_thickness_mm")
            )
        except ValueError:
            continue
        if inner is None or outer is None:
            continue
        required = clearance_line - inner / 2000.0 - outer / 2000.0 - 0.15
        for extra in (0.1, 0.35, 0.6, 0.85, 1.1, 1.6):
            trial = deepcopy(payload)
            node = trial["nodes"][start_index]
            current = geometry["outgoing_invert"].get(str(node.get("node_id")))
            if current is None:
                break
            target = min(_finite(node.get("invert_anchor_m")) or current, required - extra)
            if target >= current - 1e-9:
                break
            node["invert_anchor_m"] = round(target, 6)
            node["manhole_type"] = "drop_manhole"
            node["drop_height_m"] = round(current - target, 3)
            report = check_candidate_state(trial, rule_context=context)
            if _target_repair_improved(
                baseline_report,
                report,
                cleared_segment_ids={str(segment_id)},
                obstacle_id=obstacle_id,
                check_names=frozenset({"physical_obstacle_clearance"}),
            ):
                payload["nodes"] = trial["nodes"]
                baseline_report = report
                touched = True
                break
    if not touched:
        return []
    return [_patches_for_list_replacement(
        "/nodes", original_nodes, payload["nodes"],
        "op_drop_manhole: 覆土不足或跨越障碍物时，仅下调未锁定节点锚点并设为局部跌水井（manhole_type=drop_manhole）",
    )]


def _obstacle_bottom_z(obstacle: dict[str, Any]) -> float | None:
    if obstacle.get("kind") == "aabb" and isinstance(obstacle.get("min_corner"), dict):
        value = _finite(obstacle["min_corner"].get("z_m"))
        return value
    start, end = obstacle.get("start_center"), obstacle.get("end_center")
    if isinstance(start, dict) and isinstance(end, dict):
        zs = [_finite(start.get("z_m")), _finite(end.get("z_m"))]
        zs = [z for z in zs if z is not None]
        if not zs:
            return None
        return min(zs) - (_finite(obstacle.get("outer_diameter_mm")) or 0.0) / 2000.0
    return None


def _clash_targets(payload: dict[str, Any], issues: list[UtilityIssue]) -> list[tuple[str, str | None]]:
    """从校验问题提取 (segment_id, obstacle_id | None) 冲突对。"""
    targets: list[tuple[str, str | None]] = []
    for issue in issues:
        if issue.status != "fail" or issue.check_name not in CLASH_CHECK_NAMES:
            continue
        ids = [str(item) for item in issue.object_ids]
        segment_id = next((item for item in ids if item and not item.startswith(("OB-", "ob-")) or "-" not in item), ids[0] if ids else None)
        obstacle_id = next((item for item in ids if item != segment_id), None)
        if segment_id:
            targets.append((segment_id, obstacle_id))
    seen: set[tuple[str, str | None]] = set()
    return [t for t in targets if not (t in seen or seen.add(t))]


def _obstacle_center(obstacle: dict[str, Any]) -> tuple[float, float, float] | None:
    if obstacle.get("kind") == "aabb" and isinstance(obstacle.get("min_corner"), dict) and isinstance(obstacle.get("max_corner"), dict):
        low, high = obstacle["min_corner"], obstacle["max_corner"]
        try:
            return (
                (float(low["x_m"]) + float(high["x_m"])) / 2,
                (float(low["y_m"]) + float(high["y_m"])) / 2,
                (float(low["z_m"]) + float(high["z_m"])) / 2,
            )
        except (KeyError, TypeError, ValueError):
            return None
    start = obstacle.get("start_center")
    end = obstacle.get("end_center")
    if isinstance(start, dict) and isinstance(end, dict):
        try:
            return (
                (float(start["x_m"]) + float(end["x_m"])) / 2,
                (float(start["y_m"]) + float(end["y_m"])) / 2,
                (float(start["z_m"]) + float(end["z_m"])) / 2,
            )
        except (KeyError, TypeError, ValueError):
            return None
    return None


def _try_detour_offsets(payload: dict[str, Any], segment: dict[str, Any], obstacle: dict[str, Any], sign: float, locked_paths: tuple[str, ...] | list[str], *, context: FrozenRuleContext | None = None, baseline_report: dict[str, Any] | None = None) -> list[dict[str, Any]] | None:
    """沿障碍物包络盒法向构造正交折线绕行（CEGIS 反例驱动：逐步加大偏移直至冲突消除）。

    绕行几何为标准三段式：在障碍物投影点前后各 ``standoff`` 处插入两座绕行井，
    均向障碍物法向反侧偏移 ``standoff``，形成"先偏移—平行跨越—再回归"的折线。
    """
    sid = str(segment["segment_id"])
    seg_idx = next((i for i, s in enumerate(payload.get("segments") or []) if isinstance(s, dict) and str(s.get("segment_id")) == sid), None)
    if seg_idx is None or _segments_locked_from(seg_idx, locked_paths):
        return None
    nodes = {str(n.get("node_id")): n for n in payload.get("nodes") or [] if isinstance(n, dict)}
    start_node, end_node = nodes.get(str(segment.get("start_node_id"))), nodes.get(str(segment.get("end_node_id")))
    if not start_node or not end_node:
        return None
    x1, y1 = _finite(start_node.get("x_m")) or 0.0, _finite(start_node.get("y_m")) or 0.0
    x2, y2 = _finite(end_node.get("x_m")) or 0.0, _finite(end_node.get("y_m")) or 0.0
    dx, dy = x2 - x1, y2 - y1
    length = math.hypot(dx, dy)
    if length <= 1e-6:
        return None
    ax, ay = dx / length, dy / length
    ux, uy = -ay, ax  # 法向单位向量
    center = _obstacle_center(obstacle)
    if center is None:
        return None
    t = ((center[0] - x1) * ax + (center[1] - y1) * ay) / length
    t = min(0.85, max(0.15, t))
    norm_limits = None
    try:
        norm_limits = lookup_pipe_normative_limits(_finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM)
    except ValueError:
        norm_limits = None
    base = max(1.2, float((norm_limits or {}).get("min_obstacle_clearance_m", 0.15)) + 1.05)
    original_nodes = deepcopy(payload.get("nodes") or [])
    original_segments = deepcopy(payload.get("segments") or [])
    base_state = baseline_report or check_candidate_state(payload, rule_context=context)
    obs_id = str(obstacle.get("obstacle_id")) if obstacle.get("obstacle_id") else None
    for step in range(13):
        standoff = base + 0.5 * step
        work = deepcopy(payload)
        work_nodes = {str(n.get("node_id")): n for n in work.get("nodes") or [] if isinstance(n, dict)}
        s_node, e_node = work_nodes[str(segment["start_node_id"])], work_nodes[str(segment["end_node_id"])]
        sx, sy = _finite(s_node.get("x_m")) or 0.0, _finite(s_node.get("y_m")) or 0.0
        ex, ey = _finite(e_node.get("x_m")) or 0.0, _finite(e_node.get("y_m")) or 0.0
        gs = _finite(s_node.get("ground_elevation_m")) or 0.0
        ge = _finite(e_node.get("ground_elevation_m")) or 0.0
        detour_1, detour_2 = f"{sid}-det-1", f"{sid}-det-2"
        if detour_1 in work_nodes or detour_2 in work_nodes:
            return None
        station_1, station_2 = t * length - standoff, t * length + standoff
        station_1 = min(max(station_1, 0.05 * length), 0.95 * length)
        station_2 = min(max(station_2, station_1 + 0.05 * length), 0.98 * length)
        d1 = {"node_id": detour_1, "node_type": "manhole",
              "x_m": round(x1 + ax * station_1 + ux * standoff * sign, 4),
              "y_m": round(y1 + ay * station_1 + uy * standoff * sign, 4),
              "ground_elevation_m": round(gs + (ge - gs) * (station_1 / length), 4),
              "invert_anchor_m": None, "connection_radius_m": 0.6}
        d2 = {"node_id": detour_2, "node_type": "manhole",
              "x_m": round(x1 + ax * station_2 + ux * standoff * sign, 4),
              "y_m": round(y1 + ay * station_2 + uy * standoff * sign, 4),
              "ground_elevation_m": round(gs + (ge - gs) * (station_2 / length), 4),
              "invert_anchor_m": None, "connection_radius_m": 0.6}
        work["nodes"] = [*(work.get("nodes") or []), d1, d2]
        new_length = (
            math.hypot(d1["x_m"] - sx, d1["y_m"] - sy)
            + math.hypot(d2["x_m"] - d1["x_m"], d2["y_m"] - d1["y_m"])
            + math.hypot(ex - d2["x_m"], ey - d2["y_m"])
        )
        slope = max(0.0, _finite(segment.get("design_slope")) or 0.0)
        adjusted = round(slope * length / new_length, 8) if new_length > 1e-6 else slope
        try:
            min_slope = float(lookup_pipe_normative_limits(
                _finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM
            )["design_min_slope"])
        except ValueError:
            min_slope = 0.0
        adjusted = max(adjusted, min_slope)
        sub = []
        for k, (a, b) in enumerate(((s_node["node_id"], detour_1), (detour_1, detour_2), (detour_2, e_node["node_id"]))):
            sub.append({
                **{key: segment.get(key) for key in ("diameter_mm", "material", "surface_context", "inner_diameter_mm", "outer_diameter_mm", "wall_thickness_mm")},
                "segment_id": f"{sid}-det-{chr(ord('a') + k)}",
                "start_node_id": a, "end_node_id": b,
                "design_slope": adjusted,
            })
        work["segments"] = [s for s in work.get("segments") or [] if s.get("segment_id") != sid] + sub
        report = check_candidate_state(work, rule_context=context)
        detour_ids = {s["segment_id"] for s in sub}
        if _target_repair_improved(base_state, report, cleared_segment_ids=detour_ids, obstacle_id=obs_id):
            patches = [
                _patches_for_list_replacement("/nodes", original_nodes, work["nodes"], f"op_lateral_detour: 沿障碍物包络盒法向插入绕行井对 {detour_1}/{detour_2}（偏移 standoff={standoff:.2f}m 避开障碍物中心）"),
                _patches_for_list_replacement("/segments", original_segments, work["segments"], f"op_lateral_detour: 管段 {sid} 拆分为三段正交折线绕行（总坡降按原值折算）"),
            ]
            payload.clear()
            payload.update(work)
            return patches
    return None


def _op_lateral_detour(payload: dict[str, Any], *, context: FrozenRuleContext, locked_paths: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """算子 3：平面正交折线绕行——针对三维障碍物净距冲突偏移/插入绕行节点。"""
    result = validate_utility_candidate(UtilityCandidate(solver_input=payload), rule_context=context)
    targets = _clash_targets(payload, result.issues)
    if not targets:
        return []
    context_obstacles = payload.get("collision_context")
    obstacles = context_obstacles.get("obstacles") if isinstance(context_obstacles, dict) else None
    obstacle_by_id = {str(o.get("obstacle_id")): o for o in (obstacles or []) if isinstance(o, dict)}
    segments = {str(s.get("segment_id")): s for s in payload.get("segments") or [] if isinstance(s, dict)}
    for segment_id, obstacle_id in targets:
        segment = segments.get(segment_id)
        if segment is None:
            continue
        obstacle = obstacle_by_id.get(str(obstacle_id)) if obstacle_id else ((obstacles or [{}])[0] if obstacles else None)
        if not isinstance(obstacle, dict) or not obstacle:
            continue
        center = _obstacle_center(obstacle)
        nodes = {str(n.get("node_id")): n for n in payload.get("nodes") or [] if isinstance(n, dict)}
        start_node, end_node = nodes.get(str(segment.get("start_node_id"))), nodes.get(str(segment.get("end_node_id")))
        if not start_node or not end_node:
            continue
        sign = 1.0
        if center is not None:
            x1, y1 = _finite(start_node.get("x_m")) or 0.0, _finite(start_node.get("y_m")) or 0.0
            x2, y2 = _finite(end_node.get("x_m")) or 0.0, _finite(end_node.get("y_m")) or 0.0
            dx, dy = x2 - x1, y2 - y1
            length = math.hypot(dx, dy) or 1.0
            ux, uy = -dy / length, dx / length
            offset = (center[0] - x1) * ux + (center[1] - y1) * uy
            sign = -1.0 if offset > 0 else 1.0
        patches = _try_detour_offsets(payload, segment, obstacle, sign, locked_paths, context=context)
        if patches:
            return patches
    return []


def _op_insert_intermediate_manhole(payload: dict[str, Any], *, context: FrozenRuleContext, locked_paths: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """算子 4：超长管段自动插井——两井连线中点线性插值插入 W_mid 检查井。"""
    original_nodes = deepcopy(payload.get("nodes") or [])
    original_segments = deepcopy(payload.get("segments") or [])
    nodes = {str(n.get("node_id")): n for n in payload.get("nodes") or [] if isinstance(n, dict)}
    existing_ids = set(nodes)
    new_nodes: list[dict[str, Any]] = []
    replacement: dict[str, list[dict[str, Any]]] = {}
    counter = 1
    for seg_idx, segment in enumerate(payload.get("segments") or []):
        if not isinstance(segment, dict) or _segments_locked_from(seg_idx, locked_paths):
            continue
        start_node = nodes.get(str(segment.get("start_node_id")))
        end_node = nodes.get(str(segment.get("end_node_id")))
        if not start_node or not end_node:
            continue
        length = math.hypot(
            (_finite(end_node.get("x_m")) or 0.0) - (_finite(start_node.get("x_m")) or 0.0),
            (_finite(end_node.get("y_m")) or 0.0) - (_finite(start_node.get("y_m")) or 0.0),
        )
        diameter = _finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM
        try:
            spacing = float(lookup_pipe_normative_limits(diameter)["max_well_spacing_m"])
        except ValueError:
            continue
        if length <= spacing + 1e-9:
            continue
        parts = max(2, math.ceil(length / spacing))
        sx, sy = _finite(start_node.get("x_m")) or 0.0, _finite(start_node.get("y_m")) or 0.0
        ex, ey = _finite(end_node.get("x_m")) or 0.0, _finite(end_node.get("y_m")) or 0.0
        gs = _finite(start_node.get("ground_elevation_m")) or 0.0
        ge = _finite(end_node.get("ground_elevation_m")) or 0.0
        chain = [start_node["node_id"]]
        for k in range(1, parts):
            while f"W_mid_{counter}" in existing_ids:
                counter += 1
            mid_id = f"W_mid_{counter}"
            existing_ids.add(mid_id)
            new_nodes.append({
                "node_id": mid_id, "node_type": "manhole",
                "x_m": round(sx + (ex - sx) * k / parts, 4), "y_m": round(sy + (ey - sy) * k / parts, 4),
                "ground_elevation_m": round(gs + (ge - gs) * k / parts, 4), "invert_anchor_m": None,
                "connection_radius_m": 0.6,
            })
            chain.append(mid_id)
            counter += 1
        chain.append(end_node["node_id"])
        sub = []
        for k in range(parts):
            sub.append({
                **{key: segment.get(key) for key in ("diameter_mm", "material", "surface_context", "inner_diameter_mm", "outer_diameter_mm", "wall_thickness_mm")},
                "segment_id": f"{segment['segment_id']}-s{k + 1}",
                "start_node_id": chain[k], "end_node_id": chain[k + 1],
                "design_slope": segment.get("design_slope"),
            })
        replacement[str(segment["segment_id"])] = sub
    if not new_nodes:
        return []
    payload["nodes"] = [*(payload.get("nodes") or []), *new_nodes]
    payload["segments"] = [
        piece
        for segment in payload.get("segments") or []
        for piece in replacement.get(str(segment.get("segment_id")), [segment] if isinstance(segment, dict) else [])
    ]
    return [
        _patches_for_list_replacement("/nodes", original_nodes, payload["nodes"], f"op_insert_intermediate_manhole: 超长管段中点线性插值插入 {len(new_nodes)} 座 W_mid 检查井（坐标与高程线性插值）"),
        _patches_for_list_replacement("/segments", original_segments, payload["segments"], "op_insert_intermediate_manhole: 原超长管段按井位拆分为合法长度管段（坡度沿原值）"),
    ]


def _op_concrete_encasement_exception(payload: dict[str, Any], *, context: FrozenRuleContext, locked_paths: tuple[str, ...] | list[str]) -> list[dict[str, Any]]:
    """算子 5：受控破限——满包混凝土加固特批（需 constraints.allow_exception_approval 显式授权）。"""
    flags = payload.get("constraints")
    if not (isinstance(flags, dict) and flags.get("allow_exception_approval") is True):
        return []  # 国标特批不能由 CEGIS 自授，必须有显式授权
    geometry = _solve_network_geometry(payload)
    if not geometry["ok"]:
        return []
    nodes = {str(n.get("node_id")): n for n in payload.get("nodes") or [] if isinstance(n, dict)}
    original_segments = deepcopy(payload.get("segments") or [])
    touched = False
    for seg_idx, segment in enumerate(payload.get("segments") or []):
        if not isinstance(segment, dict) or segment.get("protection_measure") == "concrete_encasement":
            continue
        if path_is_locked(f"/segments/{seg_idx}/protection_measure", locked_paths):
            continue
        solved = geometry["segments"].get(str(segment.get("segment_id")))
        if solved is None:
            continue
        start_node, end_node = nodes.get(solved["start_node_id"]), nodes.get(solved["end_node_id"])
        crown = _segment_crown_offset_m(segment)
        if not start_node or not end_node or crown is None:
            continue
        try:
            norm = lookup_pipe_normative_limits(
                _finite(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM,
                str(segment.get("surface_context") or "driveway"),
            )
        except ValueError:
            continue
        cover = min(
            (_finite(start_node.get("ground_elevation_m")) or 0.0) - solved["start_invert_m"],
            (_finite(end_node.get("ground_elevation_m")) or 0.0) - solved["end_invert_m"],
        ) - crown
        if EXCEPTION_MIN_COVER_M - 1e-9 <= cover < float(norm["min_cover_m"]) - 1e-9:
            segment["protection_measure"] = "concrete_encasement"
            touched = True
    if not touched:
        return []
    return [_patches_for_list_replacement(
        "/segments", original_segments, payload["segments"],
        f"op_concrete_encasement_exception: 节点高程受限浅埋管段拟定满包混凝土加固方案（覆土深度 >= {EXCEPTION_MIN_COVER_M:g}m，需绑定人工技术例外审批后方可执行）",
    )]


_OPERATORS: dict[str, Any] = {
    "op_slope_regrade": _op_slope_regrade,
    "op_drop_manhole": _op_drop_manhole,
    "op_lateral_detour": _op_lateral_detour,
    "op_insert_intermediate_manhole": _op_insert_intermediate_manhole,
    "op_concrete_encasement_exception": _op_concrete_encasement_exception,
}


def evaluate_repair_sandbox(
    candidate: UtilityCandidate | dict[str, Any],
    *,
    operator_priority: list[str] | None = None,
    rule_context: FrozenRuleContext | dict[str, Any] | None = None,
    locked_paths: tuple[str, ...] | list[str] = (),
    exception_approvals: Sequence[CoverExceptionApproval | dict[str, Any]] | None = None,
    max_operator_trials: int | None = None,
    constraint_overlay: Any = None,
) -> dict[str, Any]:
    """CEGIS 多分支拓扑沙箱：按计算预算推演算子并按帕累托字典序选出胜出方案。

    选择键为 ``(_sandbox_progress_key, total_cost_score, priority, patch_count)`` 最小；
    ``max_operator_trials`` 可显式限制仅评估前 K 个优先算子（默认 ``None`` 全量评估）。
    沙箱内全部深拷贝推演，绝不改动传入候选。返回完整帕累托账本。
    """
    payload0 = deepcopy(_solver_payload(candidate))
    context = (
        freeze_rule_context(constraint_overlay=constraint_overlay)
        if rule_context is None
        else FrozenRuleContext.model_validate(rule_context)
    )
    priority = list(operator_priority) if operator_priority else list(SANDBOX_OPERATORS)
    ordered_names = [name for name in priority if name in _OPERATORS]
    ordered_names += [name for name in SANDBOX_OPERATORS if name not in ordered_names]
    if max_operator_trials is not None:
        if int(max_operator_trials) < 1:
            raise ValueError(f"max_operator_trials 必须 >= 1，得到 {max_operator_trials!r}")
        ordered_names = ordered_names[: int(max_operator_trials)]

    def run_operator(name: str, work: dict[str, Any]) -> list[dict[str, Any]]:
        return _OPERATORS[name](work, context=context, locked_paths=locked_paths)

    baseline_report = check_candidate_state(
        payload0, rule_context=context, exception_approvals=exception_approvals
    )
    branches: list[tuple[str, dict[str, Any], list[dict[str, Any]]]] = []
    for name in ordered_names:
        work = deepcopy(payload0)
        patches = run_operator(name, work)
        if patches:
            branches.append((name, work, patches))
    regrade = "op_slope_regrade"
    if regrade in ordered_names:
        regrade_work = deepcopy(payload0)
        regrade_patches = run_operator(regrade, regrade_work)
        if regrade_patches:
            for name in ordered_names:
                if name == regrade:
                    continue
                work = deepcopy(regrade_work)
                extra = run_operator(name, work)
                if extra:
                    branches.append((f"{regrade}+{name}", work, [*deepcopy(regrade_patches), *extra]))

    proposals: list[dict[str, Any]] = []
    for name, work, patches in branches:
        report = check_candidate_state(
            work, rule_context=context, exception_approvals=exception_approvals
        )
        proposals.append({
            "operator_name": name,
            "violation_count": report["violation_count"],
            "unmitigated_violation_count": report["unmitigated_violation_count"],
            "hard_clash_count": report["hard_clash_count"],
            "unknown_count": report["unknown_count"],
            "pending_exception_count": report.get("pending_exception_count", 0),
            "engineering_slope_deficit_count": report.get("engineering_slope_deficit_count", 0),
            "total_cost_score": report["engineering_cost"]["total_cost_score"],
            "exception_applied": report["exception_applied"],
            "executable": report["executable"],
            "engineering_cost": report["engineering_cost"],
            "patches": deepcopy(patches),
        })
    proposals.sort(key=lambda item: (
        *_sandbox_progress_key(item),
        item["total_cost_score"],
        ordered_names.index(item["operator_name"].split("+")[0]) if item["operator_name"].split("+")[0] in ordered_names else len(ordered_names),
        len(item["patches"]),
    ))
    baseline = {
        "violation_count": baseline_report["violation_count"],
        "unmitigated_violation_count": baseline_report["unmitigated_violation_count"],
        "hard_clash_count": baseline_report["hard_clash_count"],
        "unknown_count": baseline_report["unknown_count"],
        "pending_exception_count": baseline_report.get("pending_exception_count", 0),
        "engineering_slope_deficit_count": baseline_report.get("engineering_slope_deficit_count", 0),
        "total_cost_score": baseline_report["engineering_cost"]["total_cost_score"],
        "exception_applied": baseline_report["exception_applied"],
        "executable": baseline_report["executable"],
        "engineering_cost": baseline_report["engineering_cost"],
    }
    winner = proposals[0] if proposals else None
    improved = bool(winner) and (_sandbox_progress_key(winner) < _sandbox_progress_key(baseline))
    return {
        "baseline": baseline,
        "pareto_proposals": proposals,
        "winning_operator": winner["operator_name"] if improved and winner else None,
        "winner_patches": deepcopy(winner["patches"]) if improved and winner else [],
        "operator_priority_used": ordered_names,
        "max_operator_trials": max_operator_trials,
        "operator_trials_executed": len(ordered_names),
    }


def propose_candidate_repairs_with_ledger(
    candidate: UtilityCandidate | dict[str, Any],
    *,
    operator_priority: list[str] | None = None,
    rule_context: FrozenRuleContext | dict[str, Any] | None = None,
    locked_paths: tuple[str, ...] | list[str] = (),
    exception_approvals: Sequence[CoverExceptionApproval | dict[str, Any]] | None = None,
    max_operator_trials: int | None = None,
    repair_strategy: Any = None,
    constraint_overlay: Any = None,
) -> dict[str, Any]:
    """返回完整沙箱帕累托比选账本（含胜出算子与补丁）；支持多态替换修复策略端口。"""
    effective_context = rule_context
    if effective_context is None and constraint_overlay is not None:
        effective_context = freeze_rule_context(constraint_overlay=constraint_overlay)
    if repair_strategy is not None:
        from openbimagent.ports.solver_ports import get_repair_strategy

        strategy = get_repair_strategy(repair_strategy)
        return strategy.propose(
            candidate,
            operator_priority=operator_priority,
            rule_context=effective_context,
            locked_paths=locked_paths,
            exception_approvals=exception_approvals,
            max_operator_trials=max_operator_trials,
        )
    return evaluate_repair_sandbox(
        candidate,
        operator_priority=operator_priority,
        rule_context=effective_context,
        locked_paths=locked_paths,
        exception_approvals=exception_approvals,
        max_operator_trials=max_operator_trials,
        constraint_overlay=constraint_overlay,
    )


def propose_candidate_repairs(
    candidate: UtilityCandidate | dict[str, Any],
    *,
    rule_context: FrozenRuleContext | dict[str, Any] | None = None,
    locked_paths: tuple[str, ...] | list[str] = (),
    operator_priority: list[str] | None = None,
    exception_approvals: Sequence[CoverExceptionApproval | dict[str, Any]] | None = None,
    max_operator_trials: int | None = None,
    repair_strategy: Any = None,
    constraint_overlay: Any = None,
) -> list[dict[str, Any]]:
    """Propose bounded input edits without mutating or executing the candidate.

    CEGIS 沙箱版：并行推演 5 大拓扑修复算子（顺坡传导调坡 / 局部跌水井 /
    平面正交折线绕行 / 超长管段自动插井 / 满包混凝土加固受控特批），对每个
    分支运行 ``check_candidate_state`` 与 ``compute_engineering_cost``，按
    ``_sandbox_progress_key`` 与造价字典序选出胜出分支并返回其补丁；无改进时返回空列表。
    锁定节点绝不整体罢工：所有算子只修改未锁定（unlocked）的节点或启用其它拓扑算子。
    """
    return propose_candidate_repairs_with_ledger(
        candidate,
        operator_priority=operator_priority,
        rule_context=rule_context,
        locked_paths=locked_paths,
        exception_approvals=exception_approvals,
        max_operator_trials=max_operator_trials,
        repair_strategy=repair_strategy,
        constraint_overlay=constraint_overlay,
    )["winner_patches"]
