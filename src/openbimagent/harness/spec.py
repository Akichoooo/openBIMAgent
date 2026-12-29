"""不可变运行规范 RunSpec、运行隔离上下文 RunContext、Run/Attempt 分离与 ExecutionMandate。

覆盖改造清单：
- H-1 RunSpec：不可变运行配置（需求版本、模型 Profile、offline/online、规则包、工具/宿主版本、权限、预算、实验组、随机种子）
- H-2 RunContext：每次运行独立上下文，禁止通过进程级变量共享状态
- H-3 Run / Attempt 分离：重试/恢复生成新 Attempt，不覆盖历史执行记录
- H-8 简化 ExecutionMandate：绑定 Run/Attempt/需求版本/Candidate 哈希/规则版本/预算，子 Agent 仅可收窄不可越权
- P0-5 offline 全链路硬守卫：任何 Provider/VLM 调用前校验 active_run_context 与 offline 作用域
- C-1 真实 Token 计量与动态字节比例校准
"""

from __future__ import annotations

import contextlib
import contextvars
import hashlib
import json
import threading
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


class OfflineModeViolationError(RuntimeError):
    """在 engine=offline 作用域内尝试调用真实网络模型/VLM 时触发的硬阻断异常。"""


class BudgetExceededError(RuntimeError):
    """Run/Attempt 或子 Agent 触发 Token / 调用数 / 费用 / 超时预算上限。"""


class RunLimits(BaseModel):
    """第九节定稿运行上限配置（不可变，可按复杂任务覆写）。"""

    model_config = ConfigDict(frozen=True)

    max_subagent_depth: int = Field(default=1, ge=0, le=1)
    default_active_subagents: int = Field(default=2, ge=1, le=4)
    max_active_subagents: int = Field(default=4, ge=1, le=4)

    max_steps: int = Field(default=20, ge=1, le=60)
    max_steps_complex: int = Field(default=30, ge=1, le=60)
    soft_stagnation_steps: int = Field(default=2, ge=1, le=10)
    hard_stagnation_steps: int = Field(default=4, ge=2, le=12)

    default_repair_rounds: int = Field(default=4, ge=1, le=10)
    max_repair_rounds: int = Field(default=10, ge=1, le=10)
    doom_loop_threshold: int = Field(default=3, ge=2, le=10)
    stop_gate_max_no_progress: int = Field(default=2, ge=1, le=5)

    run_timeout_s: int = Field(default=900, ge=30, le=7200)
    complex_run_timeout_s: int = Field(default=1800, ge=60, le=7200)
    llm_timeout_s: int = Field(default=90, ge=5, le=600)
    vision_timeout_s: int = Field(default=120, ge=10, le=600)
    host_timeout_s: int = Field(default=180, ge=10, le=900)

    max_structured_repairs: int = Field(default=2, ge=0, le=5)

    context_pressure_ratio: float = Field(default=0.80, gt=0.3, le=0.95)
    reserved_output_tokens: int = Field(default=8192, ge=512, le=65536)
    context_safety_margin_tokens: int = Field(default=2048, ge=256, le=16384)

    max_provider_calls: int = Field(default=40, ge=1, le=500)
    max_total_tokens: int = Field(default=200_000, ge=2000, le=5_000_000)
    max_total_tokens_complex: int = Field(default=500_000, ge=5000, le=10_000_000)
    max_cost_usd: float | None = Field(default=None, gt=0.0)
    child_budget_share: float = Field(default=0.35, gt=0.05, le=0.50)

    def effective_step_limit(self, *, complex_task: bool = False) -> int:
        return self.max_steps_complex if complex_task else self.max_steps

    def effective_token_limit(self, *, complex_task: bool = False) -> int:
        return self.max_total_tokens_complex if complex_task else self.max_total_tokens

    def effective_timeout_s(self, *, complex_task: bool = False) -> int:
        return self.complex_run_timeout_s if complex_task else self.run_timeout_s

    def compaction_threshold_tokens(self, context_window: int) -> int:
        """上下文压缩压力线：min(0.80 * window, window - reserved_out - margin)。"""
        window = max(4096, int(context_window))
        ratio_cap = int(window * self.context_pressure_ratio)
        reserve_cap = max(2048, window - self.reserved_output_tokens - self.context_safety_margin_tokens)
        return max(1024, min(ratio_cap, reserve_cap))


