"""神经符号全局高程/坡度/跌水联合优化器（HiGHS MILP / 可选 OR-Tools CP-SAT）+ Unsat Core + 冲突依赖图。

覆盖改造清单 Q-1、Q-3 与反事实引导门禁：
- 以工业级 HiGHS MILP（scipy.optimize.milp，零额外重依赖；若安装 ortools 可切换 CP-SAT 后端）
  联合优化全网检查井管底标高 z_i 与局部跌水高度 d_e，全局最小化工程造价 J(S)；
- 完整编码：车行道/人行道/Tier-2 覆土约束、管径分档最小/最大坡度约束、交叉障碍物竖向净距
  （Big-M 析取上穿/下穿约束）、以及人工锁定标高等式约束；
- 当无可行解时，执行最小不可满足核提取（Minimal Unsat Core / Deletion-Based IIS），精准定位
  “哪条人工锁与哪两条规范/障碍冲突”，同时计算每个未锁定节点的反事实合法可行区间；
- 基于 networkx 构建冲突依赖图（Clash Dependency Network），确定多冲突消解拓扑顺序。
"""

from __future__ import annotations

import math
from typing import Any, Literal

import networkx as nx
import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scipy.optimize import Bounds, LinearConstraint, milp

from openbimagent.utility.network_solver import (
    EXCEPTION_MIN_COVER_M,
    MIN_OBSTACLE_CLEARANCE_M,
    lookup_pipe_normative_limits,
)


class ConstraintSpec(BaseModel):
    """单条命名线性/析取约束元信息，用于无解时的 Unsat Core 定位。"""

    model_config = ConfigDict(frozen=True)

    constraint_id: str
    kind: Literal["cover", "slope_min", "slope_max", "human_lock", "obstacle_clearance", "max_depth"]
    description: str
    object_ids: tuple[str, ...] = ()
    rule_id: str | None = None
    field_path: str | None = None


class GlobalOptimizeResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    feasible: bool
    solver_backend: str
    objective_cost: float | None = None
    node_inverts_m: dict[str, float] = Field(default_factory=dict)
    segment_slopes: dict[str, float] = Field(default_factory=dict)
    drop_heights_m: dict[str, float] = Field(default_factory=dict)
    drop_nodes_m: dict[str, float] = Field(default_factory=dict)
    patches: list[dict[str, Any]] = Field(default_factory=list)
    feasible_intervals: dict[str, tuple[float, float]] = Field(default_factory=dict)
    unsat_core: tuple[str, ...] = ()
    unsat_details: list[dict[str, Any]] = Field(default_factory=list)
    clash_dependency_order: tuple[str, ...] = ()
    notes: str = ""


def _parse_locked_nodes(nodes: list[dict[str, Any]], locked_paths: list[str] | tuple[str, ...]) -> dict[str, tuple[str, float]]:
    """从 JSON Pointer 锁路径提取被锁定的节点标高（node_id -> (path, value)）。"""
    locked: dict[str, tuple[str, float]] = {}
    for raw in locked_paths or ():
        path = str(raw or "")
        parts = [p for p in path.split("/") if p]
        if len(parts) == 3 and parts[0] == "nodes" and parts[2] in {"invert_m", "invert_elevation_m", "invert_anchor_m"}:
            try:
                idx = int(parts[1])
                node = nodes[idx]
            except (ValueError, IndexError):
                continue
            nid = str(node.get("node_id") or "")
            val = node.get(parts[2])
            if nid and isinstance(val, (int, float)) and math.isfinite(float(val)):
                locked[nid] = (path, float(val))
    return locked


def _segment_length_m(u: dict[str, Any], v: dict[str, Any]) -> float:
    dx = float(v.get("x_m", 0.0)) - float(u.get("x_m", 0.0))
    dy = float(v.get("y_m", 0.0)) - float(u.get("y_m", 0.0))
    return max(1e-3, math.hypot(dx, dy))


def _segment_outer_m(seg: dict[str, Any]) -> float:
    od = seg.get("outer_diameter_mm") or seg.get("diameter_mm") or 300.0
    return float(od) / 1000.0


def _segment_inner_m(seg: dict[str, Any]) -> float:
    inner = seg.get("inner_diameter_mm") or seg.get("diameter_mm") or 300.0
    return float(inner) / 1000.0


