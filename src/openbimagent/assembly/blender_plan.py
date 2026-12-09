"""CompiledUtilityIR -> typed Blender execution plan v1.

This module defines the deterministic Blender host boundary used by G6. Plans contain
only allowlisted operations and data; neither the builder nor an executor may translate
them through ``execute_code`` or ``exec``.
"""

from __future__ import annotations

import json
import os
import re
import uuid
from pathlib import Path
from typing import Any

from openbimagent.contracts.host_plans import (
    BLENDER_COLLECTION,
    BLENDER_HOST_API_VERSION,
    BLENDER_PLAN_VERSION,
    BLENDER_PROTOCOL_VERSION,
    BLENDER_UNIT,  # noqa: F401
    BlenderCapabilities,
    BlenderExecutionPlan,
    BlenderExecutionReceipt,
    BlenderObjectType,
    BlenderOperation,
    BlenderOperationKind,
    BlenderOperationReceipt,
    BlenderPlanError,
    BlenderPlanExecutor,  # noqa: F401
    BlenderPrimitive,
    BlenderReceiptStatus,
    Coordinate,
    CustomProperty,
    validate_blender_plan_capabilities as validate_plan_capabilities,
)
from openbimagent.contracts.rule_projection import RuleProjectionIdentity
from openbimagent.utility.contracts import CompiledUtilityIR
from openbimagent.utility.geometry import execution_geometry, execution_port_positions


class BlenderBuilder:
    """Deterministically compile a validated CompiledUtilityIR into typed operations."""

    def build(
        self,
        ir: CompiledUtilityIR | dict[str, Any],
        *,
        asset_ids: list[str] | tuple[str, ...] | None = None,
        rule_identity: RuleProjectionIdentity | None = None,
    ) -> BlenderExecutionPlan:
        compiled = ir if isinstance(ir, CompiledUtilityIR) else CompiledUtilityIR.model_validate(ir)
        try:
            axis_ports = execution_port_positions(compiled)
        except ValueError as exc:
            raise BlenderPlanError(str(exc)) from exc
        selected = set(asset_ids or ())
        operations: list[BlenderOperation] = []
        for system_index, system in enumerate(sorted(compiled.systems, key=lambda item: item.system_id)):
            if selected and system.system_id not in selected:
                continue
            operations.extend(
                _create_and_properties_system(
                    system,
                    f"/systems/{system_index}",
                    rule_identity,
                )
            )
        for node_index, node in enumerate(sorted(compiled.nodes, key=lambda item: item.node_id)):
            if selected and node.node_id not in selected:
                continue
            operations.extend(
                _create_and_properties_node(
                    node,
                    f"/nodes/{node_index}",
                    rule_identity,
                )
            )
            for port_index, port in enumerate(sorted(node.ports, key=lambda item: item.port_id)):
                if selected and port.port_id not in selected and node.node_id not in selected:
                    continue
                operations.extend(
                    _create_and_properties_port(
                        port.model_copy(update={"position": axis_ports.get(port.port_id, port.position)}),
                        node.system_id,
                        f"/nodes/{node_index}/ports/{port_index}",
                        rule_identity,
                    )
                )
        for segment_index, segment in enumerate(sorted(compiled.segments, key=lambda item: item.segment_id)):
            if selected and segment.segment_id not in selected:
                continue
            operations.extend(
                _create_and_properties_segment(
                    segment,
                    f"/segments/{segment_index}",
                    rule_identity,
                )
            )
            operations.append(
                BlenderOperation(
                    operation=BlenderOperationKind.CONNECT_TOPOLOGY,
                    operation_id=f"connect:{segment.segment_id}",
                    object_id=segment.segment_id,
                    object_type=BlenderObjectType.PIPE_SEGMENT,
                    references=(segment.start_port_id, segment.end_port_id),
                )
            )
        if not operations:
            raise BlenderPlanError("CompiledUtilityIR 过滤后没有可编译对象")
        return BlenderExecutionPlan(
            plan_id="pending",
            ir_id=compiled.ir_id,
            source_ir_sha256=compiled.source_ir_sha256,
            compiled_ir_sha256=compiled.canonical_sha256(),
            rule_identity=rule_identity,
            operations=tuple(operations),
        ).finalized()

    def __call__(
        self,
        ir: CompiledUtilityIR | dict[str, Any],
        *,
        asset_ids: list[str] | tuple[str, ...] | None = None,
        rule_identity: RuleProjectionIdentity | None = None,
    ) -> BlenderExecutionPlan:
        return self.build(ir, asset_ids=asset_ids, rule_identity=rule_identity)