class RunSpec(BaseModel):
    """不可变运行规范（H-1）。"""

    model_config = ConfigDict(frozen=True)

    spec_version: Literal["1.0"] = "1.0"
    run_id: str = Field(default_factory=lambda: f"run-{uuid4().hex[:12]}")
    session_id: str = Field(min_length=1, max_length=128)
    requirement_revision: int = Field(default=1, ge=1)
    engine: Literal["model", "offline"] = "model"
    model_profile: str = "official"
    rule_pack_version: str = "municipal_utility@1.2"
    rule_context_sha256: str | None = None
    tool_version: str = "openbimagent-tools@2.0"
    host_version: str = "dual-host-v1.1"
    permission_mode: str = "default"
    complex_task: bool = False
    limits: RunLimits = Field(default_factory=RunLimits)
    experiment_group: str | None = None
    seed: int | None = None
    allow_experience_read: bool = True
    allow_experience_write: bool = True
    created_at: str = Field(default_factory=_utc_now)

    @field_validator("engine", mode="before")
    @classmethod
    def _normalize_engine(cls, value: Any) -> str:
        norm = str(value or "model").strip().lower()
        if norm not in {"model", "offline"}:
            raise ValueError(f"engine 仅支持 model / offline，收到: {value!r}")
        return norm

    def spec_sha256(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))

    def is_offline(self) -> bool:
        return self.engine == "offline"


class RunAttempt(BaseModel):
    """单次运行尝试记录（H-3：重试/恢复新建 Attempt，不覆盖历史）。"""

    model_config = ConfigDict(frozen=True)

    attempt_id: str = Field(default_factory=lambda: f"att-{uuid4().hex[:10]}")
    run_id: str
    attempt_index: int = Field(ge=1)
    parent_attempt_id: str | None = None
    reason: str = "initial"
    status: Literal[
        "running",
        "completed",
        "blocked",
        "failed",
        "cancelled",
        "interrupted",
        "partial",
    ] = "running"
    terminal_reason: str | None = None
    head_event_id: str | None = None
    started_at: str = Field(default_factory=_utc_now)
    ended_at: str | None = None

    def finish(
        self,
        status: Literal["completed", "blocked", "failed", "cancelled", "interrupted", "partial"],
        *,
        terminal_reason: str | None = None,
        head_event_id: str | None = None,
    ) -> "RunAttempt":
        return self.model_copy(
            update={
                "status": status,
                "terminal_reason": terminal_reason,
                "head_event_id": head_event_id if head_event_id is not None else self.head_event_id,
                "ended_at": _utc_now(),
            }
        )


