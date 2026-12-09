"""内置两级（Pipeline / Batch）多态纠错层实现及装配辅助函数。"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from openbimagent.core.correction import (
    BaseCorrectionLayer,
    CorrectionChain,
    CorrectionContext,
    LayerResult,
    LayerStatus,
)
from openbimagent.domain_gate import DomainGateReport, GateStatus, evaluate_domain_gate
from openbimagent.orchestrator.dispatch import BatchReport, Verdict


class SchemaGateCorrectionLayer(BaseCorrectionLayer):
    """Pipeline 第 10 层：结构化 Scene Graph IR 基础契约核验。"""

    layer_id = "schema_gate"
    order = 10
    scope = "pipeline"
    max_retries = 0
    rollback_on_exhaust = False

    def verify(self, ctx: CorrectionContext) -> LayerResult:
        if ctx.raw_ir is None:
            return LayerResult(layer_id=self.layer_id, status=LayerStatus.PASS, feedback="no_raw_ir")
        if not isinstance(ctx.raw_ir, dict):
            return LayerResult(
                layer_id=self.layer_id,
                status=LayerStatus.ESCALATE,
                feedback="Scene Graph IR 必须是字典对象",
            )
        return LayerResult(layer_id=self.layer_id, status=LayerStatus.PASS)


class PhysicsDomainGateLayer(BaseCorrectionLayer):
    """Pipeline 第 20 层：确定性 Domain Gate 三值/四态物理规范硬门禁。"""

    layer_id = "physics_domain_gate"
    order = 20
    scope = "pipeline"
    max_retries = 0
    rollback_on_exhaust = False

    def __init__(self, domain_requirements: dict[str, Any] | None = None) -> None:
        self.domain_requirements = domain_requirements

    def verify(self, ctx: CorrectionContext) -> LayerResult:
        report = evaluate_domain_gate(self.domain_requirements, ctx.evidences)
        if report.ok:
            return LayerResult(
                layer_id=self.layer_id,
                status=LayerStatus.PASS,
                evidence={"status": report.status.value},
                extra={"domain_gate": report},
            )
        return LayerResult(
            layer_id=self.layer_id,
            status=LayerStatus.ESCALATE,
            feedback=report.rework_instruction or "domain_gate 未通过",
            evidence={"status": report.status.value, "failed": list(report.failed), "unknown": list(report.unknown)},
            extra={"domain_gate": report},
        )


class ScadQuickCheckLayer(BaseCorrectionLayer):
    """Batch 第 30 层：OpenSCAD 白模快检环（未收敛时触发 FIX）。"""

    layer_id = "scad_quick_check"
    order = 30
    scope = "batch"
    max_retries = 0
    rollback_on_exhaust = False

    def __init__(self, runner: Callable[[CorrectionContext], Any] | None = None) -> None:
        self._runner = runner

    def is_enabled(self, ctx: CorrectionContext) -> bool:
        return self._runner is not None

    def verify(self, ctx: CorrectionContext) -> LayerResult:
        assert self._runner is not None
        scad_result = self._runner(ctx)
        if scad_result is None or getattr(scad_result, "converged", True):
            return LayerResult(layer_id=self.layer_id, status=LayerStatus.PASS)
        best_score = float(getattr(scad_result, "best_score", 0.0))
        reason = str(getattr(scad_result, "terminate_reason", "unconverged"))
        return LayerResult(
            layer_id=self.layer_id,
            status=LayerStatus.FIX,
            score=best_score,
            feedback=f"SCAD 环返工:best_score={best_score:.1f},reason={reason};请按 critic 反馈调整 IR 几何参数后重跑",
            extra={
                "verdict": Verdict.FIX,
                "hint": f"SCAD 环未收敛:{reason}(best={best_score:.1f})",
            },
        )


class BatchApprovalGateLayer(BaseCorrectionLayer):
    """Batch 第 35 层：宿主写入前人类审批门禁。"""

    layer_id = "batch_approval_gate"
    order = 35
    scope = "batch"
    max_retries = 0
    rollback_on_exhaust = False

    def __init__(self, approver: Callable[[CorrectionContext], bool] | None = None) -> None:
        self._approver = approver

    def is_enabled(self, ctx: CorrectionContext) -> bool:
        return self._approver is not None

    def verify(self, ctx: CorrectionContext) -> LayerResult:
        assert self._approver is not None
        if self._approver(ctx):
            return LayerResult(layer_id=self.layer_id, status=LayerStatus.PASS)
        msg = f"用户拒绝 execute_code 审批门(batch={ctx.batch_name})"
        return LayerResult(
            layer_id=self.layer_id,
            status=LayerStatus.ESCALATE,
            feedback=msg,
            extra={"verdict": Verdict.ESCALATE, "hint": msg},
        )


class HostExecutionAndReadbackLayer(BaseCorrectionLayer):
    """Batch 第 40 层：Blender/宿主机执行与 VLM 美学精检环。"""

    layer_id = "host_execution_and_readback"
    order = 40
    scope = "batch"
    max_retries = 0
    rollback_on_exhaust = False

    def __init__(self, mapper: Callable[[CorrectionContext], BatchReport]) -> None:
        self._mapper = mapper

    def verify(self, ctx: CorrectionContext) -> LayerResult:
        report = self._mapper(ctx)
        status = {
            Verdict.PASS: LayerStatus.PASS,
            Verdict.FIX: LayerStatus.FIX,
            Verdict.ESCALATE: LayerStatus.ESCALATE,
        }[report.verdict]
        return LayerResult(
            layer_id=self.layer_id,
            status=status,
            feedback=report.rework_instruction or report.hint,
            extra={"batch_report": report},
        )


def build_default_pipeline_chain(
    *,
    domain_requirements: dict[str, Any] | None = None,
    extra_layers: Sequence[BaseCorrectionLayer] = (),
    disabled_layer_ids: Sequence[str] = (),
) -> CorrectionChain:
    chain = CorrectionChain(
        [
            SchemaGateCorrectionLayer(),
            PhysicsDomainGateLayer(domain_requirements=domain_requirements),
        ],
        disabled_layer_ids=disabled_layer_ids,
    )
    for layer in extra_layers:
        if layer.scope == "pipeline":
            chain.register(layer)
    return chain


def build_default_batch_chain(
    *,
    scad_runner: Callable[[CorrectionContext], Any] | None = None,
    approval_checker: Callable[[CorrectionContext], bool] | None = None,
    host_mapper: Callable[[CorrectionContext], BatchReport] | None = None,
    extra_layers: Sequence[BaseCorrectionLayer] = (),
    disabled_layer_ids: Sequence[str] = (),
) -> CorrectionChain:
    layers: list[BaseCorrectionLayer] = []
    if scad_runner is not None:
        layers.append(ScadQuickCheckLayer(scad_runner))
    if approval_checker is not None:
        layers.append(BatchApprovalGateLayer(approval_checker))
    if host_mapper is not None:
        layers.append(HostExecutionAndReadbackLayer(host_mapper))
    chain = CorrectionChain(layers, disabled_layer_ids=disabled_layer_ids)
    for layer in extra_layers:
        if layer.scope == "batch":
            chain.register(layer)
    return chain


def chain_to_agent_fn(
    chain: CorrectionChain,
    context_factory: Callable[[str, str | None], CorrectionContext],
) -> Callable[[str, str | None], BatchReport]:
    """将 CorrectionChain 适配为 orchestrator.run_plan 可执行的 AgentFn(batch, rework)。"""

    def _agent_fn(batch: str, rework: str | None) -> BatchReport:
        ctx = context_factory(batch, rework)
        res = chain.run(ctx)
        if res.ok:
            if res.results and isinstance(res.results[-1].extra.get("batch_report"), BatchReport):
                return res.results[-1].extra["batch_report"]
            return BatchReport(Verdict.PASS, hint="correction_chain passed")
        last = res.results[-1] if res.results else None
        if last is not None and isinstance(last.extra.get("batch_report"), BatchReport):
            return last.extra["batch_report"]
        verdict = Verdict.FIX if res.final_status is LayerStatus.FIX else Verdict.ESCALATE
        hint = (last.extra.get("hint") if last else None) or res.feedback or f"{res.failed_layer_id} failed"
        rework_instr = res.feedback if verdict is Verdict.FIX else None
        return BatchReport(verdict, hint=str(hint), rework_instruction=rework_instr)

    return _agent_fn


__all__ = [
    "BatchApprovalGateLayer",
    "DomainGateReport",
    "GateStatus",
    "HostExecutionAndReadbackLayer",
    "PhysicsDomainGateLayer",
    "ScadQuickCheckLayer",
    "SchemaGateCorrectionLayer",
    "build_default_batch_chain",
    "build_default_pipeline_chain",
    "chain_to_agent_fn",
]
