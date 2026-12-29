"""Phase 4 建模精度与生成质量测试（Q-1 全局 MILP + Unsat Core / Q-2 2D 剖面+问答 / Q-4 完整 IFC4X3+IfcTester / Q-5 SWMM 水力+地形拓扑 / Trace 聚类）。"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from openbimagent.benchmark.trace_taxonomy import classify_trace_failure, distill_minimal_regression_fixture
from openbimagent.deliver.ifc_fittings import build_full_municipal_ifc4x3, validate_ids_with_ifctester
from openbimagent.harness.gates import GateVerdict
from openbimagent.utility.global_optimizer import build_clash_dependency_network, optimize_municipal_network_globally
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

    # 人工锁造成不可满足（把 J1 锁在地面上方 -0.2m，违反车行道最小覆土 0.7m）→ 提取最小 Unsat Core
    impossible = _network_with_obstacle()
    impossible["nodes"][0]["invert_m"] = -0.2
    unsat = optimize_municipal_network_globally(impossible, locked_paths=["/nodes/0/invert_m"])
    assert unsat.feasible is False
    assert any(cid.startswith("lock:") for cid in unsat.unsat_core)
    assert any(cid.startswith("cover:") for cid in unsat.unsat_core)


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
    assert res["port_connections"] == 4

    ids_path = tmp_path / "check.ids"
    ids_path.write_text("<ids/>", encoding="utf-8")
    ids_res = validate_ids_with_ifctester(ifc_path, ids_path)
    assert ids_res["validator_engine"] in {"ifctester_official", "builtin_ids_1_0_subset"}
    assert ids_res["passed"] is True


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