class ExecutionMandate(BaseModel):
    """简化不可变授权对象（H-8）：子 Agent 只能通过 narrow() 收窄，不可越权。"""

    model_config = ConfigDict(frozen=True)

    mandate_id: str = Field(default_factory=lambda: f"mnd-{uuid4().hex[:12]}")
    run_id: str
    attempt_id: str
    requirement_revision: int = Field(ge=1)
    candidate_sha256: str | None = None
    rule_context_sha256: str | None = None
    allowed_actions: tuple[str, ...] = (
        "clarify",
        "retrieve_experience",
        "generate_candidate",
        "deterministic_repair",
        "global_optimize",
        "sandbox_branch",
        "render_views",
        "visual_critic",
        "invoke_subagent",
        "request_human_approval",
        "confirm",
        "export_host",
        "stop",
        "escalate",
    )
    allowed_tools: tuple[str, ...] = (
        "read",
        "write",
        "edit",
        "bash",
        "mcp_call",
        "vision_check",
        "subagent",
        "deliver",
    )
    can_write_host: bool = False
    can_mutate_experience: bool = False
    max_provider_calls: int = Field(default=40, ge=1)
    max_total_tokens: int = Field(default=200_000, ge=1000)
    depth: int = Field(default=0, ge=0, le=1)
    parent_mandate_id: str | None = None
    causation_id: str | None = None
    issued_at: str = Field(default_factory=_utc_now)

    def mandate_sha256(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))

    def is_valid_for(
        self,
        *,
        requirement_revision: int,
        candidate_sha256: str | None = None,
        rule_context_sha256: str | None = None,
        require_candidate_binding: bool = False,
    ) -> tuple[bool, str]:
        if int(requirement_revision) != int(self.requirement_revision):
            return False, (
                f"授权已因需求变更失效（mandate req_rev={self.requirement_revision} "
                f"!= current req_rev={requirement_revision}）"
            )
        if self.candidate_sha256:
            if not candidate_sha256 or self.candidate_sha256 != candidate_sha256:
                return False, "授权绑定的候选哈希已过期或缺失，需针对最新版本重新核验"
        elif require_candidate_binding and candidate_sha256:
            return False, "Run Mandate 未绑定候选哈希（candidate_sha256=None），必须具备匹配当前候选的 CandidateEvidenceReceipt 方可完成"
        if self.rule_context_sha256 and rule_context_sha256 and self.rule_context_sha256 != rule_context_sha256:
            return False, "授权绑定的规范规则包版本已漂移，禁止继续沿用"
        return True, "ok"

    def narrow(
        self,
        *,
        allowed_actions: tuple[str, ...] | None = None,
        allowed_tools: tuple[str, ...] | None = None,
        max_provider_calls: int | None = None,
        max_total_tokens: int | None = None,
        causation_id: str | None = None,
        for_subagent: bool = True,
    ) -> "ExecutionMandate":
        """单调收窄授权：子 Agent 强制 depth=1、禁止写宿主、禁止修改经验状态、禁止再嵌套 subagent。"""
        next_depth = self.depth + 1 if for_subagent else self.depth
        if next_depth > 1:
            raise ValueError("ExecutionMandate 禁止子 Agent 深度超过 1 层")

        parent_actions = set(self.allowed_actions)
        if allowed_actions is not None:
            requested_actions = set(allowed_actions)
            if not requested_actions.issubset(parent_actions):
                extra = sorted(requested_actions - parent_actions)
                raise ValueError(f"ExecutionMandate.narrow 拒绝越权动作: {extra}")
            next_actions = tuple(a for a in self.allowed_actions if a in requested_actions)
        else:
            next_actions = self.allowed_actions

        parent_tools = set(self.allowed_tools)
        if allowed_tools is not None:
            requested_tools = set(allowed_tools)
            if not requested_tools.issubset(parent_tools):
                extra = sorted(requested_tools - parent_tools)
                raise ValueError(f"ExecutionMandate.narrow 拒绝越权工具: {extra}")
            next_tools = tuple(t for t in self.allowed_tools if t in requested_tools)
        else:
            next_tools = self.allowed_tools

        if for_subagent:
            forbidden_child_actions = {"export_host", "confirm", "invoke_subagent"}
            next_actions = tuple(a for a in next_actions if a not in forbidden_child_actions)
            next_tools = tuple(t for t in next_tools if t not in {"subagent", "deliver"})

        next_calls = (
            min(self.max_provider_calls, max(1, int(max_provider_calls)))
            if max_provider_calls is not None
            else max(1, int(self.max_provider_calls * 0.35)) if for_subagent else self.max_provider_calls
        )
        next_tokens = (
            min(self.max_total_tokens, max(1000, int(max_total_tokens)))
            if max_total_tokens is not None
            else max(1000, int(self.max_total_tokens * 0.35)) if for_subagent else self.max_total_tokens
        )
        return ExecutionMandate(
            run_id=self.run_id,
            attempt_id=self.attempt_id,
            requirement_revision=self.requirement_revision,
            candidate_sha256=self.candidate_sha256,
            rule_context_sha256=self.rule_context_sha256,
            allowed_actions=next_actions,
            allowed_tools=next_tools,
            can_write_host=False if for_subagent else self.can_write_host,
            can_mutate_experience=False if for_subagent else self.can_mutate_experience,
            max_provider_calls=next_calls,
            max_total_tokens=next_tokens,
            depth=next_depth,
            parent_mandate_id=self.mandate_id,
            causation_id=causation_id or self.causation_id,
        )


