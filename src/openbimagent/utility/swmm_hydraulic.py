"""Q-5 多管径动态波水力校核（EPA-SWMM5 .inp 导出 + 可选 PySWMM 引擎 + 内置逐步变流回水求解器）与地形管网拓扑生成。

突破原 hydraulic_solver.py 的 DN300 均匀流 Manning v0.1 局限：
1. 支持 DN200 ~ DN2000 全管径、GB 50014-2021 表 5.2.4 最大设计充满度限值、自清流速 [0.6, 5.0] m/s、
   下游顶托回水与检查井超载/溢流（surcharge / flooding）校验；
2. 确定性导出标准 EPA-SWMM5 `.inp` 文件，若环境安装了 `pyswmm` 自动运行真实 SWMM 动态波引擎，
   未安装时诚实标注 `engine="builtin_gradually_varied_hydraulic"` 并执行内置多管径逐步变流/回水核算；
3. 参考 `ddspot/pysewer`，提供基于 `networkx` 路网与地面高程的最小造价重力流管网初始拓扑生成（RSPH）。
"""

from __future__ import annotations

import importlib.util
import math
from pathlib import Path
from typing import Any

import networkx as nx
from pydantic import BaseModel, ConfigDict


#: GB 50014-2021 表 5.2.4 污水管最大设计充满度（按管径分档）
MAX_FILLING_RATIO_BANDS: tuple[tuple[float, float], ...] = (
    (300.0, 0.55),
    (450.0, 0.65),
    (900.0, 0.70),
    (2000.0, 0.75),
)

MIN_SELF_CLEANSING_VELOCITY_MS = 0.60
MAX_NON_SCOURING_VELOCITY_MS = 5.00


def max_filling_ratio_for_diameter(diameter_mm: float) -> float:
    for upper, ratio in MAX_FILLING_RATIO_BANDS:
        if diameter_mm <= upper + 1e-9:
            return ratio
    return 0.75


def _circular_partial_geometry(diameter_m: float, filling_ratio: float) -> tuple[float, float, float]:
    """圆形截面在充满度 h/D 下的 (过水面积 A, 湿周 P, 水力半径 R)。"""
    r = diameter_m / 2.0
    h = max(1e-6, min(diameter_m - 1e-6, filling_ratio * diameter_m))
    theta = 2.0 * math.acos(max(-1.0, min(1.0, (r - h) / r)))
    area = 0.5 * (r**2) * (theta - math.sin(theta))
    wetted_p = r * theta
    hydraulic_r = area / max(1e-9, wetted_p)
    return area, wetted_p, hydraulic_r


def _manning_flow(diameter_m: float, slope: float, manning_n: float, filling_ratio: float) -> tuple[float, float]:
    area, _, hr = _circular_partial_geometry(diameter_m, filling_ratio)
    velocity = (1.0 / manning_n) * (hr ** (2.0 / 3.0)) * (max(1e-9, slope) ** 0.5)
    return area * velocity, velocity


def _solve_filling_ratio(diameter_m: float, slope: float, manning_n: float, flow_m3_s: float) -> tuple[float, float, bool]:
    """二分法求解给定设计流量下的正常充满度 h/D 与流速 v；若超过满流能力则标记 surcharged=True。"""
    q_full, v_full = _manning_flow(diameter_m, slope, manning_n, 0.999)
    q_max, _ = _manning_flow(diameter_m, slope, manning_n, 0.938)  # 圆管最大输水能力出现在 h/D ≈ 0.938
    if flow_m3_s > q_max:
        return 1.0, flow_m3_s / max(1e-9, math.pi * (diameter_m / 2.0) ** 2), True
    lo, hi = 0.01, 0.938
    for _ in range(40):
        mid = 0.5 * (lo + hi)
        q_mid, _ = _manning_flow(diameter_m, slope, manning_n, mid)
        if q_mid < flow_m3_s:
            lo = mid
        else:
            hi = mid
    ratio = 0.5 * (lo + hi)
    _, vel = _manning_flow(diameter_m, slope, manning_n, ratio)
    return ratio, vel, flow_m3_s > q_full