def _safe_name(value: str) -> str:
    clean = re.sub(r"[^A-Za-z0-9_-]+", "_", value).strip("_")
    if not clean:
        raise BlenderPlanError(f"对象 ID 无法形成稳定名称: {value!r}")
    return f"BL_M1_{clean}"


def _properties(
    operation_id: str,
    object_id: str,
    object_type: BlenderObjectType,
    object_kind: str,
    ifc_class: str,
    ifc_type: str | None,
    system_id: str,
    source_ir_path: str,
    domain_properties: dict[str, str | float | int | bool | None] | None = None,
    geometry_properties: dict[str, float] | None = None,
    rule_identity: RuleProjectionIdentity | None = None,
) -> BlenderOperation:
    values: dict[str, str | float | int | bool] = {
        "openbim_stable_id": object_id,
        "openbim_object_type": object_type.value,
        "openbim_object_kind": object_kind,
        "openbim_system_id": system_id,
        "openbim_ifc_class": ifc_class,
        "openbim_source_ir_path": source_ir_path,
    }
    if ifc_type is not None:
        values["openbim_ifc_predefined_type"] = ifc_type
    projected_domain = dict(domain_properties or {})
    if rule_identity is not None:
        projected_domain.update(rule_identity.domain_properties())
    for name, value in sorted(projected_domain.items()):
        if value is not None:
            values[f"openbim_domain_{name}"] = value
    for name, value in sorted((geometry_properties or {}).items()):
        values[f"openbim_geometry_{name}"] = value
    return BlenderOperation(
        operation=BlenderOperationKind.SET_PROPERTIES,
        operation_id=operation_id,
        object_id=object_id,
        object_type=object_type,
        properties=tuple(
            CustomProperty(property_name=name, value=value)
            for name, value in sorted(values.items())
        ),
    )


def _create_and_properties_system(
    system: Any,
    source_ir_path: str,
    rule_identity: RuleProjectionIdentity | None,
) -> list[BlenderOperation]:
    object_type = BlenderObjectType.UTILITY_SYSTEM
    return [
        BlenderOperation(
            operation=BlenderOperationKind.CREATE_OBJECT,
            operation_id=f"create:{system.system_id}",
            object_id=system.system_id,
            object_type=object_type,
            object_name=_safe_name(system.system_id),
            collection_name=BLENDER_COLLECTION,
            primitive=BlenderPrimitive.EMPTY,
        ),
        _properties(
            f"properties:{system.system_id}",
            system.system_id,
            object_type,
            "system",
            system.ifc_class,
            system.ifc_predefined_type,
            system.system_id,
            source_ir_path,
            {"flow_regime": system.flow_regime.value, "system_type": system.system_type.value},
            rule_identity=rule_identity,
        ),
    ]


def _create_and_properties_node(
    node: Any,
    source_ir_path: str,
    rule_identity: RuleProjectionIdentity | None,
) -> list[BlenderOperation]:
    object_type = BlenderObjectType(node.node_type.value)
    return [
        BlenderOperation(
            operation=BlenderOperationKind.CREATE_OBJECT,
            operation_id=f"create:{node.node_id}",
            object_id=node.node_id,
            object_type=object_type,
            object_name=_safe_name(node.node_id),
            collection_name=BLENDER_COLLECTION,
            primitive=BlenderPrimitive.CYLINDER,
            position=Coordinate(**node.position.model_dump()),
        ),
        _properties(
            f"properties:{node.node_id}",
            node.node_id,
            object_type,
            "node",
            node.ifc_class,
            node.ifc_predefined_type,
            node.system_id,
            source_ir_path,
            {"ground_elevation_m": node.ground_elevation_m, "node_type": node.node_type.value},
            rule_identity=rule_identity,
        ),
    ]


def _create_and_properties_port(
    port: Any,
    system_id: str,
    source_ir_path: str,
    rule_identity: RuleProjectionIdentity | None,
) -> list[BlenderOperation]:
    object_type = BlenderObjectType.DISTRIBUTION_PORT
    return [
        BlenderOperation(
            operation=BlenderOperationKind.CREATE_OBJECT,
            operation_id=f"create:{port.port_id}",
            object_id=port.port_id,
            object_type=object_type,
            object_name=_safe_name(port.port_id),
            collection_name=BLENDER_COLLECTION,
            primitive=BlenderPrimitive.UV_SPHERE,
            position=Coordinate(**port.position.model_dump()),
        ),
        _properties(
            f"properties:{port.port_id}",
            port.port_id,
            object_type,
            "port",
            port.ifc_class,
            None,
            system_id,
            source_ir_path,
            {"direction": port.direction.value},
            rule_identity=rule_identity,
        ),
    ]