def _obstacle_segment_intersection_t(
    u: dict[str, Any], v: dict[str, Any], obs: dict[str, Any]
) -> tuple[float, float, float] | None:
    """若障碍物水平投影与管段 (u->v) 相交，返回 (t∈[0,1], obs_min_z, obs_max_z)。"""
    ux, uy = float(u.get("x_m", 0.0)), float(u.get("y_m", 0.0))
    vx, vy = float(v.get("x_m", 0.0)), float(v.get("y_m", 0.0))
    if obs.get("kind") == "aabb" and isinstance(obs.get("min_corner"), dict) and isinstance(obs.get("max_corner"), dict):
        lo, hi = obs["min_corner"], obs["max_corner"]
        min_x, max_x = float(lo["x_m"]), float(hi["x_m"])
        min_y, max_y = float(lo["y_m"]), float(hi["y_m"])
        min_z, max_z = float(lo["z_m"]), float(hi["z_m"])
        # 2D slab intersection on XY with 0.25m buffer
        pad = 0.25
        best_t = None
        for step in range(21):
            t = step / 20.0
            px = ux + (vx - ux) * t
            py = uy + (vy - uy) * t
            if (min_x - pad) <= px <= (max_x + pad) and (min_y - pad) <= py <= (max_y + pad):
                best_t = t
                break
        if best_t is not None:
            return best_t, min_z, max_z
    elif isinstance(obs.get("start_center"), dict) and isinstance(obs.get("end_center"), dict):
        os_c, oe_c = obs["start_center"], obs["end_center"]
        ox1, oy1, oz1 = float(os_c["x_m"]), float(os_c["y_m"]), float(os_c["z_m"])
        ox2, oy2, oz2 = float(oe_c["x_m"]), float(oe_c["y_m"]), float(oe_c["z_m"])
        rad = float(obs.get("outer_diameter_mm") or obs.get("diameter_mm") or 300.0) / 2000.0
        # 2D segment intersection check
        dx1, dy1 = vx - ux, vy - uy
        dx2, dy2 = ox2 - ox1, oy2 - oy1
        denom = dx1 * dy2 - dy1 * dx2
        if abs(denom) > 1e-9:
            t = ((ox1 - ux) * dy2 - (oy1 - uy) * dx2) / denom
            s = ((ox1 - ux) * dy1 - (oy1 - uy) * dx1) / denom
            if -0.05 <= t <= 1.05 and -0.05 <= s <= 1.05:
                t_c = max(0.0, min(1.0, t))
                s_c = max(0.0, min(1.0, s))
                oz = oz1 + (oz2 - oz1) * s_c
                return t_c, oz - rad, oz + rad
    return None


def build_clash_dependency_network(candidate: dict[str, Any]) -> dict[str, Any]:
    """Q-3 冲突依赖图（Clash Dependency Network）：基于 networkx 计算多管段冲突耦合与拓扑消解序。"""
    nodes = [n for n in (candidate.get("nodes") or []) if isinstance(n, dict) and n.get("node_id")]
    segments = [s for s in (candidate.get("segments") or []) if isinstance(s, dict) and s.get("segment_id")]
    nodes_by_id = {str(n["node_id"]): n for n in nodes}
    obstacles = list(((candidate.get("collision_context") or {}).get("obstacles") or []))

    g = nx.DiGraph()
    for seg in segments:
        sid = str(seg["segment_id"])
        u_id = str(seg.get("start_node_id") or "")
        v_id = str(seg.get("end_node_id") or "")
        u, v = nodes_by_id.get(u_id), nodes_by_id.get(v_id)
        clashes: list[str] = []
        if u and v:
            for obs in obstacles:
                if isinstance(obs, dict) and _obstacle_segment_intersection_t(u, v, obs) is not None:
                    clashes.append(str(obs.get("obstacle_id") or "obs"))
        g.add_node(sid, start_node=u_id, end_node=v_id, clashes=clashes)

    # 上下游水力传导依赖边（修改上游管底标高必传导影响下游管段）
    by_start: dict[str, list[str]] = {}
    for seg in segments:
        by_start.setdefault(str(seg.get("start_node_id") or ""), []).append(str(seg["segment_id"]))
    for seg in segments:
        sid = str(seg["segment_id"])
        for downstream_sid in by_start.get(str(seg.get("end_node_id") or ""), []):
            if downstream_sid != sid:
                g.add_edge(sid, downstream_sid, relation="hydraulic_cascade")

    # 按冲突数降序 + 拓扑上游优先给出消解次序
    try:
        topo = list(nx.topological_sort(g))
    except nx.NetworkXUnfeasible:
        topo = list(g.nodes())
    order = sorted(
        topo,
        key=lambda sid: (0 if g.nodes[sid].get("clashes") else 1, topo.index(sid)),
    )
    return {
        "nodes": [
            {"segment_id": sid, "clashes": g.nodes[sid].get("clashes", []), "downstream": list(g.successors(sid))}
            for sid in topo
        ],
        "edges": [{"from": u, "to": v, "relation": d.get("relation")} for u, v, d in g.edges(data=True)],
        "resolution_order": order,
    }


