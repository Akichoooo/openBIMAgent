"""Phase 4 建模精度与生成质量测试（Q-1 全局 MILP + Unsat Core / Q-2 2D 剖面+问答 / Q-4 完整 IFC4X3+IfcTester / Q-5 SWMM 水力+地形拓扑 / Trace 聚类）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import ifcopenshell
import pytest

from openbimagent.benchmark.trace_taxonomy import classify_trace_failure, distill_minimal_regression_fixture
from openbimagent.deliver.ifc_fittings import build_full_municipal_ifc4x3, validate_ids_with_ifctester
from openbimagent.harness.gates import GateVerdict
from openbimagent.utility.global_optimizer import (
    apply_global_patches,
    build_clash_dependency_network,
    optimize_municipal_network_globally,
    verify_optimized_candidate_geometry,
)
from openbimagent.utility.swmm_hydraulic import (
    export_candidate_to_swmm_inp,
    run_dynamic_hydraulic_verification,
    synthesize_gravity_network_from_terrain,
)
from openbimagent.vision.municipal_qa import (
    evaluate_visual_qa_report,
    generate_verification_questions,
    render_clash_cross_section_2d,
)


def _network_with_obstacle() -> dict[str, Any]:
    return {
        "nodes": [
            {"node_id": "J1", "x_m": 0.0, "y_m": 0.0, "ground_m": 0.0, "invert_m": -1.0},
            {"node_id": "J2", "x_m": 30.0, "y_m": 0.0, "ground_m": 0.0, "invert_m": -1.1},
            {"node_id": "J3", "x_m": 30.0, "y_m": 30.0, "ground_m": 0.0, "invert_m": -1.2},
        ],
        "segments": [
            {
                "segment_id": "S1",
                "start_node_id": "J1",
                "end_node_id": "J2",
                "diameter_mm": 300.0,
                "inner_diameter_mm": 300.0,
                "outer_diameter_mm": 360.0,
                "design_slope": 0.002,
            },
            {
                "segment_id": "S2",
                "start_node_id": "J2",
                "end_node_id": "J3",
                "diameter_mm": 400.0,
                "inner_diameter_mm": 400.0,
                "outer_diameter_mm": 460.0,
                "design_slope": 0.002,
            },
        ],
        "collision_context": {
            "obstacles": [
                {
                    "obstacle_id": "OBS-BOX-1",
                    "kind": "aabb",
                    "min_corner": {"x_m": 12.0, "y_m": -1.0, "z_m": -1.6},
                    "max_corner": {"x_m": 18.0, "y_m": 1.0, "z_m": -1.0},
                }
            ]
        },
    }


def test_q1_q3_global_milp_optimizer_unsat_core_and_clash_graph() -> None:
    cand = _network_with_obstacle()
    dep = build_clash_dependency_network(cand)
    assert dep["resolution_order"][0] == "S1"

    # 可行求解：自动下穿障碍物并满足覆土与坡度
    opt = optimize_municipal_network_globally(cand)
    assert opt.feasible is True
    assert opt.node_inverts_m["J1"] <= -1.06
    assert opt.segment_slopes["S1"] >= 0.003 - 1e-5
    # DN400 在 constraints.yaml MU-DRAIN-012 下的最小设计坡度为 0.0015
    assert opt.segment_slopes["S2"] >= 0.0015 - 1e-5
    assert len(opt.patches) >= 1
    # 反例回归：反事实可行区间必须由真实 MILP 求解，J1 上界严格 ≤ ground - od - min_cover (-1.06m)，绝不是经验值 -0.70m
    j1_lo, j1_hi = opt.feasible_intervals["J1"]
    assert j1_lo <= opt.node_inverts_m["J1"] <= j1_hi
    assert j1_hi <= -1.06 + 1e-4, f"J1 可行上界 {j1_hi} 违反覆土约束 (-1.06m)"

    # 人工锁造成不可满足（把 J1 锁在地面上方 -0.2m，违反车行道最小覆土 0.7m）→ 提取最小 Unsat Core
    impossible = _network_with_obstacle()
    impossible["nodes"][0]["invert_m"] = -0.2
    unsat = optimize_municipal_network_globally(impossible, locked_paths=["/nodes/0/invert_m"])
    assert unsat.feasible is False
    assert any(cid.startswith("lock:") for cid in unsat.unsat_core)
    assert any(cid.startswith("cover:") for cid in unsat.unsat_core)


def test_audit_blocker_4_nonzero_drop_manhole_writeback_closed_loop() -> None:
    """阻断项 4：非零跌水优化必须将跌水高度与跌水井类型写回下游节点，且应用补丁→重算几何→校验闭环通过。"""
    # 独立反例复现：L=10m，J1=-1.5m 与 J2=-3.5m 均被锁定（高差 2.0m），max_slope=0.15
    # 无跌水时坡度 0.20 违规；MILP 必须求出 drop=0.5m、design_slope=0.15 并写回 J2 跌水井补丁
    cand = {
        "nodes": [
            {"node_id": "J1", "x_m": 0.0, "y_m": 0.0, "ground_m": 0.0, "invert_m": -1.5},
            {"node_id": "J2", "x_m": 10.0, "y_m": 0.0, "ground_m": 0.0, "invert_m": -3.5},
        ],
        "segments": [
            {
                "segment_id": "S1",
                "start_node_id": "J1",
                "end_node_id": "J2",
                "diameter_mm": 300.0,
                "inner_diameter_mm": 300.0,
                "outer_diameter_mm": 360.0,
                "design_slope": 0.20,
                "max_slope": 0.15,
            }
        ],
    }
    opt = optimize_municipal_network_globally(cand, locked_paths=["/nodes/0/invert_m", "/nodes/1/invert_m"])
    assert opt.feasible is True
    assert opt.drop_heights_m["S1"] == pytest.approx(0.5, abs=1e-3)
    assert opt.drop_nodes_m["J2"] == pytest.approx(0.5, abs=1e-3)
    assert opt.segment_slopes["S1"] == pytest.approx(0.15, abs=1e-4)

    patch_paths = {p["path"]: p["value"] for p in opt.patches}
    assert patch_paths["/nodes/1/manhole_type"] == "drop_manhole"
    assert patch_paths["/nodes/1/drop_height_m"] == pytest.approx(0.5, abs=1e-3)
    assert patch_paths["/segments/0/design_slope"] == pytest.approx(0.15, abs=1e-4)

    # 闭环验收：应用补丁 → 按节点标高+跌水重算几何 → 实际坡度为 0.15（不再是 0.20）且零违规
    patched = apply_global_patches(cand, opt.patches)
    assert patched["nodes"][1]["manhole_type"] == "drop_manhole"
    assert patched["nodes"][1]["drop_height_m"] == pytest.approx(0.5, abs=1e-3)
    recheck = verify_optimized_candidate_geometry(patched)
    assert recheck["ok"] is True, f"闭环复核失败: {recheck['violations']}"
    assert recheck["effective_slopes"]["S1"] == pytest.approx(0.15, abs=1e-4)

    # 标准 NetworkGravitySolverInput（invert_anchor_m）全链路确定性求解闭环验证
    from openbimagent.utility.network_solver import solve_network_gravity_utility

    canonical_cand = {
        "protocol_version": "0.1",
        "request_id": "drop-closed-loop-1",
        "source_ir_sha256": "a" * 64,
        "coordinate_reference": {"crs_id": "LOCAL-ENG", "origin": {"x_m": 0.0, "y_m": 0.0, "z_m": 0.0}},
        "system_id": "sewage-drop",
        "system_name": "Drop Manhole Closed Loop",
        "nodes": [
            {
                "node_id": "J1",
                "node_type": "inlet",
                "x_m": 0.0,
                "y_m": 0.0,
                "ground_elevation_m": 0.0,
                "invert_anchor_m": -1.5,
            },
            {
                "node_id": "J2",
                "node_type": "outlet",
                "x_m": 10.0,
                "y_m": 0.0,
                "ground_elevation_m": 0.0,
                "invert_anchor_m": -3.5,
            },
        ],
        "segments": [
            {
                "segment_id": "S1",
                "start_node_id": "J1",
                "end_node_id": "J2",
                "diameter_mm": 300.0,
                "inner_diameter_mm": 300.0,
                "outer_diameter_mm": 360.0,
                "design_slope": 0.20,
                "surface_context": "driveway",
            }
        ],
    }
    opt_can = optimize_municipal_network_globally(
        canonical_cand, locked_paths=["/nodes/0/invert_anchor_m", "/nodes/1/invert_anchor_m"]
    )
    assert opt_can.feasible is True
    patched_can = apply_global_patches(canonical_cand, opt_can.patches)
    solved = solve_network_gravity_utility(patched_can)
    assert solved.compiled_ir is not None
    assert patched_can["nodes"][1]["manhole_type"] == "drop_manhole"
    assert patched_can["nodes"][1]["drop_height_m"] == pytest.approx(0.5, abs=1e-3)
    seg_ir = solved.compiled_ir.segments[0]
    assert seg_ir.slope == pytest.approx(0.15, abs=1e-4)
    # 管段末端管底 -3.0m，下游检查井 J2 出流管底 -3.5m，真实几何跌水 0.5m
    p0, p1 = seg_ir.centerline
    assert (p0.z_m - p1.z_m) / 10.0 == pytest.approx(0.15, abs=1e-4)


def test_q2_2d_cross_section_and_closed_form_visual_qa(tmp_path: Path) -> None:
    cand = _network_with_obstacle()
    png_path = tmp_path / "clash_section.png"
    meta = render_clash_cross_section_2d(cand, png_path, segment_id="S1", obstacle_id="OBS-BOX-1")
    assert png_path.is_file() and png_path.stat().st_size > 1000
    assert meta["view_id"] == "cross_section_2d"
    assert meta["measured_clearance_m"] is not None

    questions = generate_verification_questions(
        cand,
        {"executable": False, "issues": [{"rule_id": "MU-CLEAR-001", "status": "fail", "object_ids": ["S1"]}]},
        requirement_brief="污水管避开箱涵 OBS-BOX-1",
    )
    assert len(questions) >= 2

    # 反例回归：空答案列表与缺题覆盖必须 fail-closed（BLOCK/UNKNOWN），绝不假通过
    ok_empty, rep_empty, rec_empty = evaluate_visual_qa_report({"executable": True, "issues": []}, [])
    assert ok_empty is False and rep_empty["status"] == "unknown" and rec_empty.verdict is GateVerdict.BLOCK

    ok_partial, rep_partial, _ = evaluate_visual_qa_report(
        {"executable": True, "issues": []},
        [{"question_id": questions[0].question_id, "verdict": "PASS", "evidence": "2D 剖面净距清晰达标", "confidence": 0.9}],
        expected_questions=questions,
    )
    assert ok_partial is False and rep_partial["coverage"] < 1.0

    # 跨模态交叉门：确定性 PASS 但视觉问答 FAIL → REVIEW_REQUIRED
    ok, _rep, receipt = evaluate_visual_qa_report(
        {"executable": True, "issues": []},
        [{"question_id": questions[0].question_id, "verdict": "FAIL", "evidence": "2D剖面存在净距不足"}],
    )
    assert ok is False and receipt.verdict is GateVerdict.REVIEW_REQUIRED


def test_q4_full_ifc4x3_manholes_fittings_and_ifctester(tmp_path: Path) -> None:
    cand = _network_with_obstacle()
    ifc_path = tmp_path / "full_network.ifc"
    res = build_full_municipal_ifc4x3(cand, ifc_path)
    assert ifc_path.is_file()
    assert res["schema_valid"] is True
    assert res["all_solids_verified"] is True
    assert len(res["manholes"]) == 3
    assert len(res["pipes"]) == 2
    assert len(res["fittings"]) == 1  # J2 处 DN300 -> DN400 异径管件 TRANSITION
    assert res["pipe_to_fitting_connections"] == 2  # S1→FIT 与 FIT→S2 形成直接管段↔管件端口流路
    assert res["fitting_port_connections"] == 2
    assert res["port_connections"] == 5  # J1↔S1, S1↔FIT, FIT↔S2, S2↔J3, FIT↔J2(井室)

    # 独立读回 IFC 图遍历：验证存在真实直接流路 IfcPipeSegment(S1) ↔ IfcPipeFitting(FIT-J2-TRANSITION) ↔ IfcPipeSegment(S2)
    reopened = ifcopenshell.open(str(ifc_path))
    port_owner: dict[int, tuple[str, str]] = {}
    for rel in reopened.by_type("IfcRelNests"):
        owner = rel.RelatingObject
        for child in rel.RelatedObjects or ():
            if child.is_a("IfcDistributionPort"):
                port_owner[child.id()] = (owner.is_a(), str(owner.Name))
    direct_edges: set[tuple[tuple[str, str], tuple[str, str]]] = set()
    for conn in reopened.by_type("IfcRelConnectsPorts"):
        a = port_owner.get(conn.RelatingPort.id())
        b = port_owner.get(conn.RelatedPort.id())
        if a and b:
            direct_edges.add((a, b))
            direct_edges.add((b, a))
    assert (("IfcPipeSegment", "S1"), ("IfcPipeFitting", "FIT-J2-TRANSITION")) in direct_edges
    assert (("IfcPipeFitting", "FIT-J2-TRANSITION"), ("IfcPipeSegment", "S2")) in direct_edges

    # 反例回归：空壳 <ids/> 必须判定不通过（严禁假通过）
    empty_ids = tmp_path / "empty.ids"
    empty_ids.write_text("<ids/>", encoding="utf-8")
    empty_res = validate_ids_with_ifctester(ifc_path, empty_ids)
    assert empty_res["passed"] is False

    # 真实 IDS 1.0 XML 规范校验：实体与属性集均匹配时通过，缺失要求属性时失败
    valid_ids = tmp_path / "municipal_valid.ids"
    valid_ids.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<ids xmlns="http://standards.buildingsmart.org/IDS">
  <specifications>
    <specification name="Manhole Solid Geometry">
      <applicability>
        <entity><name><simpleValue>IFCDISTRIBUTIONCHAMBERELEMENT</simpleValue></name></entity>
      </applicability>
      <requirements>
        <property>
          <propertySet><simpleValue>Pset_OpenBIMAgentManhole</simpleValue></propertySet>
          <baseName><simpleValue>GeometryRepresentation</simpleValue></baseName>
          <value><simpleValue>solid_hollow_chamber</simpleValue></value>
        </property>
      </requirements>
    </specification>
  </specifications>
</ids>""",
        encoding="utf-8",
    )
    ids_res = validate_ids_with_ifctester(ifc_path, valid_ids)
    assert ids_res["validator_engine"] in {"ifctester_official", "builtin_ids_1_0_subset"}
    assert ids_res["passed"] is True

    bad_ids = tmp_path / "municipal_fail.ids"
    bad_ids.write_text(
        valid_ids.read_text(encoding="utf-8").replace("solid_hollow_chamber", "nonexistent_value"),
        encoding="utf-8",
    )
    assert validate_ids_with_ifctester(ifc_path, bad_ids)["passed"] is False


