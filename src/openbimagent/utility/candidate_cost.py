"""管网候选工程综合造价 J(S) 与沙箱帕累托序计算（从 utility/candidate.py 拆出，零循环依赖）。"""

from __future__ import annotations

import math
from typing import Any

from openbimagent.utility.geometry import (
    closest_segment_box_points,
    closest_segment_points,
    resolve_dimensions,
    solve_network_chain_geometry,
)
from openbimagent.utility.network_solver import (
    SUPPORTED_DIAMETER_MM,
    lookup_pipe_normative_limits,
)

#: 材料造价加权（指数单位）：每米管、每座检查井、每座跌水井、每段满包加固。
MATERIAL_WEIGHTS: dict[str, float] = {
    "pipe_per_m": 0.9,
    "manhole": 12.0,
    "drop_manhole": 8.0,
    "concrete_encasement": 15.0,
}


def unwrap_solver_payload(candidate: Any) -> dict[str, Any]:
    """接受 UtilityCandidate、`{"solver_input": ...}` 包装或裸 solver_input dict。"""
    if hasattr(candidate, "solver_input") and isinstance(getattr(candidate, "solver_input"), dict):
        return getattr(candidate, "solver_input")
    if isinstance(candidate, dict):
        inner = candidate.get("solver_input")
        if isinstance(inner, dict):
            return inner
        return candidate
    raise TypeError(f"candidate 必须是 dict 或 UtilityCandidate，得到 {type(candidate)!r}")


def finite_float(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(float(value)):
        return None
    return float(value)


def solve_network_geometry(payload: dict[str, Any]) -> dict[str, Any]:
    """对裸 solver_input dict 做与 Network Solver 同构的宽容标高传播。"""
    return solve_network_chain_geometry(payload, default_diameter_mm=SUPPORTED_DIAMETER_MM)


def segment_crown_offset_m(segment: dict[str, Any]) -> float | None:
    try:
        inner, outer = resolve_dimensions(
            segment.get("inner_diameter_mm"), segment.get("outer_diameter_mm"), segment.get("wall_thickness_mm")
        )
    except ValueError:
        return None
    if inner is None or outer is None:
        return None
    return (inner + outer) / 2000.0


def obstacle_surface_clearance_m(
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
                    a,
                    b,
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
                    a,
                    b,
                    (float(start["x_m"]), float(start["y_m"]), float(start["z_m"])),
                    (float(end["x_m"]), float(end["y_m"]), float(end["z_m"])),
                )
            except (KeyError, TypeError, ValueError):
                return None
            distance = nearest.distance_m - (finite_float(obstacle.get("outer_diameter_mm")) or 0.0) / 2000.0
        if minimum_distance is None or distance < minimum_distance:
            minimum_distance = distance
    if minimum_distance is None:
        return None
    return minimum_distance - outer_radius


def compute_engineering_cost(candidate: Any) -> dict[str, Any]:
    """工程综合造价函数 J(S)：土方开挖 + 管井/加固材料的加权指数与安全裕度。"""
    payload = unwrap_solver_payload(candidate)
    geometry = solve_network_geometry(payload)
    nodes = {n.get("node_id"): n for n in payload.get("nodes") or [] if isinstance(n, dict) and n.get("node_id")}
    segments = [s for s in payload.get("segments") or [] if isinstance(s, dict)]
    excavation = 0.0
    total_length = 0.0
    cover_margins: list[float] = []
    clearance_margins: list[float] = []
    for segment in segments:
        solved = geometry["segments"].get(str(segment.get("segment_id")))
        surface = str(segment.get("surface_context") or "driveway")
        diameter_mm = finite_float(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM
        crown = segment_crown_offset_m(segment)
        if solved is not None:
            length = solved["length_m"]
            start_node, end_node = nodes.get(solved["start_node_id"]), nodes.get(solved["end_node_id"])
            if start_node and end_node:
                ground = (
                    (finite_float(start_node.get("ground_elevation_m")) or 0.0)
                    + (finite_float(end_node.get("ground_elevation_m")) or 0.0)
                ) / 2.0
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
                    (finite_float(start_node.get("ground_elevation_m")) or 0.0) - solved["start_invert_m"],
                    (finite_float(end_node.get("ground_elevation_m")) or 0.0) - solved["end_invert_m"],
                )
                cover_margins.append(min(covers) - crown - float(norm["min_cover_m"]))
    manhole_count = sum(1 for n in payload.get("nodes") or [] if isinstance(n, dict) and n.get("node_type") == "manhole")
    drop_count = sum(1 for n in payload.get("nodes") or [] if isinstance(n, dict) and n.get("manhole_type") == "drop_manhole")
    encased = sum(1 for s in segments if s.get("protection_measure") == "concrete_encasement")
    obstacles_raw = (
        (payload.get("collision_context") or {}).get("obstacles")
        if isinstance(payload.get("collision_context"), dict)
        else None
    )
    if geometry["ok"] and obstacles_raw:
        for segment in segments:
            solved = geometry["segments"].get(str(segment.get("segment_id")))
            crown = segment_crown_offset_m(segment)
            diameter_mm = finite_float(segment.get("diameter_mm")) or SUPPORTED_DIAMETER_MM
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
                (finite_float(start_node.get("x_m")) or 0.0, finite_float(start_node.get("y_m")) or 0.0, solved["start_invert_m"] + axis_radius),
                (finite_float(end_node.get("x_m")) or 0.0, finite_float(end_node.get("y_m")) or 0.0, solved["end_invert_m"] + axis_radius),
            ]
            for obstacle in obstacles_raw:
                if not isinstance(obstacle, dict):
                    continue
                clearance = obstacle_surface_clearance_m(axis, outer or diameter_mm, obstacle)
                if clearance is not None:
                    clearance_margins.append(clearance - 0.15)
    material = (
        MATERIAL_WEIGHTS["pipe_per_m"] * total_length
        + MATERIAL_WEIGHTS["manhole"] * manhole_count
        + MATERIAL_WEIGHTS["drop_manhole"] * drop_count
        + MATERIAL_WEIGHTS["concrete_encasement"] * encased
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


def engineering_slope_deficit_count(payload: dict[str, Any]) -> int:
    """统计尚无高置信国标坡度定值且低于工程保守下限（design_min_slope）的管段数，仅用于沙箱提案排序。"""
    count = 0
    for segment in payload.get("segments") or []:
        if not isinstance(segment, dict):
            continue
        slope = finite_float(segment.get("design_slope"))
        diameter = finite_float(segment.get("diameter_mm"))
        if slope is None or diameter is None:
            continue
        try:
            norm = lookup_pipe_normative_limits(diameter)
        except ValueError:
            continue
        if not norm.get("min_slope_verified_for_verdict") and slope < float(norm["design_min_slope"]) - 1e-12:
            count += 1
    return count


def sandbox_progress_key(report: dict[str, Any]) -> tuple[int, int, int, int]:
    """沙箱改进判断与排序的主序：裸违约 -> 碰撞 -> 已加固待审 -> 工程启发式坡度不足。"""
    return (
        int(report.get("unmitigated_violation_count", report["violation_count"])),
        int(report["hard_clash_count"]),
        int(report.get("pending_exception_count", 0)),
        int(report.get("engineering_slope_deficit_count", 0)),
    )


__all__ = [
    "MATERIAL_WEIGHTS",
    "compute_engineering_cost",
    "engineering_slope_deficit_count",
    "finite_float",
    "obstacle_surface_clearance_m",
    "sandbox_progress_key",
    "segment_crown_offset_m",
    "solve_network_geometry",
    "unwrap_solver_payload",
]
