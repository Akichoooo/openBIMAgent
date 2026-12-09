"""G3 host-independent semantic snapshots and deterministic cross-host comparison."""

from __future__ import annotations

from typing import Any

from openbimagent.assembly.vectorworks_plan import (
    FakeVectorworksExecutor,
    ReceiptStatus,
    VectorworksBuilder,
    VectorworksExecutionPlan,
    VectorworksOperation,
)
from openbimagent.contracts.rule_projection import RuleProjectionIdentity
from openbimagent.contracts.semantic_snapshot import (
    SEMANTIC_COMPARISON_VERSION,  # noqa: F401
    SEMANTIC_SNAPSHOT_VERSION,  # noqa: F401
    ComparisonStatus,
    Coordinate,  # noqa: F401
    SemanticComparisonReport,
    SemanticDifference,
    SemanticObject,
    SemanticObjectKind,
    SemanticSnapshot,
    SnapshotHost,
    _objects_from_ir,
    _readback_coordinate,
    compare_semantic_snapshots,
    expected_semantic_snapshot,
)
from openbimagent.utility.contracts import CompiledUtilityIR


class FakeBlenderSemanticExecutor:
    """Offline Blender boundary: materialize validated IR into host-independent semantics."""

    def execute(
        self,
        ir: CompiledUtilityIR | dict[str, Any],
        *,
        rule_identity: RuleProjectionIdentity | None = None,
    ) -> SemanticSnapshot:
        compiled = ir if isinstance(ir, CompiledUtilityIR) else CompiledUtilityIR.model_validate(ir)
        objects = _objects_from_ir(
            compiled,
            host=SnapshotHost.BLENDER,
            rule_identity=rule_identity,
        )
        return SemanticSnapshot(
            host=SnapshotHost.BLENDER,
            host_adapter="fake-blender-semantic-v1",
            source_ir_id=compiled.ir_id,
            source_ir_sha256=compiled.canonical_sha256(),
            rule_identity=rule_identity,
            objects=objects,
        ).finalized()


class FakeVectorworksSemanticExecutor:
    """Run the typed Vectorworks plan, then project only actually materialized executor state."""

    def __init__(self) -> None:
        self.executor = FakeVectorworksExecutor()
        self.plan: VectorworksExecutionPlan | None = None

    def execute(
        self,
        ir: CompiledUtilityIR | dict[str, Any],
        *,
        rule_identity: RuleProjectionIdentity | None = None,
    ) -> SemanticSnapshot:
        compiled = ir if isinstance(ir, CompiledUtilityIR) else CompiledUtilityIR.model_validate(ir)
        plan = VectorworksBuilder().build(compiled, rule_identity=rule_identity)
        receipt = self.executor.execute_plan(plan)
        if receipt.status is not ReceiptStatus.COMPLETED:
            raise ValueError(f"Vectorworks 模拟执行未完成: {receipt.status.value}")
        self.plan = plan
        objects = tuple(
            _object_from_vectorworks_state(object_id, operation, self.executor.records.get(object_id, ()), self.executor.connections)
            for object_id, operation in sorted(self.executor.objects.items())
        )
        return SemanticSnapshot(
            host=SnapshotHost.VECTORWORKS,
            host_adapter="fake-vectorworks-plan-v1",
            source_ir_id=compiled.ir_id,
            source_ir_sha256=compiled.canonical_sha256(),
            rule_identity=rule_identity,
            objects=objects,
        ).finalized()


def _object_from_vectorworks_state(
    object_id: str,
    operation: VectorworksOperation,
    record_fields: tuple[Any, ...],
    connections: dict[str, tuple[str, ...]],
) -> SemanticObject:
    records = {item.field_name: item.value for item in record_fields}
    required = {"SystemID", "IFCClass", "ObjectKind", "SourceIRPath"}
    missing = sorted(required - set(records))
    if missing:
        raise ValueError(f"Vectorworks 对象 {object_id!r} 缺少语义记录: {missing}")
    kind = SemanticObjectKind(str(records["ObjectKind"]))
    domain_properties = {
        key.removeprefix("Domain_"): value
        for key, value in records.items()
        if key.startswith("Domain_")
    }
    return SemanticObject(
        stable_id=object_id,
        object_kind=kind,
        system_id=str(records["SystemID"]),
        position=_readback_coordinate(operation.position) if operation.position is not None else None,
        centerline=tuple(_readback_coordinate(point) for point in operation.centerline),
        topology=connections.get(object_id, ()),
        diameter_mm=_optional_float(records.get("NominalDiameterMM", records.get("DiameterMM"))),
        horizontal_length_m=_optional_float(records.get("HorizontalLengthM")),
        start_invert_m=_optional_float(records.get("StartInvertM")),
        end_invert_m=_optional_float(records.get("EndInvertM")),
        slope=operation.slope,
        material=operation.material,
        ifc_class=str(records["IFCClass"]),
        ifc_predefined_type=str(records["IFCPredefinedType"]) if "IFCPredefinedType" in records else None,
        domain_properties=domain_properties,
        source_ir_path=str(records["SourceIRPath"]),
        host_handle=f"vectorworks:{operation.name or object_id}",
        presentation_material=f"vectorworks:{operation.material}" if operation.material else None,
    )


def _optional_float(value: Any) -> float | None:
    return float(value) if value is not None else None


__all__ = [
    "ComparisonStatus",
    "FakeBlenderSemanticExecutor",
    "FakeVectorworksSemanticExecutor",
    "RuleProjectionIdentity",
    "SemanticComparisonReport",
    "SemanticDifference",
    "SemanticObject",
    "SemanticObjectKind",
    "SemanticSnapshot",
    "SnapshotHost",
    "compare_semantic_snapshots",
    "expected_semantic_snapshot",
]