def test_q5_swmm_hydraulic_and_terrain_topology(tmp_path: Path) -> None:
    cand = _network_with_obstacle()
    # 设一个合规纵坡与合理流量
    cand["nodes"][0]["invert_m"] = -1.5
    cand["nodes"][1]["invert_m"] = -1.75
    cand["nodes"][2]["invert_m"] = -2.0
    cand["segments"][0]["design_slope"] = 0.008
    cand["segments"][1]["design_slope"] = 0.008

    inp = export_candidate_to_swmm_inp(cand, tmp_path / "net.inp")
    assert inp.is_file() and "[CONDUITS]" in inp.read_text(encoding="utf-8")

    report = run_dynamic_hydraulic_verification(cand, default_flow_m3_s=0.02, work_dir=tmp_path)
    assert len(report.segments) == 2
    assert report.swmm_inp_path is not None

    # 反例回归：颠倒 segments 输入列表顺序后，反拓扑回水深度与结果必须完全一致（零顺序依赖）
    reversed_cand = {**cand, "segments": list(reversed(cand["segments"]))}
    report_rev = run_dynamic_hydraulic_verification(reversed_cand, default_flow_m3_s=0.02, work_dir=tmp_path)
    by_id_fwd = {s.segment_id: s.backwater_depth_m for s in report.segments}
    by_id_rev = {s.segment_id: s.backwater_depth_m for s in report_rev.segments}
    assert by_id_fwd == by_id_rev, f"回水深度依赖输入列表顺序: {by_id_fwd} != {by_id_rev}"

    # 超大流量触发超载告警
    overload = run_dynamic_hydraulic_verification(cand, default_flow_m3_s=0.8, work_dir=tmp_path)
    assert overload.ok is False

    # 地形路网最小造价重力树生成（参考 pysewer）
    road_nodes = [
        {"node_id": "N1", "x_m": 0.0, "y_m": 0.0, "ground_m": 10.0},
        {"node_id": "N2", "x_m": 30.0, "y_m": 0.0, "ground_m": 9.5},
        {"node_id": "N3", "x_m": 60.0, "y_m": 0.0, "ground_m": 9.0},
        {"node_id": "N4", "x_m": 30.0, "y_m": 30.0, "ground_m": 9.8},
    ]
    topo = synthesize_gravity_network_from_terrain(
        road_nodes,
        [("N1", "N2"), ("N2", "N3"), ("N4", "N2")],
        outfall_node_id="N3",
        catchment_node_ids=["N1", "N4"],
    )
    assert len(topo["segments"]) == 3
    assert len(topo["nodes"]) == 4


def test_trace_taxonomy_and_regression_distillation(tmp_path: Path) -> None:
    events = [
        {"type": "custom", "payload": {"customType": "gate_receipt", "gate_id": "monotonic_rollback_visual", "verdict": "rollback", "metadata": {"vlm_false_negative": True}}},
        {"type": "custom", "payload": {"customType": "gate_receipt", "gate_id": "stop_gate", "verdict": "require_human"}},
    ]
    labels = classify_trace_failure(events)
    assert "vlm_false_negative_or_error" in labels
    assert "budget_or_stagnation_exhausted" in labels
    out = distill_minimal_regression_fixture("s-trace", events, {"candidate": _network_with_obstacle()}, tmp_path / "fix.json")
    assert out.is_file()
