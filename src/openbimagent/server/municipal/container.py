"""应用组合根（AppContainer Composition Root）——位于顶层 server/municipal 包，保持全仓库严格零环 DAG。"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal

from openbimagent.harness.experience import ExperienceService
from openbimagent.harness.gate_chain import GateChain
from openbimagent.harness.policy import IntentReceiptLedger, PolicyEngine
from openbimagent.harness.storage import (
    EventLogRepository,
    FileJsonKeyValueRepository,
    FileJsonlEventLogRepository,
    KeyValueRepository,
    SqliteKeyValueRepository,
)
from openbimagent.harness.tool_handlers import ToolHandlerRegistry
from openbimagent.ports.domain_engines import DomainEngineRegistry
from openbimagent.providers import dialects as _dialects_bootstrap  # noqa: F401
from openbimagent.providers.dialect_adapters import DialectRegistry
from openbimagent.server.municipal.service import (
    BuiltinGraduallyVariedHydraulicAdapter,
    BuiltinIdsSubsetValidatorAdapter,
    HighsMilpOptimizerAdapter,
    IfcTesterIdsValidatorAdapter,
    MunicipalApplicationService,
    PySwmmHydraulicAdapter,
    build_default_domain_engines,
)
from openbimagent.server.paths import _sessions_dir
from openbimagent.server.runs_pkg.run_registry import RunStateRegistry


@dataclass
class AppContainer:
    """单应用实例的完整依赖容器（零隐式全局状态）。"""

    sessions_dir: Path
    storage_backend: Literal["file", "sqlite"]
    kv_repo: KeyValueRepository
    event_log_repo: EventLogRepository
    run_registry: RunStateRegistry
    gate_chain: GateChain
    policy_engine: PolicyEngine
    dialect_registry: DialectRegistry
    domain_engines: DomainEngineRegistry
    tool_registry: ToolHandlerRegistry
    workflow_store: Any
    experience_service: ExperienceService
    intent_ledger: IntentReceiptLedger
    municipal_service: MunicipalApplicationService

    @classmethod
    def create(
        cls,
        *,
        sessions_dir: Path | None = None,
        use_dynamic_sessions_dir: bool = False,
        storage_backend: Literal["file", "sqlite"] = "file",
        kv_repo: KeyValueRepository | None = None,
        event_log_repo: EventLogRepository | None = None,
        run_registry: RunStateRegistry | None = None,
        gate_chain: GateChain | None = None,
        policy_engine: PolicyEngine | None = None,
        dialect_registry: DialectRegistry | None = None,
        domain_engines: DomainEngineRegistry | None = None,
        tool_registry: ToolHandlerRegistry | None = None,
        workflow_store: Any | None = None,
        experience_service: ExperienceService | None = None,
        intent_ledger: IntentReceiptLedger | None = None,
    ) -> "AppContainer":
        from openbimagent.server.municipal_workflow import MunicipalWorkflowStore

        resolved_sessions = Path(sessions_dir) if sessions_dir is not None else _sessions_dir()
        municipal_root = resolved_sessions / "municipal"

        if kv_repo is None:
            if storage_backend == "sqlite":
                kv_repo = SqliteKeyValueRepository(municipal_root / "municipal_state.sqlite3", table="municipal_states")
            else:
                kv_repo = FileJsonKeyValueRepository(municipal_root, filename="state.json")

        if event_log_repo is None:
            event_log_repo = FileJsonlEventLogRepository(resolved_sessions)

        eff_run_registry = run_registry or RunStateRegistry()
        eff_gate_chain = gate_chain or GateChain.default_municipal_chain()
        eff_policy_engine = policy_engine or PolicyEngine()
        eff_dialect_registry = dialect_registry or DialectRegistry.default()
        eff_domain_engines = domain_engines or build_default_domain_engines()
        eff_tool_registry = tool_registry or ToolHandlerRegistry()

        if workflow_store is None:
            if use_dynamic_sessions_dir and sessions_dir is None:
                workflow_store = MunicipalWorkflowStore(
                    root_resolver=lambda: _sessions_dir() / "municipal",
                    storage_repo=kv_repo if storage_backend == "sqlite" else None,
                )
            else:
                workflow_store = MunicipalWorkflowStore(
                    root=municipal_root,
                    storage_repo=kv_repo,
                )

        eff_experience = experience_service or ExperienceService(
            municipal_root / "_experience_store",
            task_verifier=workflow_store.get,
        )
        eff_intents = intent_ledger or IntentReceiptLedger(municipal_root)

        eff_service = MunicipalApplicationService(
            sessions_dir=None if (use_dynamic_sessions_dir and sessions_dir is None) else resolved_sessions,
            workflow_store=workflow_store,
            experience_service=eff_experience,
            intent_ledger=eff_intents,
            policy_engine=eff_policy_engine,
            gate_chain=eff_gate_chain,
            domain_engines=eff_domain_engines,
            run_registry=eff_run_registry,
        )

        return cls(
            sessions_dir=resolved_sessions,
            storage_backend=storage_backend,
            kv_repo=kv_repo,
            event_log_repo=event_log_repo,
            run_registry=eff_run_registry,
            gate_chain=eff_gate_chain,
            policy_engine=eff_policy_engine,
            dialect_registry=eff_dialect_registry,
            domain_engines=eff_domain_engines,
            tool_registry=eff_tool_registry,
            workflow_store=workflow_store,
            experience_service=eff_experience,
            intent_ledger=eff_intents,
            municipal_service=eff_service,
        )


__all__ = [
    "AppContainer",
    "BuiltinGraduallyVariedHydraulicAdapter",
    "BuiltinIdsSubsetValidatorAdapter",
    "HighsMilpOptimizerAdapter",
    "IfcTesterIdsValidatorAdapter",
    "PySwmmHydraulicAdapter",
    "build_default_domain_engines",
]
