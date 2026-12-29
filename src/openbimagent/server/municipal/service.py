"""统一应用服务入口 MunicipalApplicationService 与 FastAPI Harness/Projection 路由。

位于顶层 `server/municipal` 包，彻底消除 `harness ↔ server` 包级循环依赖：
- H-4 统一应用入口：API、Chat、Workbench、CLI 共用 MunicipalApplicationService；
- M-3 ~ M-8 市政主链 SubagentRuntime 协调器：强制传递收窄 ExecutionMandate、共享父级预算与父级取消信号；
- U-1 / U-2 统一 RunProjection：按当前有效分支读取，读取失败显式返回 UNKNOWN / read_errors，绝不静默伪装空态；
- Phase 4 建模精度服务端点：通过多态 DomainEngineRegistry 调度全局 MILP、Best-of-N 沙箱分叉、动态水力、
  2D 剖面问答、旧锁复核与 ExperienceService S1→S2 人工确认门禁。
"""

from __future__ import annotations

import importlib.util
import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request

from openbimagent.harness.experience import ExperienceService
from openbimagent.harness.gate_chain import GateChain
from openbimagent.harness.gates import build_gate_status_rail, summarize_gate_interceptions
from openbimagent.harness.policy import (
    IntentReceiptLedger,
    PolicyEngine,
    RunController,
    fork_sandbox_candidates,
)
from openbimagent.harness.projection import project_run
from openbimagent.harness.spec import ExecutionMandate, RunContext
from openbimagent.ports.domain_engines import DomainEngineRegistry
from openbimagent.server.paths import WorkflowError, _sessions_dir, get_or_create_workflow_store


class HighsMilpOptimizerAdapter:
    name = "scipy.highs.milp"

    def is_available(self) -> bool:
        return importlib.util.find_spec("scipy") is not None

    def optimize(
        self,
        candidate: dict[str, Any],
        *,
        locked_paths: list[str] | tuple[str, ...] = (),
        allow_tier2_encasement: bool = False,
        max_burial_depth_m: float = 12.0,
        max_drop_height_m: float = 2.0,
    ) -> Any:
        from openbimagent.utility.global_optimizer import optimize_municipal_network_globally

        return optimize_municipal_network_globally(
            candidate,
            locked_paths=locked_paths,
            allow_tier2_encasement=allow_tier2_encasement,
            max_burial_depth_m=max_burial_depth_m,
            max_drop_height_m=max_drop_height_m,
        )


class BuiltinGraduallyVariedHydraulicAdapter:
    name = "builtin_gradually_varied_hydraulic"

    def is_available(self) -> bool:
        return True

    def verify(
        self,
        candidate: dict[str, Any],
        *,
        segment_flows_m3_s: dict[str, float] | None = None,
        default_flow_m3_s: float = 0.015,
        manning_n: float = 0.013,
        work_dir: Path | None = None,
    ) -> Any:
        from openbimagent.utility.swmm_hydraulic import run_dynamic_hydraulic_verification

        return run_dynamic_hydraulic_verification(
            candidate,
            segment_flows_m3_s=segment_flows_m3_s,
            default_flow_m3_s=default_flow_m3_s,
            manning_n=manning_n,
            work_dir=work_dir,
        )


class PySwmmHydraulicAdapter(BuiltinGraduallyVariedHydraulicAdapter):
    name = "epa_swmm5_pyswmm_dynwave"

    def is_available(self) -> bool:
        return importlib.util.find_spec("pyswmm") is not None


class IfcTesterIdsValidatorAdapter:
    name = "ifctester_official"

    def is_available(self) -> bool:
        return importlib.util.find_spec("ifctester") is not None

    def validate(self, ifc_path: Path, ids_path: Path) -> dict[str, Any]:
        from openbimagent.deliver.ifc_fittings import validate_ids_with_ifctester

        return validate_ids_with_ifctester(ifc_path, ids_path)