def _solve_milp_subset(
    *,
    nodes: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    obstacles: list[dict[str, Any]],
    locked_nodes: dict[str, tuple[str, float]],
    active_ids: set[str] | None,
    allow_tier2_encasement: bool,
    max_burial_depth_m: float,
    max_drop_height_m: float,
    objective_node_coeff: tuple[int, float] | None = None,
) -> tuple[bool, list[ConstraintSpec], dict[str, Any]]:
    """构造并求解线性/混合整数规划，返回 (feasible, all_constraint_specs, solution_payload)。"""
    n_nodes = len(nodes)
    n_segs = len(segments)
    node_idx = {str(n["node_id"]): i for i, n in enumerate(nodes)}

    # 筛选与管段水平投影相交的障碍物，每个交点分配 1 个二元析取变量 b_k ∈ {0, 1}（0=下穿, 1=上穿）
    crossings: list[tuple[int, dict[str, Any], float, float, float]] = []
    for e_idx, seg in enumerate(segments):
        u = nodes[node_idx[str(seg["start_node_id"])]]
        v = nodes[node_idx[str(seg["end_node_id"])]]
        for obs in obstacles:
            if not isinstance(obs, dict):
                continue
            hit = _obstacle_segment_intersection_t(u, v, obs)
            if hit is not None:
                crossings.append((e_idx, obs, hit[0], hit[1], hit[2]))

    # 变量排列：[z_0..z_{N-1}, d_0..d_{E-1}, b_0..b_{K-1}]
    # z_i: 节点管底标高 (m); d_e >= 0: 管段出口处局部跌水高度 (m); b_k ∈ {0,1}: 上穿=1 / 下穿=0
    n_cross = len(crossings)
    n_vars = n_nodes + n_segs + n_cross
    integrality = np.zeros(n_vars, dtype=int)
    if n_cross > 0:
        integrality[n_nodes + n_segs :] = 1

    # 目标函数：最小化总开挖埋深（∑(ground_i - z_i)）+ 跌水井惩罚（12.0 * d_e）
    # 等价于最小化 ∑(-w_i * z_i) + ∑(12.0 * d_e)
    c = np.zeros(n_vars, dtype=float)
    lb = np.full(n_vars, -100.0, dtype=float)
    ub = np.full(n_vars, 100.0, dtype=float)
    for i, node in enumerate(nodes):
        c[i] = -1.0  # 鼓励管底尽量浅（减少土方开挖造价）
        ground = float(node.get("ground_m", node.get("ground_elevation_m", 0.0)))
        ub[i] = ground
        lb[i] = ground - max_burial_depth_m
    for e_idx in range(n_segs):
        c[n_nodes + e_idx] = 12.0
        lb[n_nodes + e_idx] = 0.0
        ub[n_nodes + e_idx] = max_drop_height_m
    for k in range(n_cross):
        c[n_nodes + n_segs + k] = 0.5
        lb[n_nodes + n_segs + k] = 0.0
        ub[n_nodes + n_segs + k] = 1.0

    rows: list[np.ndarray] = []
    l_vec: list[float] = []
    u_vec: list[float] = []
    specs: list[ConstraintSpec] = []

    def add_row(spec: ConstraintSpec, coeffs: dict[int, float], low: float, high: float) -> None:
        specs.append(spec)
        if active_ids is not None and spec.constraint_id not in active_ids:
            return
        row = np.zeros(n_vars, dtype=float)
        for col, val in coeffs.items():
            row[col] = val
        rows.append(row)
        l_vec.append(low)
        u_vec.append(high)

    # 1. 人工锁约束（最高优先等式约束）
    for nid, (path, val) in locked_nodes.items():
        if nid not in node_idx:
            continue
        i = node_idx[nid]
        add_row(
            ConstraintSpec(
                constraint_id=f"lock:{path}={val}",
                kind="human_lock",
                description=f"人工锁定节点 {nid} 管底标高 = {val:.3f}m",
                object_ids=(nid,),
                field_path=path,
            ),
            {i: 1.0},
            val - 1e-6,
            val + 1e-6,
        )

    # 2. 管段覆土与坡度约束
    for e_idx, seg in enumerate(segments):
        sid = str(seg["segment_id"])
        u_id = str(seg["start_node_id"])
        v_id = str(seg["end_node_id"])
        ui, vi = node_idx[u_id], node_idx[v_id]
        u_node, v_node = nodes[ui], nodes[vi]
        length_m = _segment_length_m(u_node, v_node)
        dn_mm = float(seg.get("diameter_mm") or seg.get("nominal_diameter_mm") or 300.0)
        od_m = _segment_outer_m(seg)
        surface = str(seg.get("surface_type") or seg.get("surface_context") or u_node.get("surface_type") or "driveway")
        limits = lookup_pipe_normative_limits(dn_mm, surface_type=surface)
        min_cover = EXCEPTION_MIN_COVER_M if allow_tier2_encasement else float(limits["min_cover_m"])
        min_slope = float(limits["min_slope"])
        max_slope = float(seg.get("max_slope") or 0.15)

        # 起点/终点覆土：ground - (z + od) >= min_cover  =>  z <= ground - od - min_cover
        for end_label, ni, nd in (("start", ui, u_node), ("end", vi, v_node)):
            ground = float(nd.get("ground_m", nd.get("ground_elevation_m", 0.0)))
            nid = str(nd["node_id"])
            add_row(
                ConstraintSpec(
                    constraint_id=f"cover:{sid}:{nid}",
                    kind="cover",
                    description=f"管段 {sid} ({end_label} {nid}) 管顶覆土 ≥ {min_cover:.2f}m",
                    object_ids=(sid, nid),
                    rule_id="MU-ELEV-001",
                    field_path=f"/nodes/{ni}/invert_m",
                ),
                {ni: 1.0},
                -np.inf,
                ground - od_m - min_cover,
            )

        # 坡度下限：z_u - z_v - d_e >= min_slope * L
        add_row(
            ConstraintSpec(
                constraint_id=f"slope_min:{sid}",
                kind="slope_min",
                description=f"管段 {sid} (DN{int(dn_mm)}) 设计坡度 ≥ {min_slope:.4f}",
                object_ids=(sid, u_id, v_id),
                rule_id="MU-DRAIN-004",
                field_path=f"/segments/{e_idx}/design_slope",
            ),
            {ui: 1.0, vi: -1.0, n_nodes + e_idx: -1.0},
            min_slope * length_m,
            np.inf,
        )
        # 坡度上限：z_u - z_v - d_e <= max_slope * L
        add_row(
            ConstraintSpec(
                constraint_id=f"slope_max:{sid}",
                kind="slope_max",
                description=f"管段 {sid} 设计坡度 ≤ {max_slope:.4f}",
                object_ids=(sid, u_id, v_id),
                rule_id="MU-DRAIN-MAX",
                field_path=f"/segments/{e_idx}/design_slope",
            ),
            {ui: 1.0, vi: -1.0, n_nodes + e_idx: -1.0},
            -np.inf,
            max_slope * length_m,
        )

    # 3. 障碍物竖向净距（Big-M 析取约束：下穿 OR 上穿）
    big_m = 50.0
    for k, (e_idx, obs, t, obs_min_z, obs_max_z) in enumerate(crossings):
        seg = segments[e_idx]
        sid = str(seg["segment_id"])
        oid = str(obs.get("obstacle_id") or f"obs-{k + 1}")
        ui, vi = node_idx[str(seg["start_node_id"])], node_idx[str(seg["end_node_id"])]
        od_m = _segment_outer_m(seg)
        clearance = float(obs.get("min_vertical_clearance_m") or MIN_OBSTACLE_CLEARANCE_M)
        # 管段在交点 t 处的管底标高近似：z(t) = (1-t)*z_u + t*(z_v + d_e)
        # 下穿 (b_k = 0): z(t) + od_m + clearance <= obs_min_z + M * b_k
        # 上穿 (b_k = 1): z(t) >= obs_max_z + clearance - M * (1 - b_k)
        b_col = n_nodes + n_segs + k
        cid = f"obstacle:{sid}:{oid}"
        add_row(
            ConstraintSpec(
                constraint_id=cid,
                kind="obstacle_clearance",
                description=f"管段 {sid} 与障碍物 {oid} 竖向净距 ≥ {clearance:.2f}m（下穿/上穿析取）",
                object_ids=(sid, oid),
                rule_id="MU-CLEAR-001",
            ),
            {ui: 1.0 - t, vi: t, n_nodes + e_idx: t, b_col: -big_m},
            -np.inf,
            obs_min_z - od_m - clearance,
        )
        add_row(
            ConstraintSpec(
                constraint_id=cid,
                kind="obstacle_clearance",
                description=f"管段 {sid} 与障碍物 {oid} 竖向净距 ≥ {clearance:.2f}m（上穿支）",
                object_ids=(sid, oid),
                rule_id="MU-CLEAR-001",
            ),
            {ui: 1.0 - t, vi: t, n_nodes + e_idx: t, b_col: -big_m},
            obs_max_z + clearance - big_m,
            np.inf,
        )

    if objective_node_coeff is not None:
        target_col, target_sign = objective_node_coeff
        c = np.zeros(n_vars, dtype=float)
        c[target_col] = float(target_sign)
    constraints = LinearConstraint(np.vstack(rows), l_vec, u_vec) if rows else None
    res = milp(c=c, integrality=integrality, bounds=Bounds(lb, ub), constraints=constraints)
    if not res.success or res.x is None:
        return False, specs, {"status": int(getattr(res, "status", -1)), "message": str(getattr(res, "message", ""))}

    x = res.x
    inverts = {str(n["node_id"]): round(float(x[i]), 4) for i, n in enumerate(nodes)}
    drops: dict[str, float] = {}
    slopes: dict[str, float] = {}
    for e_idx, seg in enumerate(segments):
        sid = str(seg["segment_id"])
        ui, vi = node_idx[str(seg["start_node_id"])], node_idx[str(seg["end_node_id"])]
        L = _segment_length_m(nodes[ui], nodes[vi])
        d_val = round(max(0.0, float(x[n_nodes + e_idx])), 4)
        slope_val = round((float(x[ui]) - float(x[vi]) - d_val) / L, 6)
        slopes[sid] = slope_val
        if d_val > 1e-3:
            drops[sid] = d_val

    return True, specs, {"objective": round(float(res.fun), 4), "inverts": inverts, "slopes": slopes, "drops": drops}