def _create_and_properties_segment(
    segment: Any,
    source_ir_path: str,
    rule_identity: RuleProjectionIdentity | None,
) -> list[BlenderOperation]:
    object_type = BlenderObjectType.PIPE_SEGMENT
    axis, outer = execution_geometry(segment)
    return [
        BlenderOperation(
            operation=BlenderOperationKind.CREATE_OBJECT,
            operation_id=f"create:{segment.segment_id}",
            object_id=segment.segment_id,
            object_type=object_type,
            object_name=_safe_name(segment.segment_id),
            collection_name=BLENDER_COLLECTION,
            primitive=BlenderPrimitive.POLYLINE_CURVE,
            centerline=tuple(Coordinate(**point.model_dump()) for point in axis),
            diameter_mm=outer,
            material=segment.material,
        ),
        _properties(
            f"properties:{segment.segment_id}",
            segment.segment_id,
            object_type,
            "segment",
            segment.ifc_class,
            segment.ifc_predefined_type,
            segment.system_id,
            source_ir_path,
            {"min_cover_depth_m": segment.min_cover_depth_m},
            {
                "diameter_mm": segment.diameter_mm,
                "outer_diameter_mm": outer,
                "end_invert_m": segment.end_invert_m,
                "horizontal_length_m": segment.horizontal_length_m,
                "slope": segment.slope,
                "start_invert_m": segment.start_invert_m,
            },
            rule_identity=rule_identity,
        ),
    ]