class BuiltinIdsSubsetValidatorAdapter:
    name = "builtin_ids_1_0_subset"

    def is_available(self) -> bool:
        return True

    def validate(self, ifc_path: Path, ids_path: Path) -> dict[str, Any]:
        from openbimagent.deliver.ifc_fittings import validate_ids_with_ifctester

        return validate_ids_with_ifctester(ifc_path, ids_path)


def build_default_domain_engines() -> DomainEngineRegistry:
    """装配默认市政领域引擎注册表（高层装配，保持 ports 包纯洁无反向依赖）。"""
    reg = DomainEngineRegistry.default()
    reg.optimizers.register(HighsMilpOptimizerAdapter(), priority=20)
    reg.hydraulics.register(PySwmmHydraulicAdapter(), priority=10)
    reg.hydraulics.register(BuiltinGraduallyVariedHydraulicAdapter(), priority=50)
    reg.ids_validators.register(IfcTesterIdsValidatorAdapter(), priority=10)
    reg.ids_validators.register(BuiltinIdsSubsetValidatorAdapter(), priority=50)
    return reg


class MunicipalApplicationService:
    """统一市政应用服务门面（构造注入，零进程级隐式共享状态）。"""

    def __init__(
        self,
        *,
        sessions_dir: Path | None = None,
        workflow_store: Any | None = None,
        experience_service: ExperienceService | None = None,
        intent_ledger: IntentReceiptLedger | None = None,
        policy_engine: PolicyEngine | None = None,
        gate_chain: GateChain | None = None,
        domain_engines: DomainEngineRegistry | None = None,
        run_registry: Any | None = None,
        subagent_runtime: Any | None = None,
        llm_chat_fn: Any | None = None,
    ) -> None:
        self._sessions_root = Path(sessions_dir) if sessions_dir is not None else None
        self._workflow_store = workflow_store
        self._experience_service = experience_service
        self._intent_ledger = intent_ledger
        self.policy_engine = policy_engine or PolicyEngine()
        self.gate_chain = gate_chain or GateChain.default_municipal_chain()
        self.domain_engines = domain_engines if domain_engines is not None else build_default_domain_engines()
        self._run_registry = run_registry
        self.controller = RunController(policy_engine=self.policy_engine)
        self._subagent_runtime = subagent_runtime
        self._llm_chat_fn = llm_chat_fn

    @property
    def sessions_dir(self) -> Path:
        return self._sessions_root if self._sessions_root is not None else _sessions_dir()

    @property
    def workflow_store(self) -> Any:
        if self._workflow_store is not None:
            return self._workflow_store
        return get_or_create_workflow_store()

    @property
    def experience_service(self) -> ExperienceService:
        if self._experience_service is not None:
            return self._experience_service
        return ExperienceService(
            self.sessions_dir / "municipal" / "_experience_store",
            task_verifier=self.workflow_store.get,
        )

    @property
    def intent_ledger(self) -> IntentReceiptLedger:
        if self._intent_ledger is not None:
            return self._intent_ledger
        return IntentReceiptLedger(self.sessions_dir / "municipal")

    def get_subagent_runtime(self, *, run_context: RunContext | None = None) -> Any:
        """M-3：按需初始化并复用 LocalSubagentRuntime，显式绑定 RunContext 与父级取消信号。"""
        if self._subagent_runtime is None:
            from openbimagent.orchestrator.runtime import AGENTS_DIR, LocalSubagentRuntime

            self._subagent_runtime = LocalSubagentRuntime(
                sessions_dir=self.sessions_dir,
                artifacts_dir=self.sessions_dir / "artifacts",
                agents_dir=AGENTS_DIR,
                run_context=run_context,
                parent_cancel_event=run_context.cancel_event if run_context is not None else None,
            )
        return self._subagent_runtime

    def dispatch_subagent_task(
        self,
        *,
        parent_ctx: RunContext,
        role: str,
        objective: str,
        session_id: str,
        allowed_actions: tuple[str, ...] = ("render_views", "visual_critic", "sandbox_branch"),
        background: bool = False,
        timeout_s: float | None = None,
    ) -> dict[str, Any]:
        """M-3 ~ M-8：以强制收窄的 ExecutionMandate 通过 SubagentRuntime + ToolGateway 派发隔离任务。"""
        from openbimagent.core.ports import build_subagent_request
        from openbimagent.session.store import SessionStore

        child_mandate: ExecutionMandate = parent_ctx.mandate.narrow(
            allowed_actions=allowed_actions,
            for_subagent=True,
            causation_id=f"{parent_ctx.spec.run_id}:{parent_ctx.attempt.attempt_id}",
        )
        runtime = self.get_subagent_runtime(run_context=parent_ctx)
        parent_path = self.sessions_dir / f"{session_id}.jsonl"
        parent_path.parent.mkdir(parents=True, exist_ok=True)
        parent_session = SessionStore(parent_path)
        req = build_subagent_request(
            role=role,
            task=objective,
            parent_session_id=session_id,
            execution_mode="background" if background else "foreground",
            context_summary=json.dumps(
                {
                    "mandate_id": child_mandate.mandate_id,
                    "run_id": child_mandate.run_id,
                    "requirement_revision": child_mandate.requirement_revision,
                    "candidate_sha256": child_mandate.candidate_sha256,
                    "can_write_host": False,
                    "max_tokens": child_mandate.max_total_tokens,
                },
                ensure_ascii=False,
            ),
        )
        if background:
            handle = runtime.submit(
                req,
                parent_session=parent_session,
                mandate=child_mandate,
                parent_ctx=parent_ctx,
                parent_cancel_event=parent_ctx.cancel_event,
            )
            return {
                "mode": "background",
                "request_id": handle.request_id,
                "status": str(handle.status.value if hasattr(handle.status, "value") else handle.status),
                "mandate": child_mandate.model_dump(mode="json"),
            }
        envelope = runtime.run(
            req,
            parent_session=parent_session,
            mandate=child_mandate,
            parent_ctx=parent_ctx,
            parent_cancel_event=parent_ctx.cancel_event,
        )
        return {
            "mode": "foreground",
            "request_id": envelope.request_id,
            "status": str(envelope.status.value if hasattr(envelope.status, "value") else envelope.status),
            "summary": envelope.summary,
            "usage": dict(getattr(envelope, "usage", None) or {}),
            "artifacts": [a.model_dump(mode="json") for a in getattr(envelope, "artifacts", ())],
            "mandate": child_mandate.model_dump(mode="json"),
        }

    def get_projection(self, session_id: str) -> dict[str, Any]:
        """U-1 / U-2：编译该会话的统一 RunProjection（按活跃分支读取；任何读取异常显式落入 read_errors）。"""
        from openbimagent.session.store import SessionStore
        from openbimagent.vision.municipal import compute_clash_normal_nbv

        read_errors: list[dict[str, str]] = []
        session_path = self.sessions_dir / f"{session_id}.jsonl"
        events: list[Any] = []
        if session_path.is_file():
            try:
                events = [e.model_dump(mode="json") for e in SessionStore(session_path).get_event_chain()]
            except Exception as exc:
                read_errors.append({"source": "session_events", "error": str(exc)[:300]})

        municipal_state = None
        try:
            municipal_state = self.workflow_store.get(session_id)
        except Exception as exc:
            read_errors.append({"source": "municipal_state", "error": str(exc)[:300]})

        active_run = None
        try:
            if self._run_registry is not None:
                active_run = self._run_registry.snapshot(session_id)
            else:
                from openbimagent.server.runs import _get_run_snapshot

                active_run = _get_run_snapshot(session_id)
        except Exception as exc:
            read_errors.append({"source": "active_run", "error": str(exc)[:300]})

        approvals: list[dict[str, Any]] = []
        try:
            from openbimagent.server.approvals import list_pending_approvals

            approvals = list_pending_approvals(session_id)
        except Exception as exc:
            read_errors.append({"source": "approvals", "error": str(exc)[:300]})

        questions: list[dict[str, Any]] = []
        try:
            from openbimagent.server.questions import list_pending_questions

            questions = list_pending_questions(session_id)
        except Exception as exc:
            read_errors.append({"source": "questions", "error": str(exc)[:300]})

        return project_run(
            events,
            session_id=session_id,
            municipal_state=municipal_state,
            active_run=active_run,
            approvals=approvals,
            questions=questions,
            nbv_resolver=compute_clash_normal_nbv,
            read_errors=read_errors,
        )

    def get_policy_and_gates(self, session_id: str, *, offline: bool = False) -> dict[str, Any]:
        state = self.workflow_store.get(session_id)
        policy = self.policy_engine.evaluate(state, offline=offline)
        receipts = list((state or {}).get("gate_receipts") or [])
        return {
            "session_id": session_id,
            "policy": policy.model_dump(mode="json"),
            "gate_rail": build_gate_status_rail(state, receipts),
            "gate_receipts": receipts[-30:],
            "gate_interceptions": summarize_gate_interceptions(receipts),
        }

    def optimize_global(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        state = self.workflow_store.get(session_id)
        if not state:
            raise WorkflowError("请先保存管网条件。", 404)
        locked_paths = [
            str(item.get("path"))
            for item in (state.get("locks") or [])
            if isinstance(item, dict) and item.get("path")
        ]
        optimizer = self.domain_engines.optimizers.resolve(preferred=body.get("optimizer"))
        result = optimizer.optimize(
            state["candidate"],
            locked_paths=locked_paths,
            allow_tier2_encasement=bool(body.get("allow_tier2_encasement", False)),
            max_burial_depth_m=float(body.get("max_burial_depth_m", 12.0)),
            max_drop_height_m=float(body.get("max_drop_height_m", 2.0)),
        )
        return result.model_dump(mode="json") if hasattr(result, "model_dump") else dict(result)

    def run_sandbox_branching(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from openbimagent.utility.candidate_cost import compute_engineering_cost

        state = self.workflow_store.get(session_id)
        if not state:
            raise WorkflowError("请先保存管网条件。", 404)
        raw_branches = body.get("branches")
        branches: list[tuple[str, list[dict[str, Any]]]] = []
        if isinstance(raw_branches, list) and raw_branches:
            for idx, item in enumerate(raw_branches):
                if isinstance(item, dict):
                    branches.append((str(item.get("strategy") or f"branch-{idx + 1}"), list(item.get("patches") or [])))
        else:
            from openbimagent.server.municipal_actions import propose_repairs

            det_patches = propose_repairs(deepcopy(state))
            if det_patches:
                branches.append(("deterministic_cegis", det_patches))
            locked_paths = [str(item.get("path")) for item in (state.get("locks") or []) if isinstance(item, dict) and item.get("path")]
            optimizer = self.domain_engines.optimizers.resolve(preferred=body.get("optimizer"))
            glob = optimizer.optimize(state["candidate"], locked_paths=locked_paths)
            glob_feasible = bool(getattr(glob, "feasible", False) if not isinstance(glob, dict) else glob.get("feasible"))
            glob_patches = getattr(glob, "patches", []) if not isinstance(glob, dict) else (glob.get("patches") or [])
            if glob_feasible and glob_patches:
                branches.append(("global_milp_optimal", list(glob_patches)))
        return fork_sandbox_candidates(
            state,
            validator=self.workflow_store.validator,
            branches=branches,
            cost_evaluator=compute_engineering_cost,
        )

    def run_hydraulic_check(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        state = self.workflow_store.get(session_id)
        if not state:
            raise WorkflowError("请先保存管网条件。", 404)
        out_dir = self.sessions_dir / "municipal" / session_id / "hydraulics"
        engine = self.domain_engines.hydraulics.resolve(preferred=body.get("hydraulic_engine"))
        report = engine.verify(
            state["candidate"],
            segment_flows_m3_s=body.get("segment_flows_m3_s"),
            default_flow_m3_s=float(body.get("default_flow_m3_s", 0.015)),
            manning_n=float(body.get("manning_n", 0.013)),
            work_dir=out_dir,
        )
        return report.model_dump(mode="json") if hasattr(report, "model_dump") else dict(report)

    def prepare_visual_qa(self, session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        from openbimagent.vision.municipal_qa import generate_verification_questions, render_clash_cross_section_2d

        state = self.workflow_store.get(session_id)
        if not state:
            raise WorkflowError("请先保存管网条件。", 404)
        questions = generate_verification_questions(
            state["candidate"],
            state.get("validation"),
            requirement_brief=state.get("requirement_brief"),
        )
        section_meta = None
        if body.get("render_section", True):
            out_png = self.sessions_dir / "municipal" / session_id / f"cross_section_r{state.get('revision', 1)}.png"
            try:
                section_meta = render_clash_cross_section_2d(
                    state["candidate"],
                    out_png,
                    segment_id=body.get("segment_id"),
                    obstacle_id=body.get("obstacle_id"),
                )
            except Exception as exc:
                section_meta = {"error": str(exc)}
        return {
            "session_id": session_id,
            "revision": state.get("revision"),
            "questions": [q.model_dump(mode="json") for q in questions],
            "cross_section_2d": section_meta,
        }

    @staticmethod
    def _parse_llm_action_proposal(raw_text: str) -> dict[str, Any]:
        """解析模型返回的结构化动作 JSON（剥离可选 Markdown 代码块围栏，严禁启发式猜测）。"""
        text = str(raw_text or "").strip()
        if text.startswith("```"):
            lines = text.splitlines()
            if lines and lines[0].startswith("```"):
                lines = lines[1:]
            if lines and lines[-1].strip().startswith("```"):
                lines = lines[:-1]
            text = "\n".join(lines).strip()
        obj = json.loads(text)
        if not isinstance(obj, dict) or not isinstance(obj.get("action"), str) or not obj["action"].strip():
            raise ValueError("结构化动作 JSON 必须为包含非空字符串字段 action 的对象")
        args = obj.get("args")
        if args is not None and not isinstance(args, dict):
            raise ValueError("结构化动作 JSON 字段 args 必须为对象")
        return {
            "action": obj["action"].strip(),
            "args": dict(args or {}),
            "rationale": str(obj.get("rationale") or "").strip(),
            "expected_outcome": str(obj.get("expected_outcome") or "").strip(),
            "evidence_refs": list(obj.get("evidence_refs") or []),
        }

    def run_controlled_refinement(
        self,
        session_id: str,
        body: dict[str, Any],
    ) -> dict[str, Any]:
        """生产主链受控自治入口：经 RunController → PolicyEngine → GateChain → ToolGateway 驱动市政修复。

        决策模式 fail-closed 规则：
        - ``engine="model"`` 且未显式要求 ``mode="deterministic"``：必须调用已配置真实模型在
          ``PolicyEngine.allowed_actions`` 合法空间内自主决策（``decision_mode="llm_autonomous"``）；
          若未配置模型 API Key，直接 422 失败关闭，严禁静默用确定性脚本冒充模型决策。
        - ``engine="offline"`` 或显式 ``mode="deterministic"``：运行确定性受控脚本并显式标注
          ``decision_mode="deterministic_script"``。
        """
        from openbimagent.harness.policy import ToolGateway, build_cache_friendly_agent_prompt
        from openbimagent.harness.spec import RunContext, RunSpec
        from openbimagent.server.municipal_actions import check_visual, propose_repairs

        state = self.workflow_store.get(session_id)
        if not state:
            raise WorkflowError("请先保存管网条件。", 404)
        engine = "offline" if str(body.get("engine") or "").strip().lower() == "offline" else "model"
        mode = str(body.get("mode") or "").strip().lower()
        use_deterministic = engine == "offline" or mode == "deterministic"

        chat_callable = self._llm_chat_fn
        if not use_deterministic and chat_callable is None:
            from openbimagent.server.workbench_llm import workbench_registry

            reg = workbench_registry()
            if reg is None:
                raise WorkflowError(
                    "未配置可用模型 API Key，拒绝以确定性脚本冒充模型自主决策（fail-closed）；"
                    "离线或纯确定性修复请显式指定 engine='offline' 或 mode='deterministic'。",
                    422,
                )
            def _reg_chat(messages: list[dict[str, Any]], cancel_event: Any) -> dict[str, Any]:
                return reg.chat("planner", messages, cancel_event=cancel_event)

            chat_callable = _reg_chat

        spec = RunSpec(
            session_id=session_id,
            requirement_revision=int(state.get("requirement_revision", 1)),
            engine=engine,  # type: ignore[arg-type]
            rule_context_sha256=(state.get("validation") or {}).get("rule_context_sha256"),
        )
        # Run Mandate（第 1 层）不锁死初始候选哈希；每次经门禁核验后的新候选由 CandidateEvidenceReceipt（第 2 层）精确绑定
        ctx = RunContext.create(
            spec,
            candidate_sha256=None,
            can_write_host=False,
        )
        gw = ToolGateway(run_context=ctx)
        goal_text = str(body.get("goal") or state.get("requirement_brief") or "市政管网受控合规修复")
        decision_mode = "deterministic_script" if use_deterministic else "llm_autonomous"

        if use_deterministic:
            def _propose(cur_state: dict[str, Any], policy: Any, step: int) -> dict[str, Any]:
                if not (cur_state.get("validation") or {}).get("executable"):
                    if step == 1 and "deterministic_repair" in policy.allowed_actions:
                        return {"action": "deterministic_repair", "rationale": "确定性 CEGIS 修复阻断违规"}
                    if "global_optimize" in policy.allowed_actions:
                        return {"action": "global_optimize", "rationale": "尝试 HiGHS MILP 全局高程/坡度/跌水联合优化"}
                if "visual_critic" in policy.allowed_actions and not cur_state.get("visual") and not body.get("skip_visual", False):
                    return {"action": "visual_critic", "rationale": "执行跨模态视觉核验"}
                return {"action": "stop", "rationale": "申请由统一完成门裁决是否达到完成条件"}
        else:
            static_prefix = (
                "你是 openBIMAgent 市政工程受控自主决策主 Agent。\n"
                "你只能在 allowed_actions 中选择下一步动作，工程正确性与完成判定由确定性门禁强制裁决。\n"
                "必须且只能输出严格 JSON 对象，禁止额外文本："
                '{"action": "<allowed_action>", "args": {}, "rationale": "<工程依据>", "expected_outcome": "<预期结果>"}。'
            )

            def _propose(cur_state: dict[str, Any], policy: Any, step: int) -> dict[str, Any]:
                sys_prompt, frame = build_cache_friendly_agent_prompt(
                    static_system_prefix=static_prefix,
                    goal=goal_text,
                    municipal_state=cur_state,
                    policy=policy,
                    run_context=ctx,
                )
                messages: list[dict[str, Any]] = [
                    {"role": "system", "content": sys_prompt},
                    {"role": "user", "content": json.dumps({"step": step, "state_frame": frame}, ensure_ascii=False)},
                ]
                max_attempts = int(ctx.spec.limits.max_structured_repairs) + 1
                last_err = ""
                for attempt_idx in range(max_attempts):
                    resp = chat_callable(messages, ctx.cancel_event)
                    if isinstance(resp, dict) and resp.get("aborted"):
                        raise RuntimeError(f"模型调用已中止：{resp.get('abort_reason') or 'aborted'}")
                    choices = resp.get("choices") if isinstance(resp, dict) else None
                    msg = (choices[0].get("message") or {}) if isinstance(choices, list) and choices else {}
                    content = str(msg.get("content") or "")
                    try:
                        return self._parse_llm_action_proposal(content)
                    except Exception as exc:
                        last_err = str(exc)
                        if attempt_idx + 1 < max_attempts:
                            messages.append({"role": "assistant", "content": content})
                            messages.append(
                                {
                                    "role": "user",
                                    "content": (
                                        f"输出不是合法动作 JSON（{last_err}）。请严格仅输出包含 action/args/rationale/"
                                        f"expected_outcome 的 JSON，且 action 必须取自 {list(policy.allowed_actions)}。"
                                    ),
                                }
                            )
                raise ValueError(f"模型连续 {max_attempts} 次未返回合法结构化动作 JSON（fail-closed）：{last_err}")

        def _execute(action: str, _args: dict[str, Any], cur_state: dict[str, Any]) -> dict[str, Any]:
            if action == "deterministic_repair":
                patches = propose_repairs(deepcopy(cur_state))
                if patches:
                    res = self.workflow_store.iterative_refine(
                        session_id,
                        {"skip_visual": True},
                        repair_proposer=lambda _s: patches,
                        visual_checker=None,
                        max_rounds=1,
                    )
                    return deepcopy(res["state"])
            elif action == "global_optimize":
                opt = self.optimize_global(session_id, _args)
                opt_patches = list((opt.get("result") or {}).get("patches") or [])
                if opt_patches:
                    res = self.workflow_store.iterative_refine(
                        session_id,
                        {"skip_visual": True},
                        repair_proposer=lambda _s: opt_patches,
                        visual_checker=None,
                        max_rounds=1,
                    )
                    return deepcopy(res["state"])
            elif action == "visual_critic":
                out_dir = self.sessions_dir / "municipal" / session_id / f"ctrl-vis-r{cur_state.get('revision', 1)}"
                report = check_visual(cur_state, out_dir)
                cur_state["visual"] = report
            return cur_state

        result = self.controller.run_controlled_loop(
            ctx=ctx,
            goal=goal_text,
            initial_state=deepcopy(state),
            propose_action=_propose,
            execute_action=_execute,
            gateway=gw,
        )
        return {**result, "decision_mode": decision_mode}


def add_harness_routes(app: FastAPI, *, container: Any | None = None) -> MunicipalApplicationService:
    """将统一应用服务与 Projection / Policy / 建模精度 / 经验门禁端点挂载到 FastAPI。"""
    resolved_container = container or getattr(app.state, "container", None)
    service = (
        resolved_container.municipal_service
        if resolved_container is not None and getattr(resolved_container, "municipal_service", None) is not None
        else MunicipalApplicationService()
    )
    app.state.municipal_service = service
    try:
        service.intent_ledger.reconcile_orphaned_intents()
    except Exception:
        pass

    def _safe(fn: Any, *args: Any, **kwargs: Any) -> Any:
        try:
            return fn(*args, **kwargs)
        except WorkflowError as exc:
            raise HTTPException(exc.status, detail=str(exc)) from exc
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, detail=str(exc)) from exc

    @app.get("/api/v1/sessions/{session_id}/projection", tags=["Harness"])
    def get_session_projection(session_id: str) -> dict[str, Any]:
        return _safe(service.get_projection, session_id)

    @app.get("/api/v1/municipal/{session_id}/policy", tags=["Harness"])
    def get_municipal_policy(session_id: str, offline: bool = False) -> dict[str, Any]:
        return _safe(service.get_policy_and_gates, session_id, offline=offline)

    @app.post("/api/v1/municipal/{session_id}/locks/reconfirm", tags=["Municipal workbench"])
    def reconfirm_municipal_locks(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        state = _safe(service.workflow_store.reconfirm_locks, session_id, body)
        return {"state": state}

    @app.post("/api/v1/municipal/{session_id}/optimize-global", tags=["Municipal workbench"])
    def optimize_municipal_global(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return _safe(service.optimize_global, session_id, body)

    @app.post("/api/v1/municipal/{session_id}/sandbox-branch", tags=["Municipal workbench"])
    def sandbox_branch_municipal(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return _safe(service.run_sandbox_branching, session_id, body)

    @app.post("/api/v1/municipal/{session_id}/hydraulic-check", tags=["Municipal workbench"])
    def hydraulic_check_municipal(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return _safe(service.run_hydraulic_check, session_id, body)

    @app.post("/api/v1/municipal/{session_id}/visual-qa", tags=["Municipal workbench"])
    def visual_qa_municipal(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return _safe(service.prepare_visual_qa, session_id, body)

    @app.post("/api/v1/municipal/{session_id}/controlled-refine", tags=["Harness"])
    def controlled_refine_municipal(session_id: str, body: dict[str, Any]) -> dict[str, Any]:
        return _safe(service.run_controlled_refinement, session_id, body)

    @app.get("/api/v1/experience", tags=["Experience"])
    def list_experience(stage: str | None = None) -> dict[str, Any]:
        norm = stage.upper() if stage else None
        if norm not in {None, "S0", "S1", "S2", "RETIRED"}:
            raise HTTPException(422, detail=f"非法经验状态 stage={stage}")
        return {"records": service.experience_service.list_records(stage=norm)}  # type: ignore[arg-type]

    @app.post("/api/v1/experience/{record_id}/promote", tags=["Experience"])
    def promote_experience(record_id: str, body: dict[str, Any], request: Request) -> dict[str, Any]:
        authenticated_actor = str(getattr(request.state, "actor", "") or "").strip()
        if not authenticated_actor:
            raise HTTPException(
                401,
                detail="经验 S1→S2 晋升必须由已认证操作人发起，禁止匿名或自填 confirmed_by 伪造确认身份。",
            )
        claimed = str(body.get("confirmed_by") or "").strip()
        if claimed and claimed != authenticated_actor:
            raise HTTPException(
                403,
                detail=f"禁止伪造确认人身份：请求体 confirmed_by={claimed!r} 与已认证操作人 {authenticated_actor!r} 不一致。",
            )
        rec, receipt = service.experience_service.promote_s1_to_s2(
            record_id,
            confirmed_by=authenticated_actor,
            confirmation_note=str(body.get("confirmation_note") or ""),
            verified_task_id=body.get("verified_task_id"),
            verification_evidence=body.get("verification_evidence"),
        )
        if rec is None:
            raise HTTPException(409, detail=receipt.reason)
        return {"record": rec.model_dump(mode="json"), "gate_receipt": receipt.model_dump(mode="json")}

    @app.post("/api/v1/experience/{record_id}/retire", tags=["Experience"])
    def retire_experience(record_id: str, body: dict[str, Any]) -> dict[str, Any]:
        rec = service.experience_service.retire(record_id, reason=str(body.get("reason") or "manual_retire"))
        if rec is None:
            raise HTTPException(404, detail=f"未找到经验 {record_id}")
        return {"record": rec.model_dump(mode="json")}

    @app.get("/api/v1/harness/intents", tags=["Harness"])
    def list_side_effect_intents() -> dict[str, Any]:
        reconciled = service.intent_ledger.reconcile_orphaned_intents()
        all_items = [item.model_dump(mode="json") for item in service.intent_ledger.latest_by_id().values()]
        return {"intents": all_items, "newly_reconciled": [r.intent_id for r in reconciled]}

    return service


__all__ = [
    "BuiltinGraduallyVariedHydraulicAdapter",
    "BuiltinIdsSubsetValidatorAdapter",
    "HighsMilpOptimizerAdapter",
    "IfcTesterIdsValidatorAdapter",
    "MunicipalApplicationService",
    "PySwmmHydraulicAdapter",
    "add_harness_routes",
    "build_default_domain_engines",
]
