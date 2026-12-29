"""Q-2 视觉精度升级：冲突点 2D 正交剖面图渲染 + CADCodeVerify 封闭式视觉验证问答协议。

核心思想（吸收 CADCodeVerify ICLR 2025 & IterCAD 2026）：
1. 把 VLM 易犯错的 3D 透视深度判断，降维为冲突中点处的 **2D 正交局部剖面图**（含管壁内外圆、
   障碍物剖面矩形、虚线规范最小净距包络区与精确 mm 标尺）；
2. 根据当前候选的违规项、跌水井、绕行段和人工需求，确定性生成 5~8 个**封闭式视觉核验问题**
   （每题强制输出 PASS / FAIL / UNKNOWN + 区域证据），再送入跨模态一致性交叉门裁决。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from openbimagent.harness.gates import GateReceipt, evaluate_cross_modal_agreement_gate
from openbimagent.utility.network_solver import MIN_OBSTACLE_CLEARANCE_M


class VisualVerificationQuestion(BaseModel):
    model_config = ConfigDict(frozen=True)

    question_id: str
    category: Literal["clearance", "cover", "drop_manhole", "detour", "geometry_continuity", "requirement"]
    question: str
    target_objects: tuple[str, ...] = ()
    expected_view: Literal["cross_section_2d", "longitudinal_profile", "nbv_clash_normal", "plan"] = "cross_section_2d"
    normative_rule_id: str | None = None


class VisualVerificationAnswer(BaseModel):
    model_config = ConfigDict(frozen=True)

    question_id: str
    verdict: Literal["PASS", "FAIL", "UNKNOWN"]
    evidence: str = Field(min_length=1, max_length=500)
    confidence: float = Field(default=0.8, ge=0.0, le=1.0)


def generate_verification_questions(
    candidate: dict[str, Any],
    validation: dict[str, Any] | None = None,
    *,
    requirement_brief: str | None = None,
    max_questions: int = 8,
) -> list[VisualVerificationQuestion]:
    """CADCodeVerify 风格：由当前工程状态和规范违规确定性生成封闭式视觉核验清单。"""
    questions: list[VisualVerificationQuestion] = []
    nodes = [n for n in (candidate.get("nodes") or []) if isinstance(n, dict)]
    segments = [s for s in (candidate.get("segments") or []) if isinstance(s, dict)]
    obstacles = list(((candidate.get("collision_context") or {}).get("obstacles") or []))

    # 1. 针对当前失败/未知的规范项生成必检问题
    for idx, issue in enumerate((validation or {}).get("issues") or []):
        if not isinstance(issue, dict):
            continue
        status = str(issue.get("status") or "").lower()
        if status not in {"fail", "unknown"}:
            continue
        rule_id = str(issue.get("rule_id") or "")
        objs = tuple(str(o) for o in (issue.get("object_ids") or []) if o)
        check = str(issue.get("check_name") or rule_id)
        if "clear" in check.lower() or "clash" in check.lower() or "obstacle" in check.lower():
            questions.append(
                VisualVerificationQuestion(
                    question_id=f"vq-clash-{idx + 1}",
                    category="clearance",
                    question=(
                        f"在对象 {', '.join(objs) or '目标管段'} 的 2D 正交剖面与公垂线 NBV 视图中，"
                        "管道外壁与障碍物之间是否清晰保留规范净距红线外空间，且无任何穿透或贴壁接触？"
                    ),
                    target_objects=objs,
                    expected_view="cross_section_2d",
                    normative_rule_id=rule_id or "MU-CLEAR-001",
                )
            )
        elif "cover" in check.lower() or "elev" in rule_id.lower():
            questions.append(
                VisualVerificationQuestion(
                    question_id=f"vq-cover-{idx + 1}",
                    category="cover",
                    question=(
                        f"在纵断面视图中，{', '.join(objs) or '目标管段'} 管顶标高线是否全程位于地面线下方满足最小覆土厚度？"
                    ),
                    target_objects=objs,
                    expected_view="longitudinal_profile",
                    normative_rule_id=rule_id or "MU-ELEV-001",
                )
            )

    # 2. 障碍物净距常规核验
    if obstacles and not any(q.category == "clearance" for q in questions):
        obs_ids = tuple(str(o.get("obstacle_id") or "obs") for o in obstacles[:3] if isinstance(o, dict))
        questions.append(
            VisualVerificationQuestion(
                question_id="vq-obstacle-clearance",
                category="clearance",
                question=f"在 2D 冲突正交剖面图中，管道外轮廓与障碍物 {', '.join(obs_ids)} 是否无穿模且留足规范净距？",
                target_objects=obs_ids,
                expected_view="cross_section_2d",
                normative_rule_id="MU-CLEAR-001",
            )
        )

    # 3. 跌水井落差核验
    drop_nodes = [str(n.get("node_id")) for n in nodes if n.get("manhole_type") == "drop_manhole"]
    if drop_nodes:
        questions.append(
            VisualVerificationQuestion(
                question_id="vq-drop-manhole",
                category="drop_manhole",
                question=f"在纵断面图中，跌水井 {', '.join(drop_nodes)} 的上下游管底高差是否清晰衔接且无倒坡？",
                target_objects=tuple(drop_nodes),
                expected_view="longitudinal_profile",
                normative_rule_id="MU-DRAIN-004",
            )
        )

    # 4. 折线绕行平面连通性核验
    detour_nodes = [str(n.get("node_id")) for n in nodes if str(n.get("node_id", "")).endswith(("-det-1", "-det-2"))]
    if detour_nodes:
        questions.append(
            VisualVerificationQuestion(
                question_id="vq-detour-plan",
                category="detour",
                question=f"在平面图中，绕行井对 {', '.join(detour_nodes)} 是否完整绕开障碍物投影且无自相交或悬空端头？",
                target_objects=tuple(detour_nodes),
                expected_view="plan",
            )
        )

    # 5. 基础几何连续性与重力流向必检
    questions.append(
        VisualVerificationQuestion(
            question_id="vq-gravity-continuity",
            category="geometry_continuity",
            question="在纵断面与平面视图中，全部管段是否按水流方向连续向下倾斜，检查井无断接、错位或倒坡？",
            target_objects=tuple(str(s.get("segment_id")) for s in segments[:4] if s.get("segment_id")),
            expected_view="longitudinal_profile",
            normative_rule_id="MU-DRAIN-004",
        )
    )
    if requirement_brief:
        questions.append(
            VisualVerificationQuestion(
                question_id="vq-requirement-alignment",
                category="requirement",
                question=f"当前多视角几何是否满足用户需求摘要中的关键约束（{requirement_brief[:120]}）且无明显施工不合理处？",
                expected_view="nbv_clash_normal",
            )
        )

    return questions[: max(1, int(max_questions))]


def render_clash_cross_section_2d(
    candidate: dict[str, Any],
    output_path: Path,
    *,
    segment_id: str | None = None,
    obstacle_id: str | None = None,
    min_clearance_m: float = MIN_OBSTACLE_CLEARANCE_M,
) -> dict[str, Any]:
    """Q-2 在冲突中点切出确定性 2D 正交局部剖面图（PNG），附带毫米标尺与规范净距虚线框。"""
    import matplotlib

    matplotlib.use("Agg")
    import matplotlib.patches as patches
    import matplotlib.pyplot as plt

    nodes = {str(n["node_id"]): n for n in (candidate.get("nodes") or []) if isinstance(n, dict) and n.get("node_id")}
    segments = [s for s in (candidate.get("segments") or []) if isinstance(s, dict) and s.get("segment_id")]
    if not segments:
        raise ValueError("候选缺少管段，无法渲染 2D 冲突剖面图")

    seg = next((s for s in segments if str(s["segment_id"]) == segment_id), segments[0])
    u = nodes.get(str(seg.get("start_node_id") or ""))
    v = nodes.get(str(seg.get("end_node_id") or ""))
    if not u or not v:
        raise ValueError("管段起止节点缺失，无法渲染 2D 冲突剖面图")

    od_m = float(seg.get("outer_diameter_mm") or seg.get("diameter_mm") or 300.0) / 1000.0
    id_m = float(seg.get("inner_diameter_mm") or seg.get("diameter_mm") or 300.0) / 1000.0
    z_u = float(u.get("invert_m", u.get("invert_elevation_m", -1.5)))
    z_v = float(v.get("invert_m", v.get("invert_elevation_m", -1.6)))
    ground_z = (float(u.get("ground_m", 0.0)) + float(v.get("ground_m", 0.0))) / 2.0
    pipe_center_z = (z_u + z_v) / 2.0 + id_m / 2.0
    pipe_outer_r = od_m / 2.0
    pipe_inner_r = id_m / 2.0

    obstacles = [o for o in (((candidate.get("collision_context") or {}).get("obstacles") or [])) if isinstance(o, dict)]
    obs = next((o for o in obstacles if str(o.get("obstacle_id")) == obstacle_id), obstacles[0] if obstacles else None)

    fig, ax = plt.subplots(figsize=(6.4, 5.2), dpi=150)
    ax.set_aspect("equal")
    ax.grid(True, linestyle=":", alpha=0.35)

    # 地面线
    ax.axhline(ground_z, color="#78716c", linewidth=1.6, linestyle="-", label=f"Ground ({ground_z:.2f}m)")
    # 管壁外圆 + 内圆（空心环）
    outer_circle = patches.Circle((0.0, pipe_center_z), pipe_outer_r, facecolor="#38bdf8", edgecolor="#0284c7", linewidth=1.8, alpha=0.85, label=f"Pipe {seg['segment_id']} (OD={int(od_m * 1000)}mm)")
    inner_circle = patches.Circle((0.0, pipe_center_z), pipe_inner_r, facecolor="#ffffff", edgecolor="#0369a1", linewidth=1.0)
    clearance_ring = patches.Circle((0.0, pipe_center_z), pipe_outer_r + min_clearance_m, fill=False, edgecolor="#ef4444", linewidth=1.2, linestyle="--", label=f"Normative Clearance (+{int(min_clearance_m * 1000)}mm)")
    ax.add_patch(outer_circle)
    ax.add_patch(inner_circle)
    ax.add_patch(clearance_ring)

    measured_clearance_m: float | None = None
    obs_label = "none"
    if obs is not None:
        obs_label = str(obs.get("obstacle_id") or "obstacle")
        if obs.get("kind") == "aabb" and isinstance(obs.get("min_corner"), dict) and isinstance(obs.get("max_corner"), dict):
            lo, hi = obs["min_corner"], obs["max_corner"]
            w = max(0.3, min(3.0, abs(float(hi["x_m"]) - float(lo["x_m"]))))
            h = max(0.2, abs(float(hi["z_m"]) - float(lo["z_m"])))
            oz_min, oz_max = float(lo["z_m"]), float(hi["z_m"])
            rect = patches.Rectangle((-w / 2.0, oz_min), w, h, facecolor="#f97316", edgecolor="#c2410c", alpha=0.45, linewidth=1.5, label=f"Obstacle {obs_label}")
            ax.add_patch(rect)
            # 竖向净距计算（管顶到障碍底 或 障碍顶到管底）
            pipe_top = pipe_center_z + pipe_outer_r
            pipe_bot = pipe_center_z - pipe_outer_r
            if pipe_top <= oz_min:
                measured_clearance_m = oz_min - pipe_top
                ax.annotate("", xy=(0.0, oz_min), xytext=(0.0, pipe_top), arrowprops={"arrowstyle": "<->", "color": "#dc2626", "lw": 1.6})
                ax.text(0.08, (oz_min + pipe_top) / 2.0, f"{measured_clearance_m * 1000:.0f} mm", color="#dc2626", fontsize=9, fontweight="bold")
            elif pipe_bot >= oz_max:
                measured_clearance_m = pipe_bot - oz_max
                ax.annotate("", xy=(0.0, pipe_bot), xytext=(0.0, oz_max), arrowprops={"arrowstyle": "<->", "color": "#dc2626", "lw": 1.6})
                ax.text(0.08, (pipe_bot + oz_max) / 2.0, f"{measured_clearance_m * 1000:.0f} mm", color="#dc2626", fontsize=9, fontweight="bold")
            else:
                measured_clearance_m = -min(pipe_top - oz_min, oz_max - pipe_bot)
                ax.text(0.08, pipe_center_z, f"CLASH ({measured_clearance_m * 1000:.0f} mm)", color="#b91c1c", fontsize=9, fontweight="bold")

    cover_m = ground_z - (pipe_center_z + pipe_outer_r)
    ax.annotate("", xy=(-pipe_outer_r - 0.35, ground_z), xytext=(-pipe_outer_r - 0.35, pipe_center_z + pipe_outer_r), arrowprops={"arrowstyle": "<->", "color": "#0f766e", "lw": 1.4})
    ax.text(-pipe_outer_r - 0.30, (ground_z + pipe_center_z + pipe_outer_r) / 2.0, f"Cover {cover_m:.2f}m", color="#0f766e", fontsize=8.5)

    z_low = min(pipe_center_z - pipe_outer_r - 0.8, ground_z - 3.0)
    z_high = max(ground_z + 0.5, pipe_center_z + pipe_outer_r + 1.0)
    ax.set_xlim(-2.0, 2.0)
    ax.set_ylim(z_low, z_high)
    ax.set_xlabel("Cross-Section Offset (m)")
    ax.set_ylabel("Elevation Z (m)")
    ax.set_title(f"2D Orthogonal Cross-Section · {seg['segment_id']} vs {obs_label}")
    ax.legend(loc="lower right", fontsize=7.5, framealpha=0.9)

    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    fig.tight_layout()
    fig.savefig(output_path, dpi=150)
    plt.close(fig)

    return {
        "view_id": "cross_section_2d",
        "path": str(output_path),
        "segment_id": str(seg["segment_id"]),
        "obstacle_id": obs_label,
        "cover_depth_m": round(cover_m, 4),
        "measured_clearance_m": round(measured_clearance_m, 4) if measured_clearance_m is not None else None,
        "required_clearance_m": min_clearance_m,
        "clearance_ok": (measured_clearance_m >= min_clearance_m) if measured_clearance_m is not None else True,
    }


def evaluate_visual_qa_report(
    validation: dict[str, Any] | None,
    answers: list[VisualVerificationAnswer | dict[str, Any]],
    *,
    expected_questions: list[VisualVerificationQuestion | dict[str, Any]] | None = None,
    min_confidence: float = 0.5,
    candidate_sha256: str | None = None,
    requirement_revision: int | None = None,
) -> tuple[bool, dict[str, Any], GateReceipt]:
    """聚合封闭式视觉问答结果并送入跨模态一致性交叉门（P0-1 + P0-3 + 跨模态门，严禁空答案假通过）。

    强制校核：
    1. 答案列表为空 → 立即 fail-closed 阻断（status="unknown", verdict=BLOCK）；
    2. 提供 expected_questions 时校验 100% 题目覆盖率，缺题按 UNKNOWN 阻断；
    3. 答案证据为空/过短（<4 字符）或置信度低于 min_confidence → 降级 UNKNOWN 阻断。
    """
    from openbimagent.harness.gates import GateVerdict

    parsed = [
        a if isinstance(a, VisualVerificationAnswer) else VisualVerificationAnswer.model_validate(a)
        for a in (answers or [])
    ]
    expected_ids: list[str] = []
    for q in expected_questions or []:
        qid = q.question_id if isinstance(q, VisualVerificationQuestion) else str(q.get("question_id") or "")
        if qid:
            expected_ids.append(qid)

    if not parsed:
        visual_report = {
            "status": "unknown",
            "verification_qa": [],
            "coverage": 0.0,
            "missing_question_ids": expected_ids,
            "issues": [
                {
                    "question_id": "vq-empty",
                    "status": "unknown",
                    "severity": "error",
                    "detail": "视觉核验问答答案列表为空，按 fail-closed 禁止通过。",
                }
            ],
        }
        receipt = GateReceipt(
            gate_id="visual_qa_coverage",
            stage="vision",
            verdict=GateVerdict.BLOCK,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason="视觉核验问答答案列表为空，禁止空答案假通过（fail-closed）。",
            metadata={"answer_count": 0, "expected_count": len(expected_ids), "coverage": 0.0},
        )
        return False, visual_report, receipt

    answered_ids = {a.question_id for a in parsed}
    missing_ids = [qid for qid in expected_ids if qid not in answered_ids]
    coverage = (
        round((len(expected_ids) - len(missing_ids)) / len(expected_ids), 4)
        if expected_ids
        else 1.0
    )

    issues: list[dict[str, Any]] = []
    effective_qa: list[dict[str, Any]] = []
    has_fail = False
    has_unknown = bool(missing_ids)

    for a in parsed:
        ev_text = a.evidence.strip()
        verdict = a.verdict
        low_evidence = len(ev_text) < 4
        low_conf = float(a.confidence) < float(min_confidence)
        if verdict == "PASS" and (low_evidence or low_conf):
            verdict = "UNKNOWN"
            reason_parts = []
            if low_evidence:
                reason_parts.append("证据内容过短")
            if low_conf:
                reason_parts.append(f"置信度 {a.confidence:.2f} < {min_confidence:.2f}")
            issues.append(
                {
                    "question_id": a.question_id,
                    "status": "unknown",
                    "severity": "error",
                    "detail": f"问题 {a.question_id} 降级为 UNKNOWN（{'、'.join(reason_parts)}）：{ev_text}",
                }
            )
            has_unknown = True
        elif verdict == "FAIL":
            has_fail = True
            issues.append(
                {"question_id": a.question_id, "status": "fail", "severity": "error", "detail": ev_text}
            )
        elif verdict == "UNKNOWN":
            has_unknown = True
            issues.append(
                {"question_id": a.question_id, "status": "unknown", "severity": "error", "detail": ev_text}
            )
        effective_qa.append({**a.model_dump(mode="json"), "verdict": verdict})

    for qid in missing_ids:
        issues.append(
            {
                "question_id": qid,
                "status": "unknown",
                "severity": "error",
                "detail": f"缺少必检视觉核验问题 {qid} 的答案，按 fail-closed 判 UNKNOWN。",
            }
        )

    status = "fail" if has_fail else ("unknown" if has_unknown else "pass")
    visual_report = {
        "status": status,
        "verification_qa": effective_qa,
        "coverage": coverage,
        "missing_question_ids": missing_ids,
        "issues": issues,
    }
    ok, receipt = evaluate_cross_modal_agreement_gate(
        validation,
        visual_report,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        require_visual=True,
    )
    return ok, visual_report, receipt


__all__ = [
    "VisualVerificationAnswer",
    "VisualVerificationQuestion",
    "evaluate_visual_qa_report",
    "generate_verification_questions",
    "render_clash_cross_section_2d",
]