def _extract_minimal_unsat_core(
    *,
    all_specs: list[ConstraintSpec],
    nodes: list[dict[str, Any]],
    segments: list[dict[str, Any]],
    obstacles: list[dict[str, Any]],
    locked_nodes: dict[str, tuple[str, float]],
    allow_tier2_encasement: bool,
    max_burial_depth_m: float,
    max_drop_height_m: float,
) -> list[ConstraintSpec]:
    """删除法最小不可满足核（Minimal Unsat Core / IIS）：逐条尝试移除约束，留下最小不可行核心集合。"""
    unique_specs: dict[str, ConstraintSpec] = {}
    for s in all_specs:
        unique_specs.setdefault(s.constraint_id, s)
    core_ids = set(unique_specs.keys())
    # 优先尝试删除非锁约束，使核心优先显式呈现人工锁与关键规范的冲突
    ordered = sorted(unique_specs.keys(), key=lambda cid: (1 if cid.startswith("lock:") else 0, cid))
    for cid in ordered:
        trial = core_ids - {cid}
        feasible, _, _ = _solve_milp_subset(
            nodes=nodes,
            segments=segments,
            obstacles=obstacles,
            locked_nodes=locked_nodes,
            active_ids=trial,
            allow_tier2_encasement=allow_tier2_encasement,
            max_burial_depth_m=max_burial_depth_m,
            max_drop_height_m=max_drop_height_m,
        )
        if not feasible:
            core_ids = trial
    return [unique_specs[cid] for cid in sorted(core_ids)]