class CandidateEvidenceReceipt(BaseModel):
    """三层凭证第 2 层：候选证据回执（精确绑定候选哈希 + 确定性验证哈希 + 视觉证据哈希）。

    与 Run Mandate（任务级权限与预算）分离：修复迭代合法产生新候选哈希后，由服务端/控制器
    针对新候选重新签发 CandidateEvidenceReceipt，避免“未绑定也能完成”与“正常修复后被旧 Mandate 锁死”的两难。
    """

    model_config = ConfigDict(frozen=True)

    receipt_id: str = Field(default_factory=lambda: f"evr-{uuid4().hex[:12]}")
    run_id: str | None = None
    attempt_id: str | None = None
    requirement_revision: int = Field(ge=1)
    candidate_sha256: str = Field(min_length=8)
    rule_context_sha256: str | None = None
    validation_sha256: str = Field(min_length=8)
    visual_sha256: str | None = None
    deterministic_passed: bool = False
    visual_passed: bool = False
    issued_at: str = Field(default_factory=_utc_now)

    def receipt_sha256(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))

    def is_valid_for(
        self,
        *,
        requirement_revision: int,
        candidate_sha256: str | None,
        validation_sha256: str | None = None,
        visual_sha256: str | None = None,
        rule_context_sha256: str | None = None,
        require_visual: bool = True,
    ) -> tuple[bool, str]:
        if int(requirement_revision) != int(self.requirement_revision):
            return False, (
                f"候选证据回执需求版本失配（receipt req_rev={self.requirement_revision} "
                f"!= current req_rev={requirement_revision}）"
            )
        if not candidate_sha256 or self.candidate_sha256 != candidate_sha256:
            return False, "候选证据回执与当前候选哈希不一致，需针对最新版本重新核验"
        if validation_sha256 and self.validation_sha256 != validation_sha256:
            return False, "候选证据回执与当前确定性校核结果哈希不一致"
        if self.rule_context_sha256 and rule_context_sha256 and self.rule_context_sha256 != rule_context_sha256:
            return False, "候选证据回执与当前规范规则包哈希不一致"
        if not self.deterministic_passed:
            return False, "候选证据回执显示确定性校核未通过"
        if require_visual:
            if not self.visual_passed or not self.visual_sha256:
                return False, "候选证据回执未覆盖通过的视觉复核证据"
            if visual_sha256 and self.visual_sha256 != visual_sha256:
                return False, "候选证据回执与当前视觉复核报告哈希不一致"
        return True, "ok"


class ExportConfirmation(BaseModel):
    """三层凭证第 3 层：人工交付确认凭证（绑定最终修订版、候选哈希、操作人与可选视觉 FAIL 显式豁免）。"""

    model_config = ConfigDict(frozen=True)

    revision: int = Field(ge=1)
    requirement_revision: int = Field(default=1, ge=1)
    candidate_sha256: str = Field(min_length=8)
    validation_sha256: str = Field(min_length=8)
    evidence_receipt_sha256: str | None = None
    visual_sha256: str | None = None
    visual_review: Literal["reviewed", "not_run_acknowledged", "overridden_with_exception"] = "reviewed"
    visual_exception: dict[str, Any] | None = None
    actor: str = Field(min_length=1)
    at: str = Field(default_factory=_utc_now)


