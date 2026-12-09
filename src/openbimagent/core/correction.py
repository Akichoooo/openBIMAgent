"""多态自愈责任链微内核（Chain of Responsibility + Template Method + Memento Snapshot）。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Callable, Literal, Sequence


class LayerStatus(StrEnum):
    PASS = "PASS"
    FIX = "FIX"
    ROLLBACK = "ROLLBACK"
    ESCALATE = "ESCALATE"


@dataclass(frozen=True)
class LayerSnapshot:
    """单层纠错前/中状态备忘录快照（支持局部状态精确退回）。"""

    checkpoint_id: str
    session_id: str
    layer_id: str
    order: int
    version: int
    state_copy: dict[str, Any]


@dataclass
class CorrectionContext:
    """两级（pipeline / batch）纠错责任链共享执行上下文。"""

    scope: Literal["pipeline", "batch"]
    session_id: str = ""
    brief: str = ""
    playbook: dict[str, Any] = field(default_factory=dict)
    raw_ir: dict[str, Any] | None = None
    compiled_ir: Any = None
    host_plan: Any = None
    batch_name: str = ""
    batch_assets: list[str] = field(default_factory=list)
    rework_instruction: str | None = None
    evidences: dict[str, Any] = field(default_factory=dict)
    artifacts: dict[str, Any] = field(default_factory=dict)
    metadata: dict[str, Any] = field(default_factory=dict)
    session: Any | None = None
    question_callback: Callable[..., Any] | None = None
    snapshots: dict[str, LayerSnapshot] = field(default_factory=dict)
    audit_trail: list[dict[str, Any]] = field(default_factory=list)


@dataclass(frozen=True)
class LayerResult:
    """单层校验/自愈执行结果。"""

    layer_id: str
    status: LayerStatus
    score: float | None = None
    feedback: str = ""
    evidence: dict[str, Any] = field(default_factory=dict)
    attempts: int = 1
    rolled_back: bool = False
    checkpoint_id: str | None = None
    restored_from_checkpoint: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ChainExecutionResult:
    """责任链整体调度结果。"""

    ok: bool
    final_status: LayerStatus
    failed_layer_id: str | None = None
    results: tuple[LayerResult, ...] = ()
    rolled_back: bool = False
    restored_from_checkpoint: str | None = None
    feedback: str = ""


class BaseCorrectionLayer(ABC):
    """多态纠错层基类：通过模板方法统一完成进入快照、循环自愈与失败局部退回。"""

    layer_id: str = "base_layer"
    order: int = 100
    scope: Literal["pipeline", "batch"] = "pipeline"
    max_retries: int = 0
    rollback_on_exhaust: bool = True

    def is_enabled(self, ctx: CorrectionContext) -> bool:
        return True

    @abstractmethod
    def verify(self, ctx: CorrectionContext) -> LayerResult:
        """执行本层确定性或批评校验，返回 PASS / FIX / ROLLBACK / ESCALATE。"""

    def heal(self, ctx: CorrectionContext, feedback: str) -> bool:
        """根据 verify() 反馈对 ctx 做有界局部修复；返回 True 表示已修改待重验。"""
        return False

    def snapshot(self, ctx: CorrectionContext, version: int = 0) -> LayerSnapshot:
        """为当前上下文状态拍摄不可变深拷贝备忘录快照。"""
        sess = ctx.session_id or "nosess"
        checkpoint_id = f"{sess}:{self.layer_id}:v{version}"
        state_copy = deepcopy(
            {
                "raw_ir": ctx.raw_ir,
                "compiled_ir": ctx.compiled_ir,
                "host_plan": ctx.host_plan,
                "evidences": ctx.evidences,
                "artifacts": ctx.artifacts,
                "metadata": ctx.metadata,
            }
        )
        snap = LayerSnapshot(
            checkpoint_id=checkpoint_id,
            session_id=sess,
            layer_id=self.layer_id,
            order=self.order,
            version=version,
            state_copy=state_copy,
        )
        ctx.snapshots[checkpoint_id] = snap
        return snap

    def restore(self, ctx: CorrectionContext, snap: LayerSnapshot) -> None:
        """从备忘录快照精确还原 ctx 状态，消除半成品污染。"""
        restored = deepcopy(snap.state_copy)
        ctx.raw_ir = restored["raw_ir"]
        ctx.compiled_ir = restored["compiled_ir"]
        ctx.host_plan = restored["host_plan"]
        ctx.evidences = restored["evidences"]
        ctx.artifacts = restored["artifacts"]
        ctx.metadata = restored["metadata"]

    def execute_with_self_healing(self, ctx: CorrectionContext) -> LayerResult:
        """模板方法：入口快照 -> verify/heal 闭环 -> 失败或 ROLLBACK 自动退回。"""
        if not self.is_enabled(ctx):
            return LayerResult(
                layer_id=self.layer_id,
                status=LayerStatus.PASS,
                attempts=0,
                feedback="layer_disabled",
            )

        entry_snap = self.snapshot(ctx, version=0)
        max_attempts = max(0, int(self.max_retries)) + 1
        healed_once = False

        for attempt in range(1, max_attempts + 1):
            res = self.verify(ctx)
            version_id = f"{ctx.session_id or 'nosess'}:{self.layer_id}:v{attempt}"
            ctx.audit_trail.append(
                {
                    "layer_id": self.layer_id,
                    "order": self.order,
                    "scope": self.scope,
                    "attempt": attempt,
                    "checkpoint_id": version_id,
                    "status": res.status.value,
                    "feedback": res.feedback,
                    "score": res.score,
                }
            )
            if res.status is LayerStatus.PASS:
                return LayerResult(
                    layer_id=self.layer_id,
                    status=LayerStatus.PASS,
                    score=res.score,
                    feedback=res.feedback,
                    evidence=dict(res.evidence),
                    attempts=attempt,
                    rolled_back=False,
                    checkpoint_id=version_id,
                    extra=dict(res.extra),
                )
            if res.status is LayerStatus.ROLLBACK:
                self.restore(ctx, entry_snap)
                ctx.audit_trail.append(
                    {
                        "layer_id": self.layer_id,
                        "action": "rollback",
                        "restored_from": entry_snap.checkpoint_id,
                    }
                )
                return LayerResult(
                    layer_id=self.layer_id,
                    status=LayerStatus.ROLLBACK,
                    score=res.score,
                    feedback=res.feedback,
                    evidence=dict(res.evidence),
                    attempts=attempt,
                    rolled_back=True,
                    checkpoint_id=version_id,
                    restored_from_checkpoint=entry_snap.checkpoint_id,
                    extra=dict(res.extra),
                )
            if res.status is LayerStatus.ESCALATE or attempt >= max_attempts:
                should_rollback = self.rollback_on_exhaust or healed_once
                restored_id: str | None = None
                if should_rollback:
                    self.restore(ctx, entry_snap)
                    restored_id = entry_snap.checkpoint_id
                    ctx.audit_trail.append(
                        {
                            "layer_id": self.layer_id,
                            "action": "rollback_on_exhaust",
                            "restored_from": restored_id,
                        }
                    )
                return LayerResult(
                    layer_id=self.layer_id,
                    status=res.status,
                    score=res.score,
                    feedback=res.feedback,
                    evidence=dict(res.evidence),
                    attempts=attempt,
                    rolled_back=should_rollback,
                    checkpoint_id=version_id,
                    restored_from_checkpoint=restored_id,
                    extra=dict(res.extra),
                )

            # status is FIX and we still have retry budget
            healed = self.heal(ctx, res.feedback)
            if healed:
                healed_once = True
                self.snapshot(ctx, version=attempt)
            else:
                should_rollback = self.rollback_on_exhaust or healed_once
                restored_id = None
                if should_rollback:
                    self.restore(ctx, entry_snap)
                    restored_id = entry_snap.checkpoint_id
                return LayerResult(
                    layer_id=self.layer_id,
                    status=res.status,
                    score=res.score,
                    feedback=res.feedback,
                    evidence=dict(res.evidence),
                    attempts=attempt,
                    rolled_back=should_rollback,
                    checkpoint_id=version_id,
                    restored_from_checkpoint=restored_id,
                    extra=dict(res.extra),
                )

        # Unreachable safeguard
        return LayerResult(layer_id=self.layer_id, status=LayerStatus.ESCALATE, feedback="exhausted")


class CorrectionChain:
    """按 (order, layer_id) 自动排序的两级多态纠错链调度器。"""

    def __init__(
        self,
        layers: Sequence[BaseCorrectionLayer] = (),
        *,
        disabled_layer_ids: Sequence[str] = (),
    ) -> None:
        self._layers: list[BaseCorrectionLayer] = []
        self._disabled_ids: set[str] = set(disabled_layer_ids)
        for layer in layers:
            self.register(layer)

    def register(self, layer: BaseCorrectionLayer) -> "CorrectionChain":
        self._layers = [existing for existing in self._layers if existing.layer_id != layer.layer_id]
        self._layers.append(layer)
        self._layers.sort(key=lambda item: (item.order, item.layer_id))
        return self

    def remove(self, layer_id: str) -> None:
        self._layers = [layer for layer in self._layers if layer.layer_id != layer_id]

    def set_enabled(self, layer_id: str, enabled: bool) -> None:
        if enabled:
            self._disabled_ids.discard(layer_id)
        else:
            self._disabled_ids.add(layer_id)

    @property
    def layers(self) -> tuple[BaseCorrectionLayer, ...]:
        return tuple(self._layers)

    def run(self, ctx: CorrectionContext) -> ChainExecutionResult:
        results: list[LayerResult] = []
        for layer in self._layers:
            if layer.layer_id in self._disabled_ids:
                continue
            res = layer.execute_with_self_healing(ctx)
            results.append(res)
            if res.status is not LayerStatus.PASS:
                return ChainExecutionResult(
                    ok=False,
                    final_status=res.status,
                    failed_layer_id=layer.layer_id,
                    results=tuple(results),
                    rolled_back=res.rolled_back,
                    restored_from_checkpoint=res.restored_from_checkpoint,
                    feedback=res.feedback,
                )
        return ChainExecutionResult(
            ok=True,
            final_status=LayerStatus.PASS,
            results=tuple(results),
        )


__all__ = [
    "BaseCorrectionLayer",
    "ChainExecutionResult",
    "CorrectionChain",
    "CorrectionContext",
    "LayerResult",
    "LayerSnapshot",
    "LayerStatus",
]