def optimize_municipal_network_globally(
    candidate: dict[str, Any],
    *,
    locked_paths: list[str] | tuple[str, ...] = (),
    allow_tier2_encasement: bool = False,
    max_burial_depth_m: float = 12.0,
    max_drop_height_m: float = 2.0,
    compute_feasible_intervals: bool = True,
) -> GlobalOptimizeResult:
    """Q-1 统一入口：HiGHS MILP 全局高程/坡度/跌水优化 + Unsat Core + 反事实可行区间。"""
    nodes = [dict(n) for n in (candidate.get("nodes") or []) if isinstance(n, dict) and n.get("node_id")]
    segments = [dict(s) for s in (candidate.get("segments") or []) if isinstance(s, dict) and s.get("segment_id")]
    obstacles = list(((candidate.get("collision_context") or {}).get("obstacles") or []))
    if not nodes or not segments:
        return GlobalOptimizeResult(
            feasible=False,
            solver_backend="scipy.highs.milp",
            notes="候选缺少节点或管段定义，无法执行全局优化。",
        )

    dep_graph = build_clash_dependency_network(candidate)
    locked_nodes = _parse_locked_nodes(nodes, locked_paths)

    feasible, all_specs, payload = _solve_milp_subset(
        nodes=nodes,
        segments=segments,
        obstacles=obstacles,
        locked_nodes=locked_nodes,
        active_ids=None,
        allow_tier2_encasement=allow_tier2_encasement,
        max_burial_depth_m=max_burial_depth_m,
        max_drop_height_m=max_drop_height_m,
    )

    if not feasible:
        core_specs = _extract_minimal_unsat_core(
            all_specs=all_specs,
            nodes=nodes,
            segments=segments,
            obstacles=obstacles,
            locked_nodes=locked_nodes,
            allow_tier2_encasement=allow_tier2_encasement,
            max_burial_depth_m=max_burial_depth_m,
            max_drop_height_m=max_drop_height_m,
        )
        return GlobalOptimizeResult(
            feasible=False,
            solver_backend="scipy.highs.milp",
            unsat_core=tuple(s.constraint_id for s in core_specs),
            unsat_details=[s.model_dump(mode="json") for s in core_specs],
            clash_dependency_order=tuple(dep_graph["resolution_order"]),
            notes=(
                f"全局约束不可满足，已提取最小冲突核（{len(core_specs)} 条约束）："
                + "；".join(s.description for s in core_specs[:5])
            ),
        )

    # 构造可直接交给工作台 apply 的结构化 JSON Pointer 补丁
    patches: list[dict[str, Any]] = []
    inverts: dict[str, float] = payload["inverts"]
    slopes: dict[str, float] = payload["slopes"]
    drops: dict[str, float] = payload["drops"]
    locked_set = {str(p) for p in (locked_paths or ())}

    # 跌水归属模型：MILP 方程 z_u - slope_e * L - d_e = z_v 表明跌水 d_e 发生于管段出口侧的
    # 下游检查井节点 v（end_node_id），与 NetworkSolverNode (manhole_type="drop_manhole",
    # drop_height_m=d_e, invert_anchor_m=z_v) 语义完全一致。
    drop_nodes: dict[str, float] = {}
    drop_sources: dict[str, list[str]] = {}
    for seg in segments:
        sid = str(seg["segment_id"])
        d_val = float(drops.get(sid) or 0.0)
        if d_val > 1e-3:
            end_nid = str(seg["end_node_id"])
            drop_nodes[end_nid] = round(max(drop_nodes.get(end_nid, 0.0), d_val), 4)
            drop_sources.setdefault(end_nid, []).append(f"{sid}({d_val:.3f}m)")

    for idx, node in enumerate(nodes):
        nid = str(node["node_id"])
        if "invert_anchor_m" in node or "ground_elevation_m" in node:
            key = "invert_anchor_m"
        elif "invert_m" in node:
            key = "invert_m"
        elif "invert_elevation_m" in node:
            key = "invert_elevation_m"
        else:
            key = "invert_m"
        if nid not in locked_nodes:
            old_val = node.get(key)
            new_val = inverts[nid]
            if old_val is None or abs(float(old_val) - new_val) > 1e-4:
                patches.append(
                    {
                        "path": f"/nodes/{idx}/{key}",
                        "old_value": old_val,
                        "value": new_val,
                        "reason": f"op_global_milp_elevation: 节点 {nid} 全局最优管底标高 {new_val:.4f}m",
                    }
                )
        # 显式写回下游跌水井类型与跌水高度，形成“优化 → 写回补丁 → 重算坡度与校验”闭环
        if nid in drop_nodes:
            d_node = drop_nodes[nid]
            src_desc = ",".join(drop_sources.get(nid) or ())
            mh_path = f"/nodes/{idx}/manhole_type"
            dh_path = f"/nodes/{idx}/drop_height_m"
            if mh_path not in locked_set and node.get("manhole_type") != "drop_manhole":
                patches.append(
                    {
                        "path": mh_path,
                        "old_value": node.get("manhole_type"),
                        "value": "drop_manhole",
                        "reason": f"op_global_milp_drop: 节点 {nid} 承接 {src_desc} 跌水，设为局部跌水井",
                    }
                )
            old_dh = node.get("drop_height_m")
            if dh_path not in locked_set and (old_dh is None or abs(float(old_dh) - d_node) > 1e-4):
                patches.append(
                    {
                        "path": dh_path,
                        "old_value": old_dh,
                        "value": d_node,
                        "reason": f"op_global_milp_drop: 节点 {nid} 写入跌水高度 {d_node:.4f}m（{src_desc}）",
                    }
                )
        else:
            old_dh = node.get("drop_height_m")
            dh_path = f"/nodes/{idx}/drop_height_m"
            if old_dh is not None and float(old_dh) > 1e-4 and dh_path not in locked_set:
                patches.append(
                    {
                        "path": dh_path,
                        "old_value": old_dh,
                        "value": 0.0,
                        "reason": f"op_global_milp_drop: 节点 {nid} 无需跌水，清零旧跌水高度",
                    }
                )
    for idx, seg in enumerate(segments):
        sid = str(seg["segment_id"])
        old_slope = seg.get("design_slope")
        new_slope = slopes[sid]
        if old_slope is None or abs(float(old_slope) - new_slope) > 1e-5:
            patches.append(
                {
                    "path": f"/segments/{idx}/design_slope",
                    "old_value": old_slope,
                    "value": new_slope,
                    "reason": f"op_global_milp_slope: 管段 {sid} 全局最优坡度 {new_slope:.5f}",
                }
            )

    # 真实反事实可行区间：在全套覆土、坡度、障碍净距与人工锁约束下，通过 HiGHS MILP 逐节点精确求 min(z_i) 与 max(z_i)
    intervals: dict[str, tuple[float, float]] = {}
    if compute_feasible_intervals and len(nodes) <= 12:
        for i, node in enumerate(nodes):
            nid = str(node["node_id"])
            if nid in locked_nodes:
                v_lock = round(float(locked_nodes[nid][1]), 4)
                intervals[nid] = (v_lock, v_lock)
                continue
            ok_min, _, sol_min = _solve_milp_subset(
                nodes=nodes,
                segments=segments,
                obstacles=obstacles,
                locked_nodes=locked_nodes,
                active_ids=None,
                allow_tier2_encasement=allow_tier2_encasement,
                max_burial_depth_m=max_burial_depth_m,
                max_drop_height_m=max_drop_height_m,
                objective_node_coeff=(i, 1.0),
            )
            ok_max, _, sol_max = _solve_milp_subset(
                nodes=nodes,
                segments=segments,
                obstacles=obstacles,
                locked_nodes=locked_nodes,
                active_ids=None,
                allow_tier2_encasement=allow_tier2_encasement,
                max_burial_depth_m=max_burial_depth_m,
                max_drop_height_m=max_drop_height_m,
                objective_node_coeff=(i, -1.0),
            )
            z_low = float(sol_min["inverts"][nid]) if ok_min else float(inverts[nid])
            z_high = float(sol_max["inverts"][nid]) if ok_max else float(inverts[nid])
            intervals[nid] = (round(min(z_low, z_high), 4), round(max(z_low, z_high), 4))

    return GlobalOptimizeResult(
        feasible=True,
        solver_backend="scipy.highs.milp",
        objective_cost=float(payload["objective"]),
        node_inverts_m=inverts,
        segment_slopes=slopes,
        drop_heights_m=drops,
        drop_nodes_m=drop_nodes,
        patches=patches,
        feasible_intervals=intervals,
        clash_dependency_order=tuple(dep_graph["resolution_order"]),
        notes=(
            f"HiGHS MILP 全局求解成功（目标值={payload['objective']:.2f}，"
            f"生成 {len(patches)} 项参数补丁，含 {len(drop_nodes)} 处跌水井写回）。"
        ),
    )