@dataclass
class TokenUsage:
    """真实 Token 账本快照（区分输入/输出/缓存/子 Agent）。"""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    subagent_prompt_tokens: int = 0
    subagent_completion_tokens: int = 0
    provider_calls: int = 0
    subagent_provider_calls: int = 0
    estimated_cost_usd: float = 0.0

    @property
    def total_tokens(self) -> int:
        return (
            self.prompt_tokens
            + self.completion_tokens
            + self.subagent_prompt_tokens
            + self.subagent_completion_tokens
        )

    @property
    def total_calls(self) -> int:
        return self.provider_calls + self.subagent_provider_calls

    def to_dict(self) -> dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "cached_tokens": self.cached_tokens,
            "subagent_prompt_tokens": self.subagent_prompt_tokens,
            "subagent_completion_tokens": self.subagent_completion_tokens,
            "total_tokens": self.total_tokens,
            "provider_calls": self.provider_calls,
            "subagent_provider_calls": self.subagent_provider_calls,
            "total_calls": self.total_calls,
            "estimated_cost_usd": round(self.estimated_cost_usd, 6),
        }


class TokenLedger:
    """线程安全的真实 Token 计量器 + UTF-8 字节/Token 动态校准器（C-1）。"""

    def __init__(self, *, max_provider_calls: int, max_total_tokens: int, max_cost_usd: float | None = None) -> None:
        self.max_provider_calls = max(1, int(max_provider_calls))
        self.max_total_tokens = max(1000, int(max_total_tokens))
        self.max_cost_usd = max_cost_usd
        self._lock = threading.Lock()
        self._usage = TokenUsage()
        # 缺省保守口径（中文+JSON 约 2.6 UTF-8 bytes/token），收到真实 usage 后动态平滑校准
        self._bytes_per_token: float = 2.6

    def record(
        self,
        usage: dict[str, Any] | None,
        *,
        is_subagent: bool = False,
        request_utf8_bytes: int | None = None,
        cost_usd: float = 0.0,
        calls: int = 1,
    ) -> TokenUsage:
        usage = usage or {}
        prompt = int(
            usage.get("prompt_tokens")
            or usage.get("input_tokens")
            or usage.get("promptTokenCount")
            or 0
        )
        completion = int(
            usage.get("completion_tokens")
            or usage.get("output_tokens")
            or usage.get("candidatesTokenCount")
            or 0
        )
        cached = int(
            usage.get("cached_tokens")
            or (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
            or usage.get("cache_read_input_tokens")
            or 0
        )
        call_inc = max(0, int(calls))
        with self._lock:
            if is_subagent:
                self._usage.subagent_prompt_tokens += max(0, prompt)
                self._usage.subagent_completion_tokens += max(0, completion)
                self._usage.subagent_provider_calls += call_inc
            else:
                self._usage.prompt_tokens += max(0, prompt)
                self._usage.completion_tokens += max(0, completion)
                self._usage.provider_calls += call_inc
            self._usage.cached_tokens += max(0, cached)
            self._usage.estimated_cost_usd += max(0.0, float(cost_usd))
            if request_utf8_bytes and prompt >= 64:
                observed = request_utf8_bytes / float(prompt)
                # 限幅避免异常响应污染校准因子
                observed = max(1.0, min(6.0, observed))
                self._bytes_per_token = 0.7 * self._bytes_per_token + 0.3 * observed
            return TokenUsage(**self._usage.__dict__)

    def estimate_tokens_for_bytes(self, utf8_bytes: int) -> int:
        with self._lock:
            ratio = self._bytes_per_token
        return max(1, int(utf8_bytes / max(1.0, ratio)))

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            snap = self._usage.to_dict()
            snap["max_provider_calls"] = self.max_provider_calls
            snap["max_total_tokens"] = self.max_total_tokens
            snap["remaining_calls"] = max(0, self.max_provider_calls - self._usage.total_calls)
            snap["remaining_tokens"] = max(0, self.max_total_tokens - self._usage.total_tokens)
            snap["bytes_per_token_calibrated"] = round(self._bytes_per_token, 3)
            if self.max_cost_usd is not None:
                snap["max_cost_usd"] = self.max_cost_usd
            return snap

    def check_budget(self) -> None:
        with self._lock:
            if self._usage.total_calls >= self.max_provider_calls:
                raise BudgetExceededError(
                    f"Provider 调用次数已达上限 ({self._usage.total_calls}/{self.max_provider_calls})"
                )
            if self._usage.total_tokens >= self.max_total_tokens:
                raise BudgetExceededError(
                    f"Token 消耗已达上限 ({self._usage.total_tokens}/{self.max_total_tokens})"
                )
            if self.max_cost_usd is not None and self._usage.estimated_cost_usd >= self.max_cost_usd:
                raise BudgetExceededError(
                    f"费用消耗已达上限 (${self._usage.estimated_cost_usd:.4f}/${self.max_cost_usd:.4f})"
                )


@dataclass
class RunContext:
    """单次 Run 的独立隔离上下文（H-2），禁止跨运行共享可变状态。"""

    spec: RunSpec
    attempt: RunAttempt
    mandate: ExecutionMandate
    ledger: TokenLedger
    cancel_event: threading.Event = field(default_factory=threading.Event)
    started_monotonic: float = field(default_factory=time.monotonic)
    attempts_history: list[RunAttempt] = field(default_factory=list)
    gate_receipts: list[dict[str, Any]] = field(default_factory=list)
    progress_ledger: dict[str, Any] = field(default_factory=dict)
    _lock: threading.RLock = field(default_factory=threading.RLock, repr=False)

    @classmethod
    def create(
        cls,
        spec: RunSpec,
        *,
        candidate_sha256: str | None = None,
        can_write_host: bool = False,
        can_mutate_experience: bool = False,
        cancel_event: threading.Event | None = None,
    ) -> "RunContext":
        attempt = RunAttempt(run_id=spec.run_id, attempt_index=1, reason="initial")
        token_cap = spec.limits.effective_token_limit(complex_task=spec.complex_task)
        mandate = ExecutionMandate(
            run_id=spec.run_id,
            attempt_id=attempt.attempt_id,
            requirement_revision=spec.requirement_revision,
            candidate_sha256=candidate_sha256,
            rule_context_sha256=spec.rule_context_sha256,
            can_write_host=can_write_host,
            can_mutate_experience=can_mutate_experience,
            max_provider_calls=spec.limits.max_provider_calls,
            max_total_tokens=token_cap,
        )
        ledger = TokenLedger(
            max_provider_calls=spec.limits.max_provider_calls,
            max_total_tokens=token_cap,
            max_cost_usd=spec.limits.max_cost_usd,
        )
        return cls(
            spec=spec,
            attempt=attempt,
            mandate=mandate,
            ledger=ledger,
            cancel_event=cancel_event or threading.Event(),
            attempts_history=[attempt],
        )

    def start_new_attempt(
        self,
        *,
        reason: str = "resume",
        requirement_revision: int | None = None,
        candidate_sha256: str | None = None,
        reauthorization_token: str | None = None,
        authorized_by: str | None = None,
    ) -> RunAttempt:
        """H-3 + P0-7：重试/恢复产生新 Attempt，保留历史，不覆写旧 Attempt。

        重要安全边界：新 Attempt 不等于新授权！若尝试改绑 ``requirement_revision`` 或
        已锁定的 ``candidate_sha256``，必须提供非空的人工重新授权凭证
        （``reauthorization_token`` + ``authorized_by``），否则 fail-closed 拒绝。
        """
        with self._lock:
            req_changed = (
                requirement_revision is not None
                and int(requirement_revision) != int(self.mandate.requirement_revision)
            )
            cand_changed = (
                candidate_sha256 is not None
                and self.mandate.candidate_sha256 is not None
                and str(candidate_sha256) != str(self.mandate.candidate_sha256)
            )
            if (req_changed or cand_changed) and (
                not str(reauthorization_token or "").strip() or not str(authorized_by or "").strip()
            ):
                raise PermissionError(
                    "新 Attempt 不得在缺少人工重新授权凭证（reauthorization_token + authorized_by）"
                    "的情况下改绑 requirement_revision 或 candidate_sha256（P0-7/H-8）。"
                )
            prev = self.attempt
            next_index = len(self.attempts_history) + 1
            new_attempt = RunAttempt(
                run_id=self.spec.run_id,
                attempt_index=next_index,
                parent_attempt_id=prev.attempt_id,
                reason=reason,
            )
            self.attempt = new_attempt
            self.attempts_history.append(new_attempt)
            self.mandate = self.mandate.model_copy(
                update={
                    "mandate_id": f"mnd-{uuid4().hex[:12]}",
                    "attempt_id": new_attempt.attempt_id,
                    "requirement_revision": int(requirement_revision)
                    if requirement_revision is not None
                    else self.mandate.requirement_revision,
                    "candidate_sha256": candidate_sha256
                    if candidate_sha256 is not None
                    else self.mandate.candidate_sha256,
                    "issued_at": _utc_now(),
                }
            )
            return new_attempt

    def elapsed_s(self) -> float:
        return max(0.0, time.monotonic() - self.started_monotonic)

    def check_deadline(self) -> None:
        limit = self.spec.limits.effective_timeout_s(complex_task=self.spec.complex_task)
        if self.elapsed_s() >= limit:
            raise BudgetExceededError(f"单次运行已超过总时间上限 ({int(self.elapsed_s())}s/{limit}s)")

    def record_gate_receipt(self, receipt: dict[str, Any]) -> None:
        with self._lock:
            self.gate_receipts.append(dict(receipt))

    def update_progress_ledger(self, **fields: Any) -> dict[str, Any]:
        with self._lock:
            self.progress_ledger.update(fields)
            self.progress_ledger["updated_at"] = _utc_now()
            self.progress_ledger["budget"] = self.ledger.snapshot()
            return dict(self.progress_ledger)


_ACTIVE_RUN_CONTEXT: contextvars.ContextVar[RunContext | None] = contextvars.ContextVar(
    "openbimagent_active_run_context", default=None
)
_OFFLINE_ENGINE_ACTIVE: contextvars.ContextVar[bool] = contextvars.ContextVar(
    "openbimagent_offline_engine_active", default=False
)


def active_run_context() -> RunContext | None:
    return _ACTIVE_RUN_CONTEXT.get()


@contextlib.contextmanager
def run_context_scope(ctx: RunContext) -> Iterator[RunContext]:
    """将 RunContext 绑定到当前协程/线程上下文；若 spec.engine=offline 自动激活离线硬隔离。"""
    tok_ctx = _ACTIVE_RUN_CONTEXT.set(ctx)
    tok_off = _OFFLINE_ENGINE_ACTIVE.set(ctx.spec.is_offline() or _OFFLINE_ENGINE_ACTIVE.get())
    try:
        yield ctx
    finally:
        _OFFLINE_ENGINE_ACTIVE.reset(tok_off)
        _ACTIVE_RUN_CONTEXT.reset(tok_ctx)


@contextlib.contextmanager
def offline_engine_scope(enabled: bool = True) -> Iterator[None]:
    """显式 offline 作用域：即使环境存在真实 API Key，任何模型/VLM 外网调用都会被确定性阻断。"""
    tok = _OFFLINE_ENGINE_ACTIVE.set(bool(enabled))
    try:
        yield
    finally:
        _OFFLINE_ENGINE_ACTIVE.reset(tok)


def assert_online_provider_allowed(caller: str = "provider") -> None:
    """P0-5 统一入口守卫：offline 模式严禁任何真实 Provider / VLM 调用。"""
    ctx = _ACTIVE_RUN_CONTEXT.get()
    if _OFFLINE_ENGINE_ACTIVE.get() or (ctx is not None and ctx.spec.is_offline()):
        run_info = f" (run_id={ctx.spec.run_id}, group={ctx.spec.experiment_group})" if ctx else ""
        raise OfflineModeViolationError(
            f"engine=offline 严禁调用真实模型接口 [{caller}]{run_info}；"
            "已按 fail-closed 拦截以保障离线实验零污染。"
        )
    if ctx is not None:
        ctx.check_deadline()
        ctx.ledger.check_budget()