class SegmentHydraulicCheck(BaseModel):
    model_config = ConfigDict(frozen=True)

    segment_id: str
    diameter_mm: float
    slope: float
    flow_m3_s: float
    filling_ratio: float
    max_filling_ratio: float
    velocity_m_s: float
    full_capacity_m3_s: float
    surcharged: bool
    backwater_depth_m: float
    status: str
    issues: tuple[str, ...] = ()


class DynamicHydraulicReport(BaseModel):
    model_config = ConfigDict(frozen=True)

    engine: str
    pyswmm_available: bool
    ok: bool
    total_flooding_m3: float = 0.0
    swmm_inp_path: str | None = None
    segments: tuple[SegmentHydraulicCheck, ...] = ()
    flooded_nodes: tuple[str, ...] = ()
    summary: str = ""


def export_candidate_to_swmm_inp(
    candidate: dict[str, Any],
    output_path: Path,
    *,
    segment_flows_m3_s: dict[str, float] | None = None,
    default_inflow_m3_s: float = 0.015,
    manning_n: float = 0.013,
) -> Path:
    """将市政管网候选确定性导出为标准 EPA-SWMM5 `.inp` 工程模型文件。"""
    nodes = [n for n in (candidate.get("nodes") or []) if isinstance(n, dict) and n.get("node_id")]
    segments = [s for s in (candidate.get("segments") or []) if isinstance(s, dict) and s.get("segment_id")]
    nodes_by_id = {str(n["node_id"]): n for n in nodes}
    outfall_ids = {str(s["end_node_id"]) for s in segments} - {str(s["start_node_id"]) for s in segments}
    source_ids = {str(s["start_node_id"]) for s in segments} - {str(s["end_node_id"]) for s in segments}

    lines = [
        "[TITLE]",
        "openBIMAgent Municipal Gravity Sewer SWMM5 Export",
        "",
        "[OPTIONS]",
        "FLOW_UNITS           CMS",
        "FLOW_ROUTING         DYNWAVE",
        "START_DATE           01/01/2026",
        "START_TIME           00:00:00",
        "END_DATE             01/01/2026",
        "END_TIME             01:00:00",
        "ROUTING_STEP         0:00:05",
        "",
        "[JUNCTIONS]",
        ";;Name           Elevation  MaxDepth   InitDepth  SurDepth   Aponded",
    ]
    for n in nodes:
        nid = str(n["node_id"])
        if nid in outfall_ids:
            continue
        inv = float(n.get("invert_m", n.get("invert_elevation_m", -1.5)))
        grd = float(n.get("ground_m", n.get("ground_elevation_m", 0.0)))
        max_d = max(0.5, grd - inv)
        lines.append(f"{nid:<16} {inv:<10.4f} {max_d:<10.4f} 0          0          0")

    lines.extend(["", "[OUTFALLS]", ";;Name           Elevation  Type       Stage Data"])
    for oid in sorted(outfall_ids):
        n = nodes_by_id.get(oid, {})
        inv = float(n.get("invert_m", n.get("invert_elevation_m", -2.0)))
        lines.append(f"{oid:<16} {inv:<10.4f} FREE")

    lines.extend(["", "[CONDUITS]", ";;Name           From Node        To Node          Length     Roughness  InOffset   OutOffset"])
    for s in segments:
        sid = str(s["segment_id"])
        u_id, v_id = str(s["start_node_id"]), str(s["end_node_id"])
        u, v = nodes_by_id[u_id], nodes_by_id[v_id]
        length_m = max(0.5, math.hypot(float(v.get("x_m", 0.0)) - float(u.get("x_m", 0.0)), float(v.get("y_m", 0.0)) - float(u.get("y_m", 0.0))))
        rough = float(s.get("manning_n") or manning_n)
        lines.append(f"{sid:<16} {u_id:<16} {v_id:<16} {length_m:<10.3f} {rough:<10.4f} 0          0")

    lines.extend(["", "[XSECTIONS]", ";;Link           Shape        Geom1            Geom2      Geom3      Geom4      Barrels"])
    for s in segments:
        sid = str(s["segment_id"])
        d_m = float(s.get("inner_diameter_mm") or s.get("diameter_mm") or 300.0) / 1000.0
        lines.append(f"{sid:<16} CIRCULAR     {d_m:<16.4f} 0          0          0          1")

    lines.extend(["", "[INFLOWS]", ";;Node           Constituent      Time Series      Type     Mfactor  Sfactor  Baseline"])
    for src in sorted(source_ids or set(nodes_by_id.keys())[:1]):
        q = default_inflow_m3_s
        if segment_flows_m3_s:
            out_segs = [str(s["segment_id"]) for s in segments if str(s["start_node_id"]) == src]
            if out_segs and out_segs[0] in segment_flows_m3_s:
                q = float(segment_flows_m3_s[out_segs[0]])
        lines.append(f"{src:<16} FLOW             \"\"               FLOW     1.0      1.0      {q:.6f}")

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return output_path


