"""统一应用服务入口 MunicipalApplicationService 与 FastAPI Harness/Projection 路由。

覆盖改造清单：
- H-4 统一应用入口：API、Chat、Workbench、CLI 共用 MunicipalApplicationService，解除循环依赖
- M-3 ~ M-8 市政主链 SubagentRuntime 协调器：按需派发隔离只读/探索子 Agent（收窄 ExecutionMandate、
  共享父级预算、传递取消信号与因果 ID、父级串行持有宿主写权）
- U-1 / U-2 统一 RunProjection 端点：实时 SSE 与历史回放严格同源
- Phase 4 建模精度服务端点：全局 MILP 求解、Best-of-N 沙箱分叉、动态水力校核、2D 剖面+问答协议、
  需求变更锁复核、以及统一 ExperienceService S1→S2 人工确认门禁
"""

from __future__ import annotations

import json
from copy import deepcopy
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException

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
    ) -> None:
        self._sessions_root = Path(sessions_dir) if sessions_dir is not None else None
        self._workflow_store = workflow_store
        self._experience_service = experience_service
        self._intent_ledger = intent_ledger
        self.policy_engine = policy_engine or PolicyEngine()
        self.gate_chain = gate_chain or GateChain.default_municipal_chain()
        self.domain_engines = domain_engines or DomainEngineRegistry.default()
        self._run_registry = run_registry
        self.controller = RunController(policy_engine=self.policy_engine)
        self._subagent_runtime = subagent_runtime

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
        return ExperienceService(self.sessions_dir / "municipal" / "_experience_store")

    @property
    def intent_ledger(self) -> IntentReceiptLedger:
        if self._intent_ledger is not None:
            return self._intent_ledger
        return IntentReceiptLedger(self.sessions_dir / "municipal")

    def get_subagent_runtime(self) -> Any:
        """M-3：按需初始化并复用 LocalSubagentRuntime（不强行把单步确定性工具塞进子 Agent）。"""
        if self._subagent_runtime is None:
            from openbimagent.orchestrator.runtime import AGENTS_DIR, LocalSubagentRuntime

            self._subagent_runtime = LocalSubagentRuntime(
                sessions_dir=self.sessions_dir,
                artifacts_dir=self.sessions_dir / "artifacts",
                agents_dir=AGENTS_DIR,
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
        """M-3 ~ M-8：以收窄后的 ExecutionMandate 通过 SubagentRuntime 派发隔离任务。"""
        from openbimagent.core.ports import build_subagent_request
        from openbimagent.session.store import SessionStore

        child_mandate: ExecutionMandate = parent_ctx.mandate.narrow(
            allowed_actions=allowed_actions,
            for_subagent=True,
            causation_id=f"{parent_ctx.spec.run_id}:{parent_ctx.attempt.attempt_id}",
        )
        runtime = self.get_subagent_runtime()
        parent_path = self.sessions_dir / f"{session_id}.jsonl"
        parent_path.parent.mkdir(parents=True, exist_ok=True)
        parent_session = SessionStore(parent_path)
        req = build_subagent_request(
            role=role,
            task=objective,
            parent_session_id=session_id,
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
            handle = runtime.submit(req, parent_session=parent_session)
            return {
                "mode": "background",
                "request_id": handle.request_id,
                "status": str(handle.status),
                "mandate": child_mandate.model_dump(mode="json"),
            }
        envelope = runtime.run(req, parent_session=parent_session)
        usage = getattr(envelope, "usage", None)
        if isinstance(usage, dict) and usage:
            parent_ctx.ledger.record(usage, is_subagent=True)
        return {
            "mode": "foreground",
            "request_id": envelope.request_id,
            "status": str(envelope.status),
            "summary": envelope.summary,
            "artifacts": [a.model_dump(mode="json") for a in getattr(envelope, "artifacts", ())],
            "mandate": child_mandate.model_dump(mode="json"),
        }

    def get_projection(self, session_id: str) -> dict[str, Any]:
        """U-1 / U-2：编译该会话的统一 RunProjection（与实时 SSE 同源）。"""
        from openbimagent.session.store import SessionStore

        session_path = self.sessions_dir / f"{session_id}.jsonl"
        events: list[Any] = []
        if session_path.is_file():
            try:
                events = [e.model_dump(mode="json") for e in SessionStore(session_path).load()]
            except Exception:
                events = []

        municipal_state = None
        try:
            municipal_state = self.workflow_store.get(session_id)
        except Exception:
            municipal_state = None

        active_run = None
        try:
            if self._run_registry is not None:
                active_run = self._run_registry.snapshot(session_id)
            else:
                from openbimagent.server.runs import _get_run_snapshot

                active_run = _get_run_snapshot(session_id)
        except Exception:
            active_run = None

        approvals: list[dict[str, Any]] = []
        try:
            from openbimagent.server.approvals import list_pending_approvals

            approvals = [
                a for a in list_pending_approvals(self.sessions_dir)
                if isinstance(a, dict) and a.get("session_id") == session_id
            ]
        except Exception:
            approvals = []

        questions: list[dict[str, Any]] = []
        try:
            from openbimagent.server.questions import list_pending_questions

            questions = [
                q for q in list_pending_questions(self.sessions_dir)
                if isinstance(q, dict) and q.get("session_id") == session_id
            ]
        except Exception:
            questions = []

        return project_run(
            events,
            session_id=session_id,
            municipal_state=municipal_state,
            active_run=active_run,
            approvals=approvals,
            questions=questions,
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
            # 自动构建两条候选探索分支：1. 常规确定性修复  2. 多态全局优化引擎（默认 HiGHS MILP）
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
        return fork_sandbox_candidates(state, validator=self.workflow_store.validator, branches=branches)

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


def add_harness_routes(app: FastAPI, *, container: Any | None = None) -> MunicipalApplicationService:
    """将统一应用服务与 Projection / Policy / 建模精度 / 经验门禁端点挂载到 FastAPI。"""
    resolved_container = container or getattr(app.state, "container", None)
    service = (
        resolved_container.municipal_service
        if resolved_container is not None and getattr(resolved_container, "municipal_service", None) is not None
        else MunicipalApplicationService()
    )
    app.state.municipal_service = service
    # H-12 启动期被动核对孤儿副作用 intent（无常驻守护线程）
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

    @app.get("/api/v1/experience", tags=["Experience"])
    def list_experience(stage: str | None = None) -> dict[str, Any]:
        norm = stage.upper() if stage else None
        if norm not in {None, "S0", "S1", "S2", "RETIRED"}:
            raise HTTPException(422, detail=f"非法经验状态 stage={stage}")
        return {"records": service.experience_service.list_records(stage=norm)}  # type: ignore[arg-type]

    @app.post("/api/v1/experience/{record_id}/promote", tags=["Experience"])
    def promote_experience(record_id: str, body: dict[str, Any]) -> dict[str, Any]:
        rec, receipt = service.experience_service.promote_s1_to_s2(
            record_id,
            confirmed_by=str(body.get("confirmed_by") or ""),
            confirmation_note=str(body.get("confirmation_note") or ""),
            verified_task_id=body.get("verified_task_id"),
            replay_verified=bool(body.get("replay_verified", False)),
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


__all__ = ["MunicipalApplicationService", "add_harness_routes"]
