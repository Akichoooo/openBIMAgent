"""openBIMAgent 8 + 5 全链路强门禁体系与统一 GateReceipt 凭证链。

保留并强化全部 8 道既有特色门禁，并在此之上提供 5 道进阶门禁原语：
1. 统一 GateReceipt 凭证链 + 拦截归因统计（Gate Interception Attribution）
2. 反事实引导门禁（ActionableDiagnostic：返回可行区间 / Unsat Core / 阻塞锁）
3. 跨模态一致性交叉门（确定性校核 × VLM Critic 冲突裁决）
4. 需求变更锁兼容性门（compatible / conflicting / orphaned 三态分类）
5. 双级停滞门（Soft Pivot → Hard Escalate）+ 实验防泄漏硬门

所有门禁严格 fail-closed：`bypassable` 恒为 False；FAIL / UNKNOWN / REVIEW_REQUIRED 全部阻断推进。
"""

from __future__ import annotations

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from openbimagent.harness.spec import (
    CandidateEvidenceReceipt,
    RunSpec,
    active_run_context,
    canonical_sha256,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class GateVerdict(StrEnum):
    ALLOW = "allow"
    BLOCK = "block"
    ROLLBACK = "rollback"
    REQUIRE_HUMAN = "require_human"
    REVIEW_REQUIRED = "review_required"


class ActionableDiagnostic(BaseModel):
    """机器可读的反事实引导诊断载荷（替代模糊自然语言报错）。"""

    model_config = ConfigDict(frozen=True)

    error_code: str
    violated_rules: tuple[dict[str, Any], ...] = ()
    blocking_locks: tuple[str, ...] = ()
    actionable_parameters: tuple[str, ...] = ()
    feasible_intervals: dict[str, tuple[float, float]] = Field(default_factory=dict)
    unsat_core: tuple[str, ...] = ()
    suggested_actions: tuple[str, ...] = ()


class GateReceipt(BaseModel):
    """每道门禁的不可变审计凭证（落盘 Session、驱动前端门禁带与论文归因表）。"""

    model_config = ConfigDict(frozen=True)

    receipt_id: str = Field(default_factory=lambda: f"gate-{uuid4().hex[:12]}")
    gate_id: str
    stage: Literal["rules", "solver", "vision", "locks_approval", "delivery", "runtime", "experience"]
    verdict: GateVerdict
    rule_ids: tuple[str, ...] = ()
    candidate_sha256: str | None = None
    requirement_revision: int | None = None
    reason: str
    remediation_hint: str = ""
    actionable_diagnostics: ActionableDiagnostic | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    bypassable: Literal[False] = False
    at: str = Field(default_factory=_utc_now)

    @property
    def passed(self) -> bool:
        return self.verdict is GateVerdict.ALLOW

    def to_event_payload(self) -> dict[str, Any]:
        return {
            "customType": "gate_receipt",
            **self.model_dump(mode="json"),
        }


def _publish_receipt(receipt: GateReceipt) -> GateReceipt:
    ctx = active_run_context()
    if ctx is not None:
        ctx.record_gate_receipt(receipt.model_dump(mode="json"))
    return receipt


def _is_tier2_exempt(issue: dict[str, Any]) -> bool:
    return bool(issue.get("exception_applied") or (issue.get("evidence") or {}).get("exception_applied"))


def blocking_issue_keys(validation: dict[str, Any] | None) -> set[str]:
    """P0-1/P0-2 统一硬阻断口径：FAIL、UNKNOWN、REVIEW_REQUIRED（非 info 且非 Tier-2 特批）全部计入。"""
    if not isinstance(validation, dict):
        return {"validation|missing|()|None"}
    keys: set[str] = set()
    for item in validation.get("issues") or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip().lower()
        severity = str(item.get("severity") or "error").strip().lower()
        if status in {"fail", "unknown", "review_required"} and severity != "info" and not _is_tier2_exempt(item):
            keys.add(
                f"{item.get('rule_id')}|{item.get('check_name')}|{item.get('object_ids')}|{item.get('field_path')}|{status}"
            )
    return keys


def blocking_issue_identities(validation: dict[str, Any] | None) -> dict[str, str]:
    """返回 {rule|check|objects|path -> status}，精确识别 pass→unknown 或 pass→fail 退化。"""
    if not isinstance(validation, dict):
        return {"validation|missing|()|None": "unknown"}
    mapping: dict[str, str] = {}
    for item in validation.get("issues") or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip().lower()
        severity = str(item.get("severity") or "error").strip().lower()
        if status in {"fail", "unknown", "review_required"} and severity != "info" and not _is_tier2_exempt(item):
            ident = f"{item.get('rule_id')}|{item.get('check_name')}|{item.get('object_ids')}|{item.get('field_path')}"
            mapping[ident] = status
    return mapping


def _extract_violated_rule_summaries(validation: dict[str, Any] | None) -> tuple[dict[str, Any], ...]:
    if not isinstance(validation, dict):
        return ()
    out: list[dict[str, Any]] = []
    for item in validation.get("issues") or []:
        if not isinstance(item, dict):
            continue
        status = str(item.get("status") or "").strip().lower()
        severity = str(item.get("severity") or "error").strip().lower()
        if status in {"fail", "unknown", "review_required"} and severity != "info" and not _is_tier2_exempt(item):
            out.append(
                {
                    "rule_id": item.get("rule_id"),
                    "check_name": item.get("check_name"),
                    "status": status,
                    "object_ids": list(item.get("object_ids") or ()),
                    "field_path": item.get("field_path"),
                    "measured_value": item.get("measured_value"),
                    "required_value": item.get("required_value"),
                    "unit": item.get("unit"),
                    "repairable_parameters": list(item.get("repairable_parameters") or ()),
                }
            )
    return tuple(out)


def evaluate_monotonic_rollback_gate(
    before_validation: dict[str, Any] | None,
    after_validation: dict[str, Any] | None,
    *,
    source: Literal["automatic", "visual", "manual", "global_optimizer"] = "automatic",
    candidate_sha256: str | None = None,
    requirement_revision: int | None = None,
    locked_paths: tuple[str, ...] = (),
    require_strict_improvement: bool = False,
) -> tuple[bool, GateReceipt]:
    """P0-1 + P0-2 单调防退化回滚门（同时覆盖确定性修复与视觉修复）。

    任何以下情形立即触发 ROLLBACK：
    1. 出现修复前不存在的新阻断项（含 FAIL / UNKNOWN / REVIEW_REQUIRED）；
    2. 阻断总数增加；
    3. 任一原本可判定的检查退化为 UNKNOWN 或 REVIEW_REQUIRED；
    4. 引入新的 obstacle/clash 碰撞；
    5. 原本 executable=True 被改成了 executable=False；
    6. 若 require_strict_improvement=True，阻断总数未严格下降。
    """
    before_map = blocking_issue_identities(before_validation)
    after_map = blocking_issue_identities(after_validation)
    before_ids = set(before_map)
    after_ids = set(after_map)
    new_ids = after_ids - before_ids
    new_unknowns = {ident for ident, st in after_map.items() if st in {"unknown", "review_required"} and before_map.get(ident) not in {"unknown", "review_required"}}
    obstacle_introduced = any("clash" in ident.lower() or "obstacle" in ident.lower() or "clear" in ident.lower() for ident in new_ids)
    before_exec = bool((before_validation or {}).get("executable", False))
    after_exec = bool((after_validation or {}).get("executable", False))
    lost_executable = before_exec and not after_exec

    reasons: list[str] = []
    if lost_executable:
        reasons.append("补丁导致候选从可执行退化为不可执行")
    if len(after_ids) > len(before_ids):
        reasons.append(f"阻断违规项（含 FAIL/UNKNOWN）从 {len(before_ids)} 项增至 {len(after_ids)} 项")
    if new_ids:
        reasons.append(f"引入修改前不存在的新违规码/新阻断项 {sorted(new_ids)[:5]}")
    if new_unknowns:
        reasons.append(f"导致检查项退化为 UNKNOWN/REVIEW_REQUIRED: {sorted(new_unknowns)[:5]}")
    if obstacle_introduced:
        reasons.append("引入新的障碍物/净距碰撞冲突")
    if require_strict_improvement and len(after_ids) >= len(before_ids) and len(before_ids) > 0:
        reasons.append("补丁未减少现有阻断违规项")

    violated = _extract_violated_rule_summaries(after_validation)
    actionable_params = tuple(
        sorted({p for item in violated for p in (item.get("repairable_parameters") or []) if p not in locked_paths})
    )
    rule_ids = tuple(sorted({str(item.get("rule_id")) for item in violated if item.get("rule_id")}))

    if reasons:
        diag = ActionableDiagnostic(
            error_code="MONOTONIC_DEGRADATION_ROLLBACK",
            violated_rules=violated,
            blocking_locks=tuple(locked_paths),
            actionable_parameters=actionable_params,
            suggested_actions=("global_optimize", "sandbox_branch", "request_human_approval")
            if not actionable_params
            else ("global_optimize", "deterministic_repair"),
        )
        receipt = GateReceipt(
            gate_id=f"monotonic_rollback_{source}",
            stage="vision" if source == "visual" else "solver",
            verdict=GateVerdict.ROLLBACK,
            rule_ids=rule_ids,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason="；".join(reasons) + "，已回滚本轮补丁。",
            remediation_hint=(
                "保留最近已接受版本；可尝试全局约束求解（CP-SAT/MILP）、沙箱分叉探索或申请人工解锁冲突参数。"
            ),
            actionable_diagnostics=diag,
            metadata={
                "source": source,
                "before_count": len(before_ids),
                "after_count": len(after_ids),
                "new_blocking": sorted(new_ids),
                "new_unknowns": sorted(new_unknowns),
                "lost_executable": lost_executable,
            },
        )
        return False, _publish_receipt(receipt)

    receipt = GateReceipt(
        gate_id=f"monotonic_rollback_{source}",
        stage="vision" if source == "visual" else "solver",
        verdict=GateVerdict.ALLOW,
        rule_ids=rule_ids,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        reason=f"单调防退化校验通过（阻断项 {len(before_ids)} → {len(after_ids)}，无新增 FAIL/UNKNOWN）。",
        metadata={
            "source": source,
            "before_count": len(before_ids),
            "after_count": len(after_ids),
            "after_executable": after_exec,
        },
    )
    return True, _publish_receipt(receipt)


def _visual_blocking_findings(visual_report: dict[str, Any] | None) -> list[dict[str, Any]]:
    if not isinstance(visual_report, dict):
        return []
    findings: list[dict[str, Any]] = []
    for item in visual_report.get("issues") or []:
        if not isinstance(item, dict):
            continue
        sev = str(item.get("severity") or "").strip().lower()
        status = str(item.get("status") or "").strip().lower()
        if sev in {"error", "critical", "blocking", "high"} or status in {"fail", "unknown", "review_required"}:
            findings.append(item)
    for qa in visual_report.get("verification_qa") or []:
        if not isinstance(qa, dict):
            continue
        ans = str(qa.get("verdict") or qa.get("answer") or "").strip().upper()
        if ans in {"FAIL", "NO", "UNKNOWN", "UNCERTAIN"}:
            findings.append(qa)
    return findings


def _visual_is_hard_fail(visual_report: dict[str, Any] | None) -> tuple[bool, list[dict[str, Any]]]:
    """判定视觉报告是否为明确硬失败（FAIL），普通人工确认必须阻断，只能修复重检或走显式例外豁免。"""
    if not isinstance(visual_report, dict) or not visual_report:
        return False, []
    status = str(visual_report.get("status") or "").strip().lower()
    hard_findings: list[dict[str, Any]] = []
    for item in visual_report.get("issues") or []:
        if not isinstance(item, dict):
            continue
        sev = str(item.get("severity") or "").strip().lower()
        st = str(item.get("status") or "").strip().lower()
        if st in {"fail", "failed", "blocked"} or sev in {"error", "critical", "blocking", "high"}:
            hard_findings.append(item)
    for qa in visual_report.get("verification_qa") or []:
        if not isinstance(qa, dict):
            continue
        ans = str(qa.get("verdict") or qa.get("answer") or "").strip().upper()
        if ans in {"FAIL", "NO"}:
            hard_findings.append(qa)
    return (status in {"fail", "failed", "blocked"} or len(hard_findings) > 0), hard_findings


def _visual_is_explicit_pass(visual_report: dict[str, Any] | None) -> tuple[bool, str]:
    """严格判定视觉报告是否提供了可信、非空且无阻断疑点的通过证据（fail-closed）。"""
    if not isinstance(visual_report, dict) or not visual_report:
        return False, "缺少视觉复核报告"
    if visual_report.get("failure_code"):
        return False, f"视觉检查失败（failure_code={visual_report.get('failure_code')}）"
    status = str(visual_report.get("status") or "").strip().lower()
    if status in {"unavailable", "unknown", "fail", "failed", "blocked", "error", "review_required", ""}:
        return False, f"视觉报告状态不可接受（status={status or 'missing'}）"
    if status not in {"pass", "ok", "passed", "observed"}:
        return False, f"未知视觉状态（status={status}）按 fail-closed 拒绝"
    if "verification_qa" in visual_report:
        qa_list = visual_report.get("verification_qa")
        if not isinstance(qa_list, list) or len(qa_list) == 0:
            return False, "视觉核验问答列表为空，禁止空答案假通过"
    if _visual_blocking_findings(visual_report):
        return False, "视觉报告存在阻断性疑点或未通过问答项"
    patches = [p for p in (visual_report.get("patches") or []) if isinstance(p, dict) and p.get("path")]
    if patches:
        return False, f"视觉报告仍包含 {len(patches)} 项待处理补丁"
    return True, "ok"


def evaluate_cross_modal_agreement_gate(
    validation: dict[str, Any] | None,
    visual_report: dict[str, Any] | None,
    *,
    candidate_sha256: str | None = None,
    requirement_revision: int | None = None,
    require_visual: bool = True,
) -> tuple[bool, GateReceipt]:
    """跨模态一致性交叉门（确定性几何/规范校核 × 视觉 VLM Critic，默认严格 fail-closed）。

    - 确定性=FAIL/非executable 且 视觉=PASS/无补丁 → 判 VLM 漏检（False Negative），硬阻断；
    - 确定性=PASS/executable 且 视觉报告发现阻断性异常或问答 FAIL/UNKNOWN → 降级 REVIEW_REQUIRED；
    - 视觉报告缺失、状态为 unavailable/unknown/fail、含 failure_code 或空问答列表：
      - 当 ``require_visual=True``（默认）→ 严格阻断（BLOCK / REVIEW_REQUIRED），绝不假通过；
      - 当 ``require_visual=False``（仅显式无视觉预览）→ 仅允许 visual_report 为 None 时放行并标注 visual_unverified；
        若传入了非空但不合格/unavailable 报告，仍按 fail-closed 拦截。
    """
    det_executable = bool((validation or {}).get("executable", False))
    det_blocking = blocking_issue_identities(validation)
    det_pass = det_executable and len(det_blocking) == 0

    vis_status = str((visual_report or {}).get("status") or "").strip().lower() if isinstance(visual_report, dict) else ""
    vis_unavailable = (not visual_report) or vis_status in {"unavailable", "error"} or bool((visual_report or {}).get("failure_code"))
    vis_findings = _visual_blocking_findings(visual_report)
    vis_patches = [p for p in ((visual_report or {}).get("patches") or []) if isinstance(p, dict) and p.get("path")]
    vis_explicit_ok, vis_reason = _visual_is_explicit_pass(visual_report)
    vis_claims_clean = (not vis_unavailable) and (len(vis_findings) == 0) and (len(vis_patches) == 0) and vis_status in {"ok", "pass", "passed", "observed"}

    rule_ids = tuple(sorted({str(i.get("rule_id")) for i in _extract_violated_rule_summaries(validation) if i.get("rule_id")}))

    if not det_pass:
        vlm_fn = vis_claims_clean
        receipt = GateReceipt(
            gate_id="cross_modal_agreement",
            stage="vision",
            verdict=GateVerdict.BLOCK,
            rule_ids=rule_ids,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason=(
                "确定性校核未通过（存在硬违规或 UNKNOWN），即使视觉报告未提出补丁也不得宣称通过（检测到 VLM 漏检）。"
                if vlm_fn
                else f"确定性校核未通过（executable={det_executable}，阻断项 {len(det_blocking)} 个），阻断推进。"
            ),
            remediation_hint="必须先通过确定性求解或人工修正清零全部 FAIL/UNKNOWN 阻断项。",
            actionable_diagnostics=ActionableDiagnostic(
                error_code="VLM_FALSE_NEGATIVE_BLOCKED" if vlm_fn else "DETERMINISTIC_NOT_EXECUTABLE",
                violated_rules=_extract_violated_rule_summaries(validation),
                suggested_actions=("global_optimize", "deterministic_repair"),
            ),
            metadata={"det_executable": det_executable, "det_blocking_count": len(det_blocking), "vlm_false_negative": vlm_fn},
        )
        return False, _publish_receipt(receipt)

    if vis_findings or vis_status in {"fail", "failed", "blocked", "review_required", "unknown"}:
        receipt = GateReceipt(
            gate_id="cross_modal_agreement",
            stage="vision",
            verdict=GateVerdict.REVIEW_REQUIRED,
            rule_ids=rule_ids,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason=f"确定性校核已通过，但视觉 Critic 未通过或检出 {len(vis_findings)} 项待复核疑点（{vis_reason}），降级为 REVIEW_REQUIRED。",
            remediation_hint="建议生成冲突 2D 正交剖面复拍或由工程师在 3D 视口核验后确认。",
            metadata={
                "det_executable": True,
                "visual_finding_count": len(vis_findings),
                "cross_modal_disagreement": True,
            },
        )
        return False, _publish_receipt(receipt)

    if not vis_explicit_ok:
        if require_visual or visual_report is not None:
            receipt = GateReceipt(
                gate_id="cross_modal_agreement",
                stage="vision",
                verdict=GateVerdict.BLOCK if (visual_report is None or "空" in vis_reason) else GateVerdict.REVIEW_REQUIRED,
                rule_ids=rule_ids,
                candidate_sha256=candidate_sha256,
                requirement_revision=requirement_revision,
                reason=f"跨模态视觉证据不足（{vis_reason}），按 fail-closed 禁止直接放行或宣称完成。",
                remediation_hint="请运行多视角视觉复核并完成全部封闭式核验问答，或经人工显式审阅未检范围。",
                metadata={
                    "det_executable": True,
                    "visual_verified": False,
                    "visual_reason": vis_reason,
                },
            )
            return False, _publish_receipt(receipt)
        receipt = GateReceipt(
            gate_id="cross_modal_agreement",
            stage="vision",
            verdict=GateVerdict.ALLOW,
            rule_ids=rule_ids,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason="确定性校核已通过（显式无视觉模式，交付前仍须人工确认视觉范围）。",
            metadata={"det_executable": True, "visual_verified": False},
        )
        return True, _publish_receipt(receipt)

    receipt = GateReceipt(
        gate_id="cross_modal_agreement",
        stage="vision",
        verdict=GateVerdict.ALLOW,
        rule_ids=rule_ids,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        reason="确定性校核与视觉 Critic 一致通过。",
        metadata={"det_executable": True, "visual_verified": True},
    )
    return True, _publish_receipt(receipt)


def evaluate_convergence_gate(
    validation: dict[str, Any] | None,
    visual_report: dict[str, Any] | None = None,
    *,
    candidate_sha256: str | None = None,
    requirement_revision: int | None = None,
    require_visual: bool = True,
) -> tuple[bool, GateReceipt]:
    """P0-3 收敛判定门：收敛只能由确定性状态与跨模态门禁联合决定，模型/视觉不得单独判收敛。"""
    ok, cm_receipt = evaluate_cross_modal_agreement_gate(
        validation,
        visual_report,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        require_visual=require_visual,
    )
    if not ok:
        receipt = GateReceipt(
            gate_id="deterministic_convergence",
            stage="solver",
            verdict=cm_receipt.verdict,
            rule_ids=cm_receipt.rule_ids,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason=f"禁止收敛：{cm_receipt.reason}",
            remediation_hint=cm_receipt.remediation_hint,
            actionable_diagnostics=cm_receipt.actionable_diagnostics,
            metadata={"delegated_gate": cm_receipt.gate_id, **cm_receipt.metadata},
        )
        return False, _publish_receipt(receipt)

    receipt = GateReceipt(
        gate_id="deterministic_convergence",
        stage="solver",
        verdict=GateVerdict.ALLOW,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        reason="确定性校验 executable=True 且跨模态视觉核验通过，允许进入收敛态。",
        metadata=cm_receipt.metadata,
    )
    return True, _publish_receipt(receipt)


def evaluate_completion_gate(
    municipal_state: dict[str, Any] | None,
    *,
    mandate: Any | None = None,
    evidence_receipt: CandidateEvidenceReceipt | dict[str, Any] | None = None,
    require_visual: bool = True,
    require_human_confirmation: bool = False,
    require_delivery: bool = False,
) -> tuple[bool, GateReceipt]:
    """唯一权威任务完成判定门禁（can_claim_success / can_finish）。

    三层凭证强校验（Run Mandate / CandidateEvidenceReceipt / ExportConfirmation），严禁 fail-open：
    1. 存在有效 candidate 与 validation，且 executable=True、零 FAIL/UNKNOWN/REVIEW_REQUIRED；
    2. Run Mandate（若传入）与当前 requirement_revision / rule_context_sha256 严格一致；
       同时当前 candidate_sha256 必须被以下之一精确绑定：
       (a) 有效的 CandidateEvidenceReceipt（绑定当前 candidate_sha256 + validation_sha256 + visual_sha256），或
       (b) Mandate 显式锁定的 candidate_sha256 == current candidate_sha256；
       若 mandate.candidate_sha256=None 且无匹配当前候选的 CandidateEvidenceReceipt，一律阻断！
    3. pending_lock_resolutions 为空（conflict_requires_human 与 pending_reconfirm 均阻断完成）；
    4. 跨模态视觉一致性门禁通过；若视觉为硬 FAIL，仅当 require_human_confirmation=True 且存在绑定
       当前 visual_sha256 的显式人工例外豁免凭证（visual_review=overridden_with_exception）时才可放行交付；
    5. 如要求人工确认或交付完成，须绑定当前 revision + candidate_sha256 与有效回执。
    """
    state = municipal_state if isinstance(municipal_state, dict) else {}
    req_rev = int(state.get("requirement_revision", 1)) if state else 1
    candidate = state.get("candidate")
    cand_sha = str(state.get("candidate_sha256") or "") or (
        canonical_sha256(candidate) if isinstance(candidate, dict) else None
    )
    validation = state.get("validation") if isinstance(state.get("validation"), dict) else {}
    visual = state.get("visual") if isinstance(state.get("visual"), dict) else None

    if not isinstance(candidate, dict) or not validation:
        receipt = GateReceipt(
            gate_id="completion_gate",
            stage="runtime",
            verdict=GateVerdict.BLOCK,
            candidate_sha256=cand_sha,
            requirement_revision=req_rev,
            reason="缺少有效候选方案或确定性校核结果，禁止宣称完成。",
        )
        return False, _publish_receipt(receipt)

    val_sha = canonical_sha256(validation)
    vis_sha = canonical_sha256(visual) if visual else None

    # 解析 CandidateEvidenceReceipt（三层凭证第 2 层）
    raw_ev_receipt = evidence_receipt if evidence_receipt is not None else state.get("evidence_receipt")
    ev_receipt_obj: CandidateEvidenceReceipt | None = None
    if raw_ev_receipt is not None:
        if isinstance(raw_ev_receipt, CandidateEvidenceReceipt):
            ev_receipt_obj = raw_ev_receipt
        elif isinstance(raw_ev_receipt, dict):
            try:
                ev_receipt_obj = CandidateEvidenceReceipt.model_validate(raw_ev_receipt)
            except Exception as exc:
                receipt = GateReceipt(
                    gate_id="completion_gate",
                    stage="locks_approval",
                    verdict=GateVerdict.BLOCK,
                    candidate_sha256=cand_sha,
                    requirement_revision=req_rev,
                    reason=f"CandidateEvidenceReceipt 格式非法，按 fail-closed 阻断完成：{exc}",
                    metadata={"error_code": "INVALID_EVIDENCE_RECEIPT"},
                )
                return False, _publish_receipt(receipt)

    # 1. Run Mandate + CandidateEvidenceReceipt 绑定检查
    if mandate is not None and hasattr(mandate, "is_valid_for"):
        m_ok, m_reason = mandate.is_valid_for(
            requirement_revision=req_rev,
            candidate_sha256=cand_sha,
            rule_context_sha256=validation.get("rule_context_sha256"),
        )
        if not m_ok:
            receipt = GateReceipt(
                gate_id="completion_gate",
                stage="locks_approval",
                verdict=GateVerdict.BLOCK,
                candidate_sha256=cand_sha,
                requirement_revision=req_rev,
                reason=f"授权失配，禁止完成：{m_reason}",
                metadata={"error_code": "MANDATE_MISMATCH"},
            )
            return False, _publish_receipt(receipt)
        # 若 Mandate 未直接锁定候选哈希（Run Mandate 模式），必须具备匹配当前候选的 CandidateEvidenceReceipt
        mandate_cand_sha = getattr(mandate, "candidate_sha256", None)
        if cand_sha and not mandate_cand_sha and ev_receipt_obj is None:
            receipt = GateReceipt(
                gate_id="completion_gate",
                stage="locks_approval",
                verdict=GateVerdict.BLOCK,
                candidate_sha256=cand_sha,
                requirement_revision=req_rev,
                reason=(
                    "Run Mandate 未绑定候选哈希（candidate_sha256=None）且当前状态缺少"
                    "匹配最新候选的 CandidateEvidenceReceipt，禁止宣称完成。"
                ),
                metadata={"error_code": "UNBOUND_CANDIDATE_COMPLETION"},
            )
            return False, _publish_receipt(receipt)

    if ev_receipt_obj is not None:
        ev_ok, ev_reason = ev_receipt_obj.is_valid_for(
            requirement_revision=req_rev,
            candidate_sha256=cand_sha,
            validation_sha256=val_sha,
            visual_sha256=vis_sha,
            rule_context_sha256=validation.get("rule_context_sha256"),
            require_visual=require_visual,
        )
        if not ev_ok:
            receipt = GateReceipt(
                gate_id="completion_gate",
                stage="locks_approval",
                verdict=GateVerdict.BLOCK,
                candidate_sha256=cand_sha,
                requirement_revision=req_rev,
                reason=f"候选证据回执校验失败，禁止完成：{ev_reason}",
                metadata={"error_code": "EVIDENCE_RECEIPT_MISMATCH"},
            )
            return False, _publish_receipt(receipt)

    # 2. 待续认锁 / 冲突锁检查（pending_reconfirm 与 conflict_requires_human 全部阻断）
    pending_locks = [
        item for item in (state.get("pending_lock_resolutions") or []) if isinstance(item, dict)
    ]
    if pending_locks:
        conflict_n = sum(1 for item in pending_locks if item.get("status") == "conflict_requires_human")
        reconfirm_n = len(pending_locks) - conflict_n
        receipt = GateReceipt(
            gate_id="completion_gate",
            stage="locks_approval",
            verdict=GateVerdict.REQUIRE_HUMAN,
            candidate_sha256=cand_sha,
            requirement_revision=req_rev,
            reason=(
                f"存在 {len(pending_locks)} 项未完成复核的需求变更旧锁"
                f"（冲突 {conflict_n} / 待续认 {reconfirm_n}），人工处理前禁止宣称完成。"
            ),
            metadata={
                "error_code": "PENDING_LOCK_RECONFIRM",
                "conflict_count": conflict_n,
                "pending_reconfirm_count": reconfirm_n,
            },
        )
        return False, _publish_receipt(receipt)

    # 3. 人工确认凭证预解析（三层凭证第 3 层：供视觉 FAIL 豁免校验与交付门复用）
    confirmation = state.get("confirmation") if isinstance(state.get("confirmation"), dict) else None
    confirmed_current = bool(
        confirmation
        and confirmation.get("revision") == state.get("revision")
        and confirmation.get("candidate_sha256") == state.get("candidate_sha256")
    )

    # 视觉硬 FAIL 判定：普通确认绝不能放行视觉 FAIL；只有绑定当前 visual_sha256 的显式例外豁免方可进入交付
    vis_hard_fail, vis_hard_findings = _visual_is_hard_fail(visual)
    visual_overridden = False
    if vis_hard_fail:
        vis_exc = confirmation.get("visual_exception") if isinstance(confirmation, dict) else None
        if (
            require_human_confirmation
            and confirmed_current
            and isinstance(confirmation, dict)
            and confirmation.get("visual_review") == "overridden_with_exception"
            and isinstance(vis_exc, dict)
            and bool(str(vis_exc.get("reason") or "").strip())
            and bool(str(vis_exc.get("actor") or "").strip())
            and vis_exc.get("visual_sha256") == vis_sha
            and confirmation.get("visual_sha256") == vis_sha
        ):
            visual_overridden = True
        else:
            receipt = GateReceipt(
                gate_id="completion_gate",
                stage="vision",
                verdict=GateVerdict.BLOCK,
                candidate_sha256=cand_sha,
                requirement_revision=req_rev,
                reason=(
                    f"视觉检查结果为硬 FAIL（{len(vis_hard_findings)} 项失败证据），禁止普通确认或完成；"
                    "请修复后重检，或经授权工程师走显式例外豁免流程（绑定当前视觉证据哈希与豁免理由）。"
                ),
                metadata={
                    "error_code": "VISUAL_FAIL_BLOCKED",
                    "visual_hard_fail_count": len(vis_hard_findings),
                },
            )
            return False, _publish_receipt(receipt)

    # 4. 确定性 + 跨模态视觉一致性门禁
    # 当 require_human_confirmation=True 且已人工签章确认（含非 FAIL 的 review_required/not_run 或有效 FAIL 显式豁免），
    # 仍强制执行确定性校核门禁，但不再被已人工审阅签章的非 FAIL 视觉态二次阻断。
    effective_visual_for_conv = None if (
        not require_visual and (visual_overridden or (require_human_confirmation and confirmed_current and not vis_hard_fail))
    ) else visual
    conv_ok, conv_receipt = evaluate_convergence_gate(
        validation,
        effective_visual_for_conv,
        candidate_sha256=cand_sha,
        requirement_revision=req_rev,
        require_visual=require_visual,
    )
    if not conv_ok:
        receipt = GateReceipt(
            gate_id="completion_gate",
            stage=conv_receipt.stage,
            verdict=conv_receipt.verdict,
            rule_ids=conv_receipt.rule_ids,
            candidate_sha256=cand_sha,
            requirement_revision=req_rev,
            reason=conv_receipt.reason,
            remediation_hint=conv_receipt.remediation_hint,
            actionable_diagnostics=conv_receipt.actionable_diagnostics,
            metadata={"delegated_gate": conv_receipt.gate_id, **conv_receipt.metadata},
        )
        return False, _publish_receipt(receipt)

    # 5. 人工确认检查（交付/导出等场景必检）
    if require_human_confirmation and not confirmed_current:
        receipt = GateReceipt(
            gate_id="completion_gate",
            stage="locks_approval",
            verdict=GateVerdict.REQUIRE_HUMAN,
            candidate_sha256=cand_sha,
            requirement_revision=req_rev,
            reason="当前修订版尚未完成人工审阅确认并绑定 review_token，禁止交付完成。",
            metadata={"error_code": "HUMAN_CONFIRMATION_REQUIRED"},
        )
        return False, _publish_receipt(receipt)

    # 6. 宿主交付状态检查（端到端交付完成场景必检）
    if require_delivery:
        delivery = state.get("delivery") if isinstance(state.get("delivery"), dict) else {}
        if delivery.get("status") != "completed" or not delivery.get("receipt"):
            receipt = GateReceipt(
                gate_id="completion_gate",
                stage="delivery",
                verdict=GateVerdict.BLOCK,
                candidate_sha256=cand_sha,
                requirement_revision=req_rev,
                reason=f"交付未完成（status={delivery.get('status') or 'none'}）或缺少宿主回执，禁止宣称交付成功。",
                metadata={"error_code": "DELIVERY_INCOMPLETE"},
            )
            return False, _publish_receipt(receipt)

    receipt = GateReceipt(
        gate_id="completion_gate",
        stage="runtime",
        verdict=GateVerdict.ALLOW,
        candidate_sha256=cand_sha,
        requirement_revision=req_rev,
        reason=(
            "确定性校核、授权绑定、旧锁复核与人工视觉例外豁免确认全部通过，允许完成。"
            if visual_overridden
            else "确定性校核、授权绑定、旧锁复核与跨模态视觉证据全部通过，允许完成。"
        ),
        metadata={
            "confirmed": confirmed_current,
            "visual_verified": bool(conv_receipt.metadata.get("visual_verified")),
            "visual_overridden": visual_overridden,
            "evidence_receipt_id": ev_receipt_obj.receipt_id if ev_receipt_obj is not None else None,
        },
    )
    return True, _publish_receipt(receipt)


def can_claim_success(
    municipal_state: dict[str, Any] | None,
    *,
    mandate: Any | None = None,
    evidence_receipt: CandidateEvidenceReceipt | dict[str, Any] | None = None,
    require_visual: bool = True,
    require_human_confirmation: bool = False,
    require_delivery: bool = False,
) -> bool:
    """统一布尔便捷入口：封装 evaluate_completion_gate。"""
    ok, _ = evaluate_completion_gate(
        municipal_state,
        mandate=mandate,
        evidence_receipt=evidence_receipt,
        require_visual=require_visual,
        require_human_confirmation=require_human_confirmation,
        require_delivery=require_delivery,
    )
    return ok


def evaluate_stop_gate_policy(
    no_progress_blocks: int,
    *,
    max_no_progress: int = 2,
    feedback: str | None = None,
    candidate_sha256: str | None = None,
    requirement_revision: int | None = None,
) -> tuple[Literal["allow", "retry", "escalate"], GateReceipt]:
    """P0-4 收口门禁（彻底删除 fail-open）：连续无有效整改达上限立即 BLOCK/ESCALATE。"""
    if not feedback:
        receipt = GateReceipt(
            gate_id="stop_gate",
            stage="runtime",
            verdict=GateVerdict.ALLOW,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason="收口门禁通过，允许正常结束。",
        )
        return "allow", _publish_receipt(receipt)

    if no_progress_blocks >= max(1, int(max_no_progress)):
        receipt = GateReceipt(
            gate_id="stop_gate",
            stage="runtime",
            verdict=GateVerdict.REQUIRE_HUMAN,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason=(
                f"收口门禁连续 {no_progress_blocks} 次无有效状态整改（上限 {max_no_progress}），"
                f"按 fail-closed 阻断并升级人工处理：{feedback}"
            ),
            remediation_hint="不得自动放行；请人工核查未解约束或补充工程条件后发起新 Attempt。",
            actionable_diagnostics=ActionableDiagnostic(
                error_code="STOP_GATE_ESCALATED",
                suggested_actions=("request_human_approval", "escalate"),
            ),
            metadata={"no_progress_blocks": no_progress_blocks, "max_no_progress": max_no_progress},
        )
        return "escalate", _publish_receipt(receipt)

    receipt = GateReceipt(
        gate_id="stop_gate",
        stage="runtime",
        verdict=GateVerdict.BLOCK,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        reason=f"收口门禁拦截（第 {no_progress_blocks}/{max_no_progress} 次）：{feedback}",
        remediation_hint="必须调用确定性工具产生实质状态推进后再申请收口。",
        metadata={"no_progress_blocks": no_progress_blocks, "max_no_progress": max_no_progress},
    )
    return "retry", _publish_receipt(receipt)


class LockCompatibilityReport(BaseModel):
    """P0-7 需求变更锁兼容性三态分类报告。"""

    model_config = ConfigDict(frozen=True)

    compatible_pending_reconfirm: tuple[dict[str, Any], ...] = ()
    conflicting_locks: tuple[dict[str, Any], ...] = ()
    orphaned_locks: tuple[dict[str, Any], ...] = ()
    requires_human_resolution: bool = False


def _json_pointer_get(data: Any, path: str) -> tuple[bool, Any]:
    if not isinstance(path, str) or not path.startswith("/") or path == "/":
        return False, None
    cur = data
    for raw in path[1:].split("/"):
        key = raw.replace("~1", "/").replace("~0", "~")
        try:
            cur = cur[int(key)] if isinstance(cur, list) else cur[key]
        except (KeyError, IndexError, ValueError, TypeError):
            return False, None
    return True, cur


def evaluate_lock_compatibility_gate(
    old_locks: list[dict[str, Any]] | None,
    new_candidate: dict[str, Any],
    new_validation: dict[str, Any] | None = None,
    *,
    source: str = "requirement_change",
    requirement_revision: int | None = None,
    candidate_sha256: str | None = None,
) -> tuple[LockCompatibilityReport, GateReceipt]:
    """P0-7 + 需求变更锁兼容性门禁。

    当 source == 'requirement_change' 时，对旧人工锁逐条做三态分类：
    - orphaned：锁定的对象或字段已不存在、或 object_id 已漂移 → 自动失效并留痕；
    - conflicting：新候选已改变锁定值，或新校验中针对该锁路径产生硬阻断 → 标记冲突并要求人工处理；
    - compatible：对象与值保持一致且无冲突 → 标记 pending_reconfirm（需一键续认，不静默沿用）。
    """
    locks = [dict(item) for item in (old_locks or []) if isinstance(item, dict) and item.get("path")]
    if not locks or source != "requirement_change":
        report = LockCompatibilityReport()
        receipt = GateReceipt(
            gate_id="lock_compatibility",
            stage="locks_approval",
            verdict=GateVerdict.ALLOW,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason="无需求变更引发的旧锁兼容性冲突。",
        )
        return report, _publish_receipt(receipt)

    blocking_paths = {
        str(item.get("field_path") or "")
        for item in _extract_violated_rule_summaries(new_validation)
        if item.get("field_path")
    }
    compatible: list[dict[str, Any]] = []
    conflicting: list[dict[str, Any]] = []
    orphaned: list[dict[str, Any]] = []

    for lock in locks:
        path = str(lock["path"])
        obj_path = lock.get("object_path")
        expected_obj_id = lock.get("object_id")
        exists_val, new_val = _json_pointer_get(new_candidate, path)
        if not exists_val:
            orphaned.append({**lock, "status": "orphaned_invalidated", "reason": f"路径 {path} 在新需求候选中已不存在"})
            continue
        if obj_path:
            exists_obj, new_obj_id = _json_pointer_get(new_candidate, str(obj_path))
            if (not exists_obj) or new_obj_id != expected_obj_id:
                orphaned.append(
                    {
                        **lock,
                        "status": "orphaned_invalidated",
                        "reason": f"对象标识漂移（{expected_obj_id} -> {new_obj_id}），旧锁失效",
                    }
                )
                continue
        value_changed = new_val != lock.get("value")
        path_has_violation = any(bp == path or path.startswith(bp) for bp in blocking_paths if bp)
        if value_changed or path_has_violation:
            reason = (
                f"新需求候选将 {path} 由 {lock.get('value')} 改为 {new_val}"
                if value_changed
                else f"旧锁 {path}={lock.get('value')} 与新需求规范校核存在硬冲突"
            )
            conflicting.append(
                {
                    **lock,
                    "status": "conflict_requires_human",
                    "new_value": new_val,
                    "reason": reason,
                }
            )
        else:
            compatible.append(
                {
                    **lock,
                    "status": "pending_reconfirm",
                    "reason": "与新需求数值一致，待人工一键续认后生效",
                }
            )

    requires_human = bool(conflicting or compatible)
    report = LockCompatibilityReport(
        compatible_pending_reconfirm=tuple(compatible),
        conflicting_locks=tuple(conflicting),
        orphaned_locks=tuple(orphaned),
        requires_human_resolution=requires_human,
    )
    verdict = GateVerdict.REQUIRE_HUMAN if conflicting else (GateVerdict.REVIEW_REQUIRED if compatible else GateVerdict.ALLOW)
    receipt = GateReceipt(
        gate_id="lock_compatibility",
        stage="locks_approval",
        verdict=verdict,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        reason=(
            f"需求变更锁复核：兼容待续认 {len(compatible)} 项、冲突待人工决策 {len(conflicting)} 项、孤儿失效 {len(orphaned)} 项。"
        ),
        remediation_hint=(
            "请明确选择解除冲突旧锁或保留旧锁并调整方案/申请特批。"
            if conflicting
            else ("可一键续认兼容旧锁。" if compatible else "旧孤儿锁已清理留痕。")
        ),
        actionable_diagnostics=(
            ActionableDiagnostic(
                error_code="REQUIREMENT_CHANGE_LOCK_CONFLICT",
                blocking_locks=tuple(item["path"] for item in conflicting),
                unsat_core=tuple(f"lock:{item['path']}={item.get('value')}" for item in conflicting),
                suggested_actions=("reconfirm_locks", "unlock_conflicting"),
            )
            if conflicting
            else None
        ),
        metadata={
            "compatible_count": len(compatible),
            "conflicting_count": len(conflicting),
            "orphaned_count": len(orphaned),
        },
    )
    return report, _publish_receipt(receipt)


def evaluate_stagnation_gate(
    no_progress_steps: int,
    *,
    soft_limit: int = 2,
    hard_limit: int = 4,
    tried_operators: tuple[str, ...] = (),
    candidate_sha256: str | None = None,
    requirement_revision: int | None = None,
) -> tuple[Literal["continue", "soft_pivot", "hard_escalate"], GateReceipt]:
    """双级停滞门：连续 2 步无改善触发软切换策略，连续 4 步无改善触发硬升级人工。"""
    if no_progress_steps >= hard_limit:
        receipt = GateReceipt(
            gate_id="stagnation_hard",
            stage="runtime",
            verdict=GateVerdict.REQUIRE_HUMAN,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason=f"连续 {no_progress_steps} 步核心违规指标无改善（硬上限 {hard_limit}），已阻断并打包当前最优未退化版本升级人工。",
            remediation_hint="请人工检视冲突核、调整人工锁或改用特批。",
            actionable_diagnostics=ActionableDiagnostic(
                error_code="STAGNATION_HARD_ESCALATE",
                suggested_actions=("escalate", "request_human_approval"),
            ),
            metadata={"no_progress_steps": no_progress_steps, "tried_operators": list(tried_operators)},
        )
        return "hard_escalate", _publish_receipt(receipt)

    if no_progress_steps >= soft_limit:
        receipt = GateReceipt(
            gate_id="stagnation_soft_pivot",
            stage="runtime",
            verdict=GateVerdict.REVIEW_REQUIRED,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            reason=f"连续 {no_progress_steps} 步无进展（软阈值 {soft_limit}），强制切换策略空间（禁止重复已试算子）。",
            remediation_hint="建议改走全局约束求解（global_optimize）、沙箱分叉（sandbox_branch）或 2D 正交剖面诊断。",
            actionable_diagnostics=ActionableDiagnostic(
                error_code="STAGNATION_SOFT_PIVOT",
                suggested_actions=("global_optimize", "sandbox_branch", "render_views"),
            ),
            metadata={"no_progress_steps": no_progress_steps, "avoid_operators": list(tried_operators)},
        )
        return "soft_pivot", _publish_receipt(receipt)

    receipt = GateReceipt(
        gate_id="stagnation_check",
        stage="runtime",
        verdict=GateVerdict.ALLOW,
        candidate_sha256=candidate_sha256,
        requirement_revision=requirement_revision,
        reason="迭代有实质进展或尚未触发停滞阈值。",
        metadata={"no_progress_steps": no_progress_steps},
    )
    return "continue", _publish_receipt(receipt)


def evaluate_experiment_isolation_gate(
    spec: RunSpec,
    *,
    operation: Literal["provider_call", "experience_read", "experience_write"],
    target_run_id: str | None = None,
    target_session_id: str | None = None,
    target_created_at: str | None = None,
) -> tuple[bool, GateReceipt]:
    """P0-8 + E-10 实验防泄漏硬门禁。"""
    if operation == "provider_call" and spec.is_offline():
        receipt = GateReceipt(
            gate_id="experiment_isolation",
            stage="runtime",
            verdict=GateVerdict.BLOCK,
            requirement_revision=spec.requirement_revision,
            reason=f"实验隔离门拦截：engine=offline（group={spec.experiment_group}）禁止任何真实模型调用。",
            metadata={"operation": operation, "experiment_group": spec.experiment_group},
        )
        return False, _publish_receipt(receipt)

    if operation == "experience_read":
        if not spec.allow_experience_read or (spec.experiment_group and spec.experiment_group.lower() in {"baseline", "no_experience", "group_a"}):
            receipt = GateReceipt(
                gate_id="experiment_isolation",
                stage="experience",
                verdict=GateVerdict.BLOCK,
                requirement_revision=spec.requirement_revision,
                reason=f"实验隔离门拦截：当前配置/实验组（{spec.experiment_group}）禁止检索经验库。",
                metadata={"operation": operation, "experiment_group": spec.experiment_group},
            )
            return False, _publish_receipt(receipt)
        if (target_run_id and target_run_id == spec.run_id) or (target_session_id and target_session_id == spec.session_id):
            receipt = GateReceipt(
                gate_id="experiment_isolation",
                stage="experience",
                verdict=GateVerdict.BLOCK,
                requirement_revision=spec.requirement_revision,
                reason="实验隔离门拦截：禁止当前运行/当前会话产生的经验反向参与本次决策（E-10 自污染防护）。",
                metadata={"operation": operation, "target_run_id": target_run_id, "target_session_id": target_session_id},
            )
            return False, _publish_receipt(receipt)
        if target_created_at and spec.created_at and str(target_created_at) >= str(spec.created_at):
            receipt = GateReceipt(
                gate_id="experiment_isolation",
                stage="experience",
                verdict=GateVerdict.BLOCK,
                requirement_revision=spec.requirement_revision,
                reason="实验隔离门拦截：禁止读取晚于本次 Run 创建时间的未来/并发经验条目。",
                metadata={"operation": operation, "target_created_at": target_created_at, "spec_created_at": spec.created_at},
            )
            return False, _publish_receipt(receipt)

    if operation == "experience_write" and not spec.allow_experience_write:
        receipt = GateReceipt(
            gate_id="experiment_isolation",
            stage="experience",
            verdict=GateVerdict.BLOCK,
            requirement_revision=spec.requirement_revision,
            reason=f"实验隔离门拦截：当前实验组（{spec.experiment_group}）禁止向共享经验库写入。",
            metadata={"operation": operation, "experiment_group": spec.experiment_group},
        )
        return False, _publish_receipt(receipt)

    receipt = GateReceipt(
        gate_id="experiment_isolation",
        stage="experience" if operation.startswith("experience") else "runtime",
        verdict=GateVerdict.ALLOW,
        requirement_revision=spec.requirement_revision,
        reason=f"实验隔离校验通过（operation={operation}）。",
        metadata={"operation": operation, "experiment_group": spec.experiment_group},
    )
    return True, _publish_receipt(receipt)


def build_gate_status_rail(
    municipal_state: dict[str, Any] | None,
    gate_receipts: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """生成前端悬浮对话框顶栏的 5 枚特色门禁状态胶囊（规则 / 求解 / 视觉 / 锁与审批 / 交付）。"""
    state = municipal_state if isinstance(municipal_state, dict) else {}
    validation = state.get("validation") if isinstance(state.get("validation"), dict) else {}
    visual = state.get("visual") if isinstance(state.get("visual"), dict) else {}
    confirmation = state.get("confirmation") if isinstance(state.get("confirmation"), dict) else None
    delivery = state.get("delivery") if isinstance(state.get("delivery"), dict) else {}
    locks = [item for item in (state.get("locks") or []) if isinstance(item, dict)]
    pending_locks = [item for item in (state.get("pending_lock_resolutions") or []) if isinstance(item, dict)]
    receipts = [r for r in (gate_receipts or []) if isinstance(r, dict)]

    blocking = blocking_issue_identities(validation) if validation else {}
    has_unknown = any(v in {"unknown", "review_required"} for v in blocking.values())
    has_fail = any(v == "fail" for v in blocking.values())
    rule_ctx = state.get("rule_context")

    def latest_receipt(stage: str) -> dict[str, Any] | None:
        for item in reversed(receipts):
            if item.get("stage") == stage:
                return item
        return None

    # 1. 规则门
    if rule_ctx:
        rules_status = "pass"
        rules_summary = "规则包已冻结且通过自检"
    elif state:
        rules_status = "unknown"
        rules_summary = "规则上下文未冻结"
    else:
        rules_status = "idle"
        rules_summary = "待加载工程条件"

    # 2. 求解与防退化门
    if not validation:
        solver_status = "idle"
        solver_summary = "未执行求解校核"
    elif validation.get("executable") and not blocking:
        solver_status = "pass"
        solver_summary = "零硬违规 · 可执行"
    elif has_fail:
        solver_status = "fail"
        solver_summary = f"{sum(1 for v in blocking.values() if v == 'fail')} 项硬违规"
    elif has_unknown:
        solver_status = "unknown"
        solver_summary = f"{sum(1 for v in blocking.values() if v != 'fail')} 项待补证据"
    else:
        solver_status = "fail"
        solver_summary = "候选不可执行"
    if state.get("degradation_rollback"):
        solver_summary += " · 曾触发防退化回滚"

    # 3. 视觉交叉门（严禁假绿灯：仅明确 pass/ok 且无阻断发现、非空 QA 才亮绿灯）
    vis_findings = _visual_blocking_findings(visual)
    vis_explicit_ok, vis_err_reason = _visual_is_explicit_pass(visual)
    vis_raw_status = str(visual.get("status") or "").strip().lower() if isinstance(visual, dict) else ""
    if not visual:
        vision_status = "idle"
        vision_summary = "未运行视觉复核"
    elif vis_raw_status in {"unavailable", "unknown", "error"} or visual.get("failure_code"):
        vision_status = "unknown"
        vision_summary = f"视觉不可用/未知（{visual.get('failure_code') or vis_raw_status or 'unavailable'}）"
    elif vis_raw_status in {"fail", "failed", "blocked"}:
        vision_status = "fail"
        vision_summary = f"视觉核验失败（{len(vis_findings)} 项异常）"
    elif vis_findings or vis_raw_status == "review_required" or not vis_explicit_ok:
        vision_status = "review_required" if validation.get("executable") else "fail"
        vision_summary = vis_err_reason if not vis_findings else f"检出 {len(vis_findings)} 项视觉疑点"
    else:
        vision_status = "pass"
        vision_summary = "多视角复核通过"

    # 4. 锁与人工审批门
    if any(item.get("status") == "conflict_requires_human" for item in pending_locks):
        lock_status = "fail"
        lock_summary = f"{sum(1 for i in pending_locks if i.get('status') == 'conflict_requires_human')} 项锁冲突待决策"
    elif pending_locks:
        lock_status = "review_required"
        lock_summary = f"{len(pending_locks)} 项旧锁待续认"
    elif confirmation and confirmation.get("revision") == state.get("revision"):
        lock_status = "pass"
        lock_summary = f"r{state.get('revision')} 已人工确认" + (f" · {len(locks)} 锁" if locks else "")
    elif validation.get("executable"):
        lock_status = "review_required"
        lock_summary = "待人工审阅确认" + (f" · {len(locks)} 锁" if locks else "")
    else:
        lock_status = "idle" if not locks else "unknown"
        lock_summary = f"{len(locks)} 项参数已锁定" if locks else "未达确认条件"

    # 5. 交付与读回验真门
    del_status = str(delivery.get("status") or "").lower()
    if not del_status:
        delivery_status = "idle"
        delivery_summary = "未导出宿主/IFC"
    elif del_status == "completed":
        delivery_status = "pass"
        delivery_summary = f"{delivery.get('host') or 'IFC'} 交付验真通过"
    elif del_status == "partial":
        delivery_status = "review_required"
        delivery_summary = "尺寸通过 · 拓扑未验证/部分完成"
    elif del_status == "running":
        delivery_status = "running"
        delivery_summary = "宿主执行中"
    else:
        delivery_status = "fail"
        delivery_summary = f"交付异常（{del_status}）"

    return [
        {
            "id": "rules",
            "label": "规则",
            "status": rules_status,
            "summary": rules_summary,
            "receipt": latest_receipt("rules"),
        },
        {
            "id": "solver",
            "label": "求解",
            "status": solver_status,
            "summary": solver_summary,
            "receipt": latest_receipt("solver"),
        },
        {
            "id": "vision",
            "label": "视觉",
            "status": vision_status,
            "summary": vision_summary,
            "receipt": latest_receipt("vision"),
        },
        {
            "id": "locks_approval",
            "label": "锁/审批",
            "status": lock_status,
            "summary": lock_summary,
            "receipt": latest_receipt("locks_approval"),
        },
        {
            "id": "delivery",
            "label": "交付",
            "status": delivery_status,
            "summary": delivery_summary,
            "receipt": latest_receipt("delivery"),
        },
    ]


def summarize_gate_interceptions(receipts: list[dict[str, Any] | GateReceipt]) -> dict[str, Any]:
    """论文指标：统计每道门禁的拦截次数、回滚次数与人工升级次数（Gate Interception Attribution）。"""
    by_gate: dict[str, dict[str, int]] = {}
    totals = {"total": 0, "allow": 0, "block": 0, "rollback": 0, "require_human": 0, "review_required": 0}
    for raw in receipts:
        item = raw.model_dump(mode="json") if isinstance(raw, GateReceipt) else dict(raw)
        gate_id = str(item.get("gate_id") or "unknown")
        verdict = str(item.get("verdict") or "unknown")
        bucket = by_gate.setdefault(
            gate_id,
            {"total": 0, "allow": 0, "block": 0, "rollback": 0, "require_human": 0, "review_required": 0},
        )
        bucket["total"] += 1
        totals["total"] += 1
        if verdict in bucket:
            bucket[verdict] += 1
            totals[verdict] += 1
    return {"totals": totals, "by_gate": by_gate}