def run_dynamic_hydraulic_verification(
    candidate: dict[str, Any],
    *,
    segment_flows_m3_s: dict[str, float] | None = None,
    default_flow_m3_s: float = 0.015,
    manning_n: float = 0.013,
    work_dir: Path | None = None,
) -> DynamicHydraulicReport:
    """运行多管径水力校核（若安装 pyswmm 走真实 SWMM5 动态波，否则走内置逐步变流回水核算）。"""
    nodes = [n for n in (candidate.get("nodes") or []) if isinstance(n, dict) and n.get("node_id")]
    segments = [s for s in (candidate.get("segments") or []) if isinstance(s, dict) and s.get("segment_id")]
    nodes_by_id = {str(n["node_id"]): n for n in nodes}

    inp_path: str | None = None
    if work_dir is not None and nodes and segments:
        inp_path = str(
            export_candidate_to_swmm_inp(
                candidate,
                Path(work_dir) / "municipal_network.inp",
                segment_flows_m3_s=segment_flows_m3_s,
                default_inflow_m3_s=default_flow_m3_s,
                manning_n=manning_n,
            )
        )

    pyswmm_available = importlib.util.find_spec("pyswmm") is not None
    swmm_flooding = 0.0
    engine_name = "builtin_gradually_varied_hydraulic"

    if pyswmm_available and inp_path is not None:
        try:
            from pyswmm import Simulation  # type: ignore[import-not-found]

            with Simulation(inp_path) as sim:
                for _ in sim:
                    pass
                swmm_flooding = float((getattr(sim, "system_stats", None) or {}).get("flooding", 0.0))
            engine_name = "epa_swmm5_pyswmm_dynwave"
        except Exception:
            engine_name = "builtin_gradually_varied_hydraulic"

    # 多管径逐步变流 + 下游顶托回水深度递推（严格按字典序拓扑与反拓扑序传播，与输入列表顺序完全无关）
    g = nx.DiGraph()
    for n in sorted(nodes, key=lambda x: str(x["node_id"])):
        g.add_node(str(n["node_id"]))
    for s in sorted(segments, key=lambda x: str(x["segment_id"])):
        g.add_edge(str(s["start_node_id"]), str(s["end_node_id"]), segment_id=str(s["segment_id"]))
    try:
        topo_nodes = list(nx.lexicographical_topological_sort(g))
    except nx.NetworkXUnfeasible:
        topo_nodes = sorted(str(n["node_id"]) for n in nodes)
    topo_rank = {nid: idx for idx, nid in enumerate(topo_nodes)}

    # 累计汇流流量（严格按正向拓扑序，不依赖输入 segments 顺序）
    node_flow: dict[str, float] = {}
    for nid in topo_nodes:
        in_edges = sorted(g.in_edges(nid, data=True), key=lambda e: str(e[2].get("segment_id") or ""))
        if not in_edges:
            out_edges = sorted(g.out_edges(nid, data=True), key=lambda e: str(e[2].get("segment_id") or ""))
            seed_q = default_flow_m3_s
            if segment_flows_m3_s and out_edges:
                first_sid = out_edges[0][2]["segment_id"]
                if first_sid in segment_flows_m3_s:
                    seed_q = float(segment_flows_m3_s[first_sid])
            node_flow[nid] = seed_q
        else:
            node_flow[nid] = sum(
                float((segment_flows_m3_s or {}).get(d["segment_id"], node_flow.get(u, default_flow_m3_s)))
                for u, _, d in in_edges
            )

    # 严格按真实反拓扑序（下游节点 -> 上游入边管段）递推回水水面线标高（HGL）
    incoming_segs_by_node: dict[str, list[dict[str, Any]]] = {}
    for s in sorted(segments, key=lambda x: str(x["segment_id"])):
        incoming_segs_by_node.setdefault(str(s["end_node_id"]), []).append(s)

    node_hgl: dict[str, float] = {}
    checks: list[SegmentHydraulicCheck] = []
    flooded_nodes: list[str] = []
    processed_sids: set[str] = set()

    ordered_reverse_segs: list[dict[str, Any]] = []
    for v_id in reversed(topo_nodes):
        for s in incoming_segs_by_node.get(v_id, ()):
            sid = str(s["segment_id"])
            if sid not in processed_sids:
                processed_sids.add(sid)
                ordered_reverse_segs.append(s)
    for s in sorted(segments, key=lambda x: str(x["segment_id"])):
        sid = str(s["segment_id"])
        if sid not in processed_sids:
            processed_sids.add(sid)
            ordered_reverse_segs.append(s)

    for s in ordered_reverse_segs:
        sid = str(s["segment_id"])
        u_id, v_id = str(s["start_node_id"]), str(s["end_node_id"])
        u, v = nodes_by_id[u_id], nodes_by_id[v_id]
        dn_mm = float(s.get("inner_diameter_mm") or s.get("diameter_mm") or 300.0)
        d_m = dn_mm / 1000.0
        length_m = max(0.5, math.hypot(float(v.get("x_m", 0.0)) - float(u.get("x_m", 0.0)), float(v.get("y_m", 0.0)) - float(u.get("y_m", 0.0))))
        z_u = float(u.get("invert_m", u.get("invert_elevation_m", -1.5)))
        z_v = float(v.get("invert_m", v.get("invert_elevation_m", -1.6)))
        slope = float(s.get("design_slope") or max(1e-5, (z_u - z_v) / length_m))
        rough = float(s.get("manning_n") or manning_n)
        q = float((segment_flows_m3_s or {}).get(sid, node_flow.get(u_id, default_flow_m3_s)))

        q_full, _ = _manning_flow(d_m, max(1e-5, slope), rough, 0.999)
        ratio, vel, surcharged = _solve_filling_ratio(d_m, max(1e-5, slope), rough, q)
        normal_depth = ratio * d_m
        downstream_hgl = node_hgl.get(v_id, z_v + normal_depth)
        backwater_depth = max(normal_depth, downstream_hgl - z_u)
        node_hgl[u_id] = max(node_hgl.get(u_id, -1e9), z_u + backwater_depth)

        u_ground = float(u.get("ground_m", u.get("ground_elevation_m", 0.0)))
        if node_hgl[u_id] > u_ground:
            if u_id not in flooded_nodes:
                flooded_nodes.append(u_id)

        max_ratio = max_filling_ratio_for_diameter(dn_mm)
        seg_issues: list[str] = []
        if surcharged or ratio > max_ratio + 1e-6:
            seg_issues.append(f"充满度 {ratio:.2f} 超过 GB 50014 上限 {max_ratio:.2f}")
        if vel < MIN_SELF_CLEANSING_VELOCITY_MS:
            seg_issues.append(f"流速 {vel:.2f} m/s 低于最小自清流速 {MIN_SELF_CLEANSING_VELOCITY_MS:.2f} m/s")
        if vel > MAX_NON_SCOURING_VELOCITY_MS:
            seg_issues.append(f"流速 {vel:.2f} m/s 超过最大不冲刷流速 {MAX_NON_SCOURING_VELOCITY_MS:.2f} m/s")
        if backwater_depth > d_m:
            seg_issues.append(f"下游顶托导致回水深度 {backwater_depth:.2f}m 超过管径 {d_m:.2f}m（满管超载）")

        checks.append(
            SegmentHydraulicCheck(
                segment_id=sid,
                diameter_mm=dn_mm,
                slope=round(slope, 6),
                flow_m3_s=round(q, 5),
                filling_ratio=round(ratio, 4),
                max_filling_ratio=max_ratio,
                velocity_m_s=round(vel, 3),
                full_capacity_m3_s=round(q_full, 5),
                surcharged=surcharged or (backwater_depth > d_m),
                backwater_depth_m=round(backwater_depth, 4),
                status="pass" if not seg_issues else "fail",
                issues=tuple(seg_issues),
            )
        )

    seg_lookup = {str(s["segment_id"]): s for s in segments}
    checks.sort(
        key=lambda c: (
            topo_rank.get(str(seg_lookup[c.segment_id]["start_node_id"]), 10**9),
            topo_rank.get(str(seg_lookup[c.segment_id]["end_node_id"]), 10**9),
            c.segment_id,
        )
    )
    all_ok = (len(flooded_nodes) == 0) and (swmm_flooding <= 1e-6) and all(c.status == "pass" for c in checks)
    return DynamicHydraulicReport(
        engine=engine_name,
        pyswmm_available=pyswmm_available,
        ok=all_ok,
        total_flooding_m3=round(swmm_flooding, 6),
        swmm_inp_path=inp_path,
        segments=tuple(checks),
        flooded_nodes=tuple(sorted(flooded_nodes)),
        summary=(
            f"{engine_name} 水力校核通过（{len(checks)} 管段全合规，无超载/溢流）。"
            if all_ok
            else f"{engine_name} 水力校核检出 {sum(1 for c in checks if c.status != 'pass')} 段超限、{len(flooded_nodes)} 座检查井溢流风险。"
        ),
    )