class FakeBlenderExecutor:
    """Offline typed executor with durable state for idempotency and restart tests."""

    def __init__(self, *, fail_after_operations: int | None = None, state_path: Path | None = None) -> None:
        self.capabilities = BlenderCapabilities()
        self.fail_after_operations = fail_after_operations
        self.state_path = Path(state_path).resolve() if state_path is not None else None
        self.objects: dict[str, BlenderOperation] = {}
        self.properties: dict[str, tuple[CustomProperty, ...]] = {}
        self.connections: dict[str, tuple[str, ...]] = {}
        self._applied: dict[str, set[str]] = {}
        self._plan_hashes: dict[str, str] = {}
        self._receipts: dict[str, BlenderExecutionReceipt] = {}
        self.apply_calls = 0
        if self.state_path is not None and self.state_path.is_file():
            self._load_state()

    def describe_capabilities(self) -> BlenderCapabilities:
        return self.capabilities

    def execute_plan(
        self,
        plan: BlenderExecutionPlan,
        *,
        output_path: Path | str = "offline.blend",
        approved: bool = False,
        capabilities: BlenderCapabilities | None = None,
    ) -> BlenderExecutionReceipt:
        del approved
        plan = BlenderExecutionPlan.model_validate(plan.model_dump(mode="json"))
        validate_plan_capabilities(plan, capabilities or self.capabilities)
        known_hash = self._plan_hashes.get(plan.idempotency_key)
        if known_hash is not None and known_hash != plan.canonical_sha256:
            raise BlenderPlanError("同一幂等键对应不同 execution plan，拒绝执行")
        self._plan_hashes[plan.idempotency_key] = plan.canonical_sha256
        previous = self._receipts.get(plan.idempotency_key)
        if previous is not None:
            return previous
        applied = self._applied.setdefault(plan.idempotency_key, set())
        operation_receipts: list[BlenderOperationReceipt] = []
        errors: list[str] = []
        for operation in plan.operations:
            if operation.operation_id in applied:
                operation_receipts.append(self._operation_receipt(operation))
                continue
            if self.fail_after_operations is not None and len(applied) >= self.fail_after_operations:
                errors.append(f"注入中断: operation={operation.operation_id}")
                break
            self._apply(operation)
            applied.add(operation.operation_id)
            self._persist_state()
            operation_receipts.append(self._operation_receipt(operation))
        complete = len(applied) == len(plan.operations)
        receipt = BlenderExecutionReceipt(
            receipt_id=f"blender-receipt-{plan.canonical_sha256[:24]}",
            plan_id=plan.plan_id,
            idempotency_key=plan.idempotency_key,
            canonical_sha256=plan.canonical_sha256,
            status=BlenderReceiptStatus.COMPLETED if complete else BlenderReceiptStatus.PARTIAL,
            output_path=str(Path(output_path)),
            state_path=str(self.state_path or Path(str(output_path) + ".openbimagent.json")),
            applied_operations=tuple(operation_receipts),
            confirmed_object_ids=tuple(sorted(self.objects)),
            errors=tuple(errors),
        )
        if complete:
            self._receipts[plan.idempotency_key] = receipt
        self._persist_state()
        return receipt

    def _operation_receipt(self, operation: BlenderOperation) -> BlenderOperationReceipt:
        created = self.objects.get(operation.object_id)
        return BlenderOperationReceipt(
            operation_id=operation.operation_id,
            status=BlenderReceiptStatus.COMPLETED,
            object_id=operation.object_id,
            host_handle=created.object_name if created else None,
        )

    def _apply(self, operation: BlenderOperation) -> None:
        self.apply_calls += 1
        if operation.operation is BlenderOperationKind.CREATE_OBJECT:
            existing = self.objects.get(operation.object_id)
            if existing is not None and existing != operation:
                raise BlenderPlanError(f"对象 {operation.object_id!r} 已存在但语义不同")
            self.objects[operation.object_id] = operation
        elif operation.operation is BlenderOperationKind.SET_PROPERTIES:
            if operation.object_id not in self.objects:
                raise BlenderPlanError(f"set_properties 对象不存在: {operation.object_id}")
            self.properties[operation.object_id] = operation.properties
        elif operation.operation is BlenderOperationKind.CONNECT_TOPOLOGY:
            if operation.object_id not in self.objects or any(ref not in self.objects for ref in operation.references):
                raise BlenderPlanError(f"connect_topology 引用对象不存在: {operation.object_id}")
            self.connections[operation.object_id] = operation.references

    def _load_state(self) -> None:
        assert self.state_path is not None
        try:
            payload = json.loads(self.state_path.read_text(encoding="utf-8"))
            if payload.get("state_version") != "1.0":
                raise ValueError("unsupported state_version")
            self.objects = {
                key: BlenderOperation.model_validate(value)
                for key, value in payload.get("objects", {}).items()
            }
            self.properties = {
                key: tuple(CustomProperty.model_validate(value) for value in values)
                for key, values in payload.get("properties", {}).items()
            }
            self.connections = {
                key: tuple(str(value) for value in values)
                for key, values in payload.get("connections", {}).items()
            }
            self._applied = {
                key: {str(value) for value in values}
                for key, values in payload.get("applied", {}).items()
            }
            self._plan_hashes = {
                str(key): str(value)
                for key, value in payload.get("plan_hashes", {}).items()
            }
            self._receipts = {
                key: BlenderExecutionReceipt.model_validate(value)
                for key, value in payload.get("receipts", {}).items()
            }
        except Exception as exc:
            raise BlenderPlanError(f"Blender fake host 状态损坏: {self.state_path}: {exc}") from exc

    def _persist_state(self) -> None:
        if self.state_path is None:
            return
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "state_version": "1.0",
            "objects": {
                key: value.model_dump(mode="json")
                for key, value in sorted(self.objects.items())
            },
            "properties": {
                key: [value.model_dump(mode="json") for value in values]
                for key, values in sorted(self.properties.items())
            },
            "connections": {
                key: list(values)
                for key, values in sorted(self.connections.items())
            },
            "applied": {
                key: sorted(values)
                for key, values in sorted(self._applied.items())
            },
            "plan_hashes": dict(sorted(self._plan_hashes.items())),
            "receipts": {
                key: value.model_dump(mode="json")
                for key, value in sorted(self._receipts.items())
            },
        }
        encoded = (
            json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True, allow_nan=False)
            + "\n"
        ).encode("utf-8")
        temporary = self.state_path.with_name(f".{self.state_path.name}.{uuid.uuid4().hex}.tmp")
        try:
            with temporary.open("xb") as file:
                file.write(encoded)
                file.flush()
                os.fsync(file.fileno())
            os.replace(temporary, self.state_path)
        finally:
            if temporary.exists():
                temporary.unlink()


__all__ = [
    "BLENDER_COLLECTION",
    "BLENDER_HOST_API_VERSION",
    "BLENDER_PLAN_VERSION",
    "BLENDER_PROTOCOL_VERSION",
    "BlenderBuilder",
    "BlenderCapabilities",
    "BlenderExecutionPlan",
    "BlenderExecutionReceipt",
    "BlenderObjectType",
    "BlenderOperation",
    "BlenderOperationKind",
    "BlenderOperationReceipt",
    "BlenderPlanError",
    "BlenderPrimitive",
    "BlenderReceiptStatus",
    "Coordinate",
    "CustomProperty",
    "FakeBlenderExecutor",
    "validate_plan_capabilities",
]