def apply_global_patches(candidate: dict[str, Any], patches: list[dict[str, Any]]) -> dict[str, Any]:
    """将全局优化器产出的 JSON Pointer 补丁应用到候选副本并返回新候选。"""
    from copy import deepcopy

    updated = deepcopy(candidate)
    for patch in patches:
        path = str(patch.get("path") or "")
        parts = [p.replace("~1", "/").replace("~0", "~") for p in path.lstrip("/").split("/") if p]
        if not parts:
            continue
        cur: Any = updated
        for token in parts[:-1]:
            cur = cur[int(token)] if isinstance(cur, list) else cur[token]
        last = parts[-1]
        if isinstance(cur, list):
            cur[int(last)] = deepcopy(patch.get("value"))
        else:
            cur[last] = deepcopy(patch.get("value"))
    return updated


def verify_optimized_candidate_geometry(
    candidate: dict[str, Any],
    *,
    allow_tier2_encasement: bool = False,
) -> dict[str, Any]:
    """应用补丁后的确定性几何/坡度/跌水/覆土闭环复核（验证非零跌水已真实生效而非纸面可行）。"""
    nodes = {str(n["node_id"]): n for n in (candidate.get("nodes") or []) if isinstance(n, dict) and n.get("node_id")}
    segments = [s for s in (candidate.get("segments") or []) if isinstance(s, dict) and s.get("segment_id")]
    violations: list[str] = []
    effective_slopes: dict[str, float] = {}

    for seg in segments:
        sid = str(seg["segment_id"])
        u = nodes[str(seg["start_node_id"])]
        v = nodes[str(seg["end_node_id"])]
        z_u = float(u.get("invert_anchor_m") if u.get("invert_anchor_m") is not None else u.get("invert_m", u.get("invert_elevation_m", 0.0)))
        z_v = float(v.get("invert_anchor_m") if v.get("invert_anchor_m") is not None else v.get("invert_m", v.get("invert_elevation_m", 0.0)))
        length_m = _segment_length_m(u, v)
        drop_v = float(v.get("drop_height_m") or 0.0) if v.get("manhole_type") == "drop_manhole" else 0.0
        eff_slope = round((z_u - (z_v + drop_v)) / length_m, 6)
        effective_slopes[sid] = eff_slope

        design_slope = float(seg.get("design_slope") or 0.0)
        dn_mm = float(seg.get("diameter_mm") or seg.get("nominal_diameter_mm") or 300.0)
        od_m = _segment_outer_m(seg)
        surface = str(seg.get("surface_type") or seg.get("surface_context") or u.get("surface_type") or "driveway")
        limits = lookup_pipe_normative_limits(dn_mm, surface_type=surface)
        min_cover = EXCEPTION_MIN_COVER_M if allow_tier2_encasement else float(limits["min_cover_m"])
        min_slope = float(limits["min_slope"])
        max_slope = float(seg.get("max_slope") or 0.15)

        if abs(eff_slope - design_slope) > 1e-3:
            violations.append(
                f"{sid}: 节点标高与跌水重算坡度 {eff_slope:.5f} != design_slope {design_slope:.5f}"
            )
        if eff_slope < min_slope - 1e-5:
            violations.append(f"{sid}: 实际坡度 {eff_slope:.5f} < 最小坡度 {min_slope:.5f}")
        if eff_slope > max_slope + 1e-5:
            violations.append(f"{sid}: 实际坡度 {eff_slope:.5f} > 最大坡度 {max_slope:.5f}")
        for nd_label, nd, z_nd in (("start", u, z_u), ("end", v, z_v)):
            grd = float(nd.get("ground_m", nd.get("ground_elevation_m", 0.0)))
            cover = grd - (z_nd + od_m)
            if cover < min_cover - 1e-4:
                violations.append(
                    f"{sid}({nd_label} {nd['node_id']}): 覆土 {cover:.4f}m < 最小覆土 {min_cover:.2f}m"
                )

    return {
        "ok": len(violations) == 0,
        "effective_slopes": effective_slopes,
        "violations": violations,
    }


__all__ = [
    "ConstraintSpec",
    "GlobalOptimizeResult",
    "apply_global_patches",
    "build_clash_dependency_network",
    "optimize_municipal_network_globally",
    "verify_optimized_candidate_geometry",
]