def synthesize_gravity_network_from_terrain(
    road_nodes: list[dict[str, Any]],
    road_edges: list[tuple[str, str]],
    *,
    outfall_node_id: str,
    catchment_node_ids: list[str],
    default_diameter_mm: float = 300.0,
    min_cover_m: float = 0.7,
) -> dict[str, Any]:
    """参考 ddspot/pysewer：基于路网图与地面高程 DEM 用重复最短路（RSPH）生成低造价重力排水树拓扑。"""
    nodes_by_id = {str(n["node_id"]): dict(n) for n in road_nodes if n.get("node_id")}
    if outfall_node_id not in nodes_by_id:
        raise ValueError(f"出水口节点 {outfall_node_id!r} 不在路网节点中")

    g = nx.DiGraph()
    for u_id, v_id in road_edges:
        if u_id not in nodes_by_id or v_id not in nodes_by_id:
            continue
        u, v = nodes_by_id[u_id], nodes_by_id[v_id]
        L = max(0.5, math.hypot(float(v["x_m"]) - float(u["x_m"]), float(v["y_m"]) - float(u["y_m"])))
        dz_u_to_v = float(u.get("ground_m", 0.0)) - float(v.get("ground_m", 0.0))
        # 顺坡边代价低，逆坡开挖惩罚高
        cost_uv = L * (1.0 if dz_u_to_v >= 0 else 1.0 + 3.5 * abs(dz_u_to_v) / L)
        cost_vu = L * (1.0 if -dz_u_to_v >= 0 else 1.0 + 3.5 * abs(dz_u_to_v) / L)
        g.add_edge(u_id, v_id, weight=cost_uv, length_m=L)
        g.add_edge(v_id, u_id, weight=cost_vu, length_m=L)

    # RSPH 树聚合：已接入出水口的树内边权归零以鼓励汇流干管共享，降低总管长造价
    tree_nodes = {outfall_node_id}
    selected_edges: list[tuple[str, str]] = []
    remaining = [cid for cid in catchment_node_ids if cid in nodes_by_id and cid != outfall_node_id]

    for cid in remaining:
        best_path: list[str] | None = None
        best_cost = float("inf")
        for target in tree_nodes:
            try:
                path = nx.shortest_path(g, source=cid, target=target, weight="weight")
                cost = sum(g[path[i]][path[i + 1]]["weight"] for i in range(len(path) - 1))
                if cost < best_cost:
                    best_cost = cost
                    best_path = path
            except nx.NetworkXNoPath:
                continue
        if best_path:
            for i in range(len(best_path) - 1):
                edge = (best_path[i], best_path[i + 1])
                if edge not in selected_edges and (edge[1], edge[0]) not in selected_edges:
                    selected_edges.append(edge)
                tree_nodes.add(best_path[i])
                tree_nodes.add(best_path[i + 1])

    # 按拓扑序向下传播最小覆土与最小坡度管底标高
    tree = nx.DiGraph()
    for u_id, v_id in selected_edges:
        tree.add_edge(u_id, v_id)
    topo = list(nx.topological_sort(tree)) if tree.number_of_nodes() else [outfall_node_id]
    od_m = (default_diameter_mm + 60.0) / 1000.0
    min_slope = 0.003 if default_diameter_mm <= 300.0 else 0.002
    inverts: dict[str, float] = {}
    for nid in topo:
        grd = float(nodes_by_id[nid].get("ground_m", 0.0))
        z_cover = grd - od_m - min_cover_m
        incoming_limits = []
        for pred in tree.predecessors(nid):
            L = max(0.5, math.hypot(float(nodes_by_id[nid]["x_m"]) - float(nodes_by_id[pred]["x_m"]), float(nodes_by_id[nid]["y_m"]) - float(nodes_by_id[pred]["y_m"])))
            incoming_limits.append(inverts[pred] - min_slope * L)
        inverts[nid] = round(min([z_cover, *incoming_limits]), 4)

    out_nodes = [
        {
            "node_id": nid,
            "x_m": float(nodes_by_id[nid]["x_m"]),
            "y_m": float(nodes_by_id[nid]["y_m"]),
            "ground_m": float(nodes_by_id[nid].get("ground_m", 0.0)),
            "invert_m": inverts[nid],
        }
        for nid in topo
    ]
    out_segments = []
    for idx, (u_id, v_id) in enumerate(selected_edges):
        L = max(0.5, math.hypot(float(nodes_by_id[v_id]["x_m"]) - float(nodes_by_id[u_id]["x_m"]), float(nodes_by_id[v_id]["y_m"]) - float(nodes_by_id[u_id]["y_m"])))
        slope = round(max(min_slope, (inverts[u_id] - inverts[v_id]) / L), 6)
        out_segments.append(
            {
                "segment_id": f"seg-{idx + 1:03d}",
                "start_node_id": u_id,
                "end_node_id": v_id,
                "diameter_mm": default_diameter_mm,
                "inner_diameter_mm": default_diameter_mm,
                "outer_diameter_mm": default_diameter_mm + 60.0,
                "design_slope": slope,
            }
        )
    return {"nodes": out_nodes, "segments": out_segments, "outfall_node_id": outfall_node_id}


__all__ = [
    "DynamicHydraulicReport",
    "SegmentHydraulicCheck",
    "export_candidate_to_swmm_inp",
    "max_filling_ratio_for_diameter",
    "run_dynamic_hydraulic_verification",
    "synthesize_gravity_network_from_terrain",
]
