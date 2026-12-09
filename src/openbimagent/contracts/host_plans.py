"""Blender 与 Vectorworks 公共宿主执行计划、能力契约与校验门（纯契约）。"""

from __future__ import annotations

import hashlib
import json
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, model_validator

from openbimagent.contracts.rule_projection import RuleProjectionIdentity

BLENDER_PLAN_VERSION = "1.0"
BLENDER_PROTOCOL_VERSION = "1.0"
BLENDER_HOST_API_VERSION = "5.2"
BLENDER_COLLECTION = "M1-Municipal-Utility"
BLENDER_UNIT = "m"

VECTORWORKS_PLAN_VERSION = "1.1"
VECTORWORKS_PROTOCOL_VERSION = "1.0"
VECTORWORKS_HOST_API_VERSION = "2024"
VECTORWORKS_LAYER = "M1-Municipal-Utility"
VECTORWORKS_UNIT = "m"
VECTORWORKS_PIPE_MESH_SEGMENTS = 24
"""Deterministic circumferential resolution for the hollow straight-pipe mesh."""


class Coordinate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    x_m: float
    y_m: float
    z_m: float


class BlenderPlanError(ValueError):
    """Typed plan, capability, or execution validation failed closed."""


class BlenderObjectType(StrEnum):
    UTILITY_SYSTEM = "utility_system"
    MANHOLE = "manhole"
    INLET = "inlet"
    OUTLET = "outlet"
    JUNCTION = "junction"
    VALVE = "valve"
    EQUIPMENT = "equipment"
    TERMINAL = "terminal"
    DISTRIBUTION_PORT = "distribution_port"
    PIPE_SEGMENT = "pipe_segment"


class BlenderOperationKind(StrEnum):
    CREATE_OBJECT = "create_object"
    SET_PROPERTIES = "set_properties"
    CONNECT_TOPOLOGY = "connect_topology"


class BlenderReceiptStatus(StrEnum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class BlenderPrimitive(StrEnum):
    EMPTY = "empty"
    CYLINDER = "cylinder"
    UV_SPHERE = "uv_sphere"
    POLYLINE_CURVE = "polyline_curve"


class CustomProperty(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    property_name: str = Field(
        min_length=1,
        max_length=128,
        pattern=r"^openbim_[a-z][a-z0-9_]*$",
    )
    value: str | float | int | bool


class BlenderOperation(BaseModel):
    """One allowlisted operation with a strict operation-specific shape."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    operation: BlenderOperationKind
    operation_id: str = Field(min_length=1, max_length=256)
    object_id: str = Field(min_length=1, max_length=256)
    object_type: BlenderObjectType
    object_name: str | None = Field(default=None, min_length=1, max_length=256)
    collection_name: str | None = Field(default=None, min_length=1, max_length=256)
    primitive: BlenderPrimitive | None = None
    units: str = Field(default=BLENDER_UNIT, pattern=r"^m$")
    position: Coordinate | None = None
    centerline: tuple[Coordinate, ...] = ()
    diameter_mm: float | None = Field(default=None, gt=0)
    material: str | None = Field(default=None, min_length=1, max_length=256)
    properties: tuple[CustomProperty, ...] = ()
    references: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _validate_operation_shape(self) -> "BlenderOperation":
        if self.operation is BlenderOperationKind.CREATE_OBJECT:
            if self.object_name is None or self.collection_name is None or self.primitive is None:
                raise ValueError("create_object 缺少 object_name/collection_name/primitive")
            if self.properties or self.references:
                raise ValueError("create_object 不得携带 properties/topology 字段")
            if self.object_type is BlenderObjectType.PIPE_SEGMENT:
                if self.primitive is not BlenderPrimitive.POLYLINE_CURVE:
                    raise ValueError("pipe_segment 必须使用 polyline_curve")
                if len(self.centerline) < 2 or self.diameter_mm is None or self.material is None:
                    raise ValueError("pipe_segment 必须携带 centerline/diameter_mm/material")
                if self.position is not None:
                    raise ValueError("pipe_segment 不得同时携带 position")
            elif self.object_type is BlenderObjectType.UTILITY_SYSTEM:
                if self.primitive is not BlenderPrimitive.EMPTY:
                    raise ValueError("utility_system 必须使用 empty")
                if self.position is not None or self.centerline:
                    raise ValueError("utility_system 不应携带几何坐标")
            else:
                if self.position is None or self.centerline:
                    raise ValueError(f"{self.object_type.value} 必须只携带 position")
        elif self.operation is BlenderOperationKind.SET_PROPERTIES:
            if not self.properties:
                raise ValueError("set_properties 必须携带 properties")
            if any(value is not None for value in (self.object_name, self.collection_name, self.primitive, self.position)):
                raise ValueError("set_properties 不得携带创建字段")
            if self.centerline or self.references or self.diameter_mm is not None or self.material is not None:
                raise ValueError("set_properties 不得携带 geometry/topology 字段")
            names = [item.property_name for item in self.properties]
            if len(names) != len(set(names)):
                raise ValueError("set_properties property_name 必须唯一")
        elif self.operation is BlenderOperationKind.CONNECT_TOPOLOGY:
            if self.object_type is not BlenderObjectType.PIPE_SEGMENT:
                raise ValueError("connect_topology 只能作用于 pipe_segment")
            if len(self.references) != 2 or any(not item for item in self.references):
                raise ValueError("connect_topology 必须引用两个端口")
            if any(value is not None for value in (self.object_name, self.collection_name, self.primitive, self.position)):
                raise ValueError("connect_topology 不得携带创建字段")
            if self.centerline or self.properties or self.diameter_mm is not None or self.material is not None:
                raise ValueError("connect_topology 不得携带 geometry/properties 字段")
        return self


class BlenderExecutionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    plan_version: str = Field(default=BLENDER_PLAN_VERSION, pattern=r"^1(?:\.\d+)?$")
    protocol_version: str = Field(default=BLENDER_PROTOCOL_VERSION, pattern=r"^1(?:\.\d+)?$")
    host_api_version: str = Field(default=BLENDER_HOST_API_VERSION, pattern=r"^5\.2$")
    plan_id: str = Field(min_length=1, max_length=256)
    ir_id: str = Field(min_length=1, max_length=256)
    source_ir_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    compiled_ir_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rule_identity: RuleProjectionIdentity | None = None
    units: str = Field(default=BLENDER_UNIT, pattern=r"^m$")
    collection_name: str = Field(default=BLENDER_COLLECTION, min_length=1, max_length=256)
    operations: tuple[BlenderOperation, ...] = Field(min_length=1)
    canonical_sha256: str = Field(default="", pattern=r"^(|[0-9a-f]{64})$")
    idempotency_key: str = Field(default="", pattern=r"^(|blender-plan:[0-9a-f]{64})$")

    @model_validator(mode="after")
    def _validate_plan(self) -> "BlenderExecutionPlan":
        operation_ids = [item.operation_id for item in self.operations]
        if len(operation_ids) != len(set(operation_ids)):
            raise ValueError("execution plan operation_id 必须唯一")
        if any(
            item.operation is BlenderOperationKind.CREATE_OBJECT
            and item.collection_name != self.collection_name
            for item in self.operations
        ):
            raise ValueError("create_object collection_name 必须匹配计划范围锁")
        expected_rule_properties = (
            {
                f"openbim_domain_{name}": value
                for name, value in self.rule_identity.domain_properties().items()
            }
            if self.rule_identity is not None
            else {}
        )
        for operation in self.operations:
            if operation.operation is not BlenderOperationKind.SET_PROPERTIES:
                continue
            projected = {
                item.property_name: item.value
                for item in operation.properties
                if item.property_name.startswith("openbim_domain_rule_")
                or item.property_name.startswith("openbim_domain_production_")
                or item.property_name.startswith("openbim_domain_exception_")
            }
            if projected != expected_rule_properties:
                raise ValueError(
                    f"Blender plan rule identity 与对象 {operation.object_id!r} 属性不一致"
                )
        if self.canonical_sha256:
            expected = self.compute_canonical_sha256()
            if self.canonical_sha256 != expected:
                raise ValueError("execution plan canonical_sha256 不匹配")
            if self.idempotency_key != f"blender-plan:{expected}":
                raise ValueError("execution plan idempotency_key 不匹配 canonical hash")
        return self

    def canonical_dict(self) -> dict[str, Any]:
        payload = self.model_dump(mode="json")
        payload.pop("plan_id", None)
        payload.pop("canonical_sha256", None)
        payload.pop("idempotency_key", None)
        payload["operations"] = sorted(payload["operations"], key=lambda item: item["operation_id"])
        return payload

    def canonical_json(self) -> bytes:
        return json.dumps(
            self.canonical_dict(),
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode("utf-8")

    def compute_canonical_sha256(self) -> str:
        return hashlib.sha256(self.canonical_json()).hexdigest()

    def finalized(self) -> "BlenderExecutionPlan":
        digest = self.compute_canonical_sha256()
        return self.model_copy(
            update={
                "plan_id": f"blender-plan-{digest[:24]}",
                "canonical_sha256": digest,
                "idempotency_key": f"blender-plan:{digest}",
            }
        )


class BlenderCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    protocol_version: str = Field(default=BLENDER_PROTOCOL_VERSION, pattern=r"^1(?:\.\d+)?$")
    host_api_version: str = Field(default=BLENDER_HOST_API_VERSION, pattern=r"^5\.2$")
    units: tuple[str, ...] = (BLENDER_UNIT, "mm")
    operations: tuple[BlenderOperationKind, ...] = tuple(BlenderOperationKind)
    object_types: tuple[BlenderObjectType, ...] = tuple(BlenderObjectType)
    primitives: tuple[BlenderPrimitive, ...] = tuple(BlenderPrimitive)
    controlled_save: bool = True
    idempotent_receipts: bool = True
    semantic_snapshot: bool = True


class BlenderOperationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: str
    status: BlenderReceiptStatus
    object_id: str
    host_handle: str | None = None


class BlenderExecutionReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_id: str
    plan_id: str
    idempotency_key: str
    canonical_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: BlenderReceiptStatus
    output_path: str
    snapshot_path: str | None = None
    state_path: str
    applied_operations: tuple[BlenderOperationReceipt, ...] = ()
    confirmed_object_ids: tuple[str, ...] = ()
    semantic_snapshot: dict[str, Any] | None = None
    errors: tuple[str, ...] = ()


class BlenderPlanExecutor(Protocol):
    def describe_capabilities(self) -> BlenderCapabilities: ...

    def execute_plan(
        self,
        plan: BlenderExecutionPlan,
        *,
        output_path: Path | str,
        approved: bool = False,
        capabilities: BlenderCapabilities | None = None,
    ) -> BlenderExecutionReceipt: ...


class VectorworksPlanError(ValueError):
    """Typed plan, capability, or execution validation failed closed."""


class VectorworksObjectType(StrEnum):
    UTILITY_SYSTEM = "utility_system"
    MANHOLE = "manhole"
    INLET = "inlet"
    OUTLET = "outlet"
    JUNCTION = "junction"
    VALVE = "valve"
    EQUIPMENT = "equipment"
    TERMINAL = "terminal"
    DISTRIBUTION_PORT = "distribution_port"
    PIPE_SEGMENT = "pipe_segment"


class VectorworksOperationKind(StrEnum):
    CREATE_OBJECT = "create_object"
    SET_RECORD = "set_record"
    CONNECT_TOPOLOGY = "connect_topology"


class ReceiptStatus(StrEnum):
    COMPLETED = "completed"
    PARTIAL = "partial"
    FAILED = "failed"


class RecordField(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    field_name: str = Field(min_length=1, max_length=128, pattern=r"^[A-Za-z][A-Za-z0-9_]*$")
    value: str | float | int | bool
    unit: str | None = Field(default=None, max_length=32)


class VectorworksOperation(BaseModel):
    """One allowlisted typed operation; operation-specific fields are validated below."""

    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    operation: VectorworksOperationKind
    operation_id: str = Field(min_length=1, max_length=256)
    object_id: str = Field(min_length=1, max_length=256)
    object_type: VectorworksObjectType
    name: str | None = Field(default=None, min_length=1, max_length=256)
    layer_name: str | None = Field(default=None, min_length=1, max_length=256)
    class_name: str | None = Field(default=None, min_length=1, max_length=256)
    units: str = Field(default=VECTORWORKS_UNIT, pattern=r"^m$")
    position: Coordinate | None = None
    centerline: tuple[Coordinate, ...] = ()
    nominal_diameter_mm: float | None = Field(default=None, gt=0)
    inner_diameter_mm: float | None = Field(default=None, gt=0)
    outer_diameter_mm: float | None = Field(default=None, gt=0)
    geometry_kind: Literal["hollow_tube_mesh"] | None = None
    circumferential_segments: int | None = Field(default=None, ge=8, le=64)
    material: str | None = Field(default=None, min_length=1, max_length=256)
    slope: float | None = None
    ifc_class: str | None = Field(default=None, pattern=r"^Ifc[A-Za-z0-9]+$")
    ifc_predefined_type: str | None = Field(default=None, min_length=1, max_length=128)
    record_name: str | None = Field(default=None, min_length=1, max_length=128)
    record_fields: tuple[RecordField, ...] = ()
    references: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _validate_operation_shape(self) -> "VectorworksOperation":
        geometry_fields = (
            self.nominal_diameter_mm,
            self.inner_diameter_mm,
            self.outer_diameter_mm,
            self.geometry_kind,
            self.circumferential_segments,
        )
        if self.operation is not VectorworksOperationKind.CREATE_OBJECT and any(
            value is not None for value in geometry_fields
        ):
            raise ValueError("只有 create_object 可以携带 pipe geometry 字段")
        if self.operation is VectorworksOperationKind.CREATE_OBJECT:
            required = {
                "name": self.name,
                "layer_name": self.layer_name,
                "class_name": self.class_name,
            }
            missing = [key for key, value in required.items() if value is None]
            if missing:
                raise ValueError(f"create_object 缺少字段: {missing}")
            if self.record_name is not None or self.record_fields or self.references:
                raise ValueError("create_object 不能携带 record/topology 字段")
            if self.object_type is VectorworksObjectType.PIPE_SEGMENT:
                if (
                    self.nominal_diameter_mm is None
                    or self.inner_diameter_mm is None
                    or self.outer_diameter_mm is None
                    or self.material is None
                ):
                    raise ValueError(
                        "pipe_segment 必须显式携带 nominal/inner/outer diameter 和 material；"
                        "DN 不得当作外径"
                    )
                if len(self.centerline) != 2:
                    raise ValueError(
                        "Vectorworks pipe solid 仅支持直管：centerline 必须恰好有两个轴线端点"
                    )
                if self.inner_diameter_mm >= self.outer_diameter_mm:
                    raise ValueError("pipe_segment inner diameter 必须小于 outer diameter")
                if self.geometry_kind != "hollow_tube_mesh":
                    raise ValueError("pipe_segment 必须显式声明 geometry_kind=hollow_tube_mesh")
                if self.circumferential_segments is None:
                    raise ValueError("pipe_segment 必须携带 circumferential_segments")
            else:
                if any(value is not None for value in geometry_fields):
                    raise ValueError(f"{self.object_type.value} 不得携带 pipe geometry 字段")
                if self.centerline:
                    raise ValueError(f"{self.object_type.value} 不得携带 centerline")
                if self.object_type is VectorworksObjectType.UTILITY_SYSTEM:
                    if self.position is not None:
                        raise ValueError("utility_system 不应携带几何坐标")
                elif self.position is None:
                    raise ValueError(f"{self.object_type.value} 必须携带 position")
        elif self.operation is VectorworksOperationKind.SET_RECORD:
            if self.record_name is None or not self.record_fields:
                raise ValueError("set_record 必须携带 record_name 和 record_fields")
            if any(value is not None for value in (self.name, self.layer_name, self.class_name, self.position)):
                raise ValueError("set_record 不得携带创建字段")
            if self.centerline or self.references:
                raise ValueError("set_record 不得携带 geometry/topology 字段")
        elif self.operation is VectorworksOperationKind.CONNECT_TOPOLOGY:
            if self.object_type is not VectorworksObjectType.PIPE_SEGMENT:
                raise ValueError("connect_topology 只能作用于 pipe_segment")
            if len(self.references) != 2 or any(not item for item in self.references):
                raise ValueError("connect_topology 必须引用两个端口")
            if any(value is not None for value in (self.name, self.layer_name, self.class_name, self.position)):
                raise ValueError("connect_topology 不得携带创建字段")
            if self.record_name is not None or self.record_fields:
                raise ValueError("connect_topology 不得携带 record 字段")
        return self


class VectorworksExecutionPlan(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    plan_version: str = Field(default=VECTORWORKS_PLAN_VERSION, pattern=r"^1(?:\.\d+)?$")
    protocol_version: str = Field(default=VECTORWORKS_PROTOCOL_VERSION, pattern=r"^1(?:\.\d+)?$")
    host_api_version: str = Field(default=VECTORWORKS_HOST_API_VERSION, pattern=r"^2024$")
    plan_id: str = Field(min_length=1, max_length=256)
    ir_id: str = Field(min_length=1, max_length=256)
    source_ir_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    compiled_ir_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    rule_identity: RuleProjectionIdentity | None = None
    units: str = Field(default=VECTORWORKS_UNIT, pattern=r"^m$")
    operations: tuple[VectorworksOperation, ...] = Field(min_length=1)
    canonical_sha256: str = Field(default="", pattern=r"^(|[0-9a-f]{64})$")
    idempotency_key: str = Field(default="", pattern=r"^(|vw-plan:[0-9a-f]{64})$")

    @model_validator(mode="after")
    def _validate_plan(self) -> "VectorworksExecutionPlan":
        operation_ids = [item.operation_id for item in self.operations]
        if len(operation_ids) != len(set(operation_ids)):
            raise ValueError("execution plan operation_id 必须唯一")
        if any(
            item.operation is VectorworksOperationKind.CREATE_OBJECT
            and item.layer_name != VECTORWORKS_LAYER
            for item in self.operations
        ):
            raise ValueError("create_object layer_name 必须匹配固定 Vectorworks 范围锁")
        expected_rule_fields = (
            {
                f"Domain_{name}": value
                for name, value in self.rule_identity.domain_properties().items()
            }
            if self.rule_identity is not None
            else {}
        )
        for operation in self.operations:
            if operation.operation is not VectorworksOperationKind.SET_RECORD:
                continue
            projected = {
                item.field_name: item.value
                for item in operation.record_fields
                if item.field_name.startswith("Domain_rule_")
                or item.field_name.startswith("Domain_production_")
                or item.field_name.startswith("Domain_exception_")
            }
            if projected != expected_rule_fields:
                raise ValueError(
                    f"Vectorworks plan rule identity 与对象 {operation.object_id!r} record 不一致"
                )
        if self.canonical_sha256:
            expected = self.compute_canonical_sha256()
            if self.canonical_sha256 != expected:
                raise ValueError("execution plan canonical_sha256 不匹配")
            if self.idempotency_key != f"vw-plan:{expected}":
                raise ValueError("execution plan idempotency_key 不匹配 canonical hash")
        return self

    def canonical_dict(self) -> dict[str, Any]:
        payload = self.model_dump(mode="json")
        payload.pop("plan_id", None)
        payload.pop("canonical_sha256", None)
        payload.pop("idempotency_key", None)
        payload["operations"] = sorted(payload["operations"], key=lambda item: item["operation_id"])
        return payload

    def canonical_json(self) -> bytes:
        return json.dumps(
            self.canonical_dict(), ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False
        ).encode("utf-8")

    def compute_canonical_sha256(self) -> str:
        return hashlib.sha256(self.canonical_json()).hexdigest()

    def finalized(self) -> "VectorworksExecutionPlan":
        digest = self.compute_canonical_sha256()
        return self.model_copy(
            update={
                "plan_id": f"vw-plan-{digest[:24]}",
                "canonical_sha256": digest,
                "idempotency_key": f"vw-plan:{digest}",
            }
        )


class VectorworksCapabilities(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    protocol_version: str = Field(default=VECTORWORKS_PROTOCOL_VERSION, pattern=r"^1(?:\.\d+)?$")
    host_api_version: str = Field(default=VECTORWORKS_HOST_API_VERSION, pattern=r"^2024$")
    units: tuple[str, ...] = (VECTORWORKS_UNIT, "mm")
    operations: tuple[VectorworksOperationKind, ...] = tuple(VectorworksOperationKind)
    object_types: tuple[VectorworksObjectType, ...] = tuple(VectorworksObjectType)
    controlled_save: bool = True
    idempotent_receipts: bool = True
    semantic_snapshot: bool = True
    pipe_solid_mesh: bool = True
    geometry_kinds: tuple[Literal["hollow_tube_mesh"], ...] = ("hollow_tube_mesh",)


class OperationReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    operation_id: str
    status: ReceiptStatus
    object_id: str
    host_handle: str | None = None


class VectorworksExecutionReceipt(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    receipt_id: str
    plan_id: str
    idempotency_key: str
    canonical_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    status: ReceiptStatus
    output_path: str
    state_path: str
    applied_operations: tuple[OperationReceipt, ...] = ()
    confirmed_object_ids: tuple[str, ...] = ()
    semantic_snapshot: dict[str, Any] | None = None
    geometry_snapshot: dict[str, Any] | None = None
    geometry_status: str | None = None
    geometry_caveats: tuple[str, ...] = ()
    compensations: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()


class VectorworksPlanExecutor(Protocol):
    def describe_capabilities(self) -> VectorworksCapabilities: ...

    def execute_plan(
        self,
        plan: VectorworksExecutionPlan,
        *,
        capabilities: VectorworksCapabilities | None = None,
        approved: bool = False,
    ) -> VectorworksExecutionReceipt: ...


def validate_blender_plan_capabilities(plan: BlenderExecutionPlan, capabilities: BlenderCapabilities) -> None:
    if plan.protocol_version != capabilities.protocol_version:
        raise BlenderPlanError("Blender execution plan protocol version 不匹配")
    if plan.host_api_version != capabilities.host_api_version:
        raise BlenderPlanError("Blender host API version 不匹配")
    if plan.units not in capabilities.units:
        raise BlenderPlanError(f"Blender 不支持计划单位: {plan.units!r}")
    if not capabilities.controlled_save or not capabilities.idempotent_receipts:
        raise BlenderPlanError("Blender capability 缺少 controlled_save/idempotent_receipts")
    allowed_ops = set(capabilities.operations)
    allowed_objects = set(capabilities.object_types)
    allowed_primitives = set(capabilities.primitives)
    known_objects = {
        op.object_id
        for op in plan.operations
        if op.operation is BlenderOperationKind.CREATE_OBJECT
    }
    for op in plan.operations:
        if op.operation not in allowed_ops:
            raise BlenderPlanError(f"Blender 能力不允许操作: {op.operation.value}")
        if op.object_type not in allowed_objects:
            raise BlenderPlanError(f"Blender 能力不允许对象类型: {op.object_type.value}")
        if op.primitive is not None and op.primitive not in allowed_primitives:
            raise BlenderPlanError(f"Blender 能力不允许 primitive: {op.primitive.value}")
        if op.operation is BlenderOperationKind.SET_PROPERTIES and op.object_id not in known_objects:
            raise BlenderPlanError(f"set_properties 引用未知对象: {op.object_id}")
        if op.operation is BlenderOperationKind.CONNECT_TOPOLOGY:
            missing = [ref for ref in op.references if ref not in known_objects]
            if missing:
                raise BlenderPlanError(f"connect_topology 引用未知端口: {missing}")


def validate_vectorworks_plan_capabilities(
    plan: VectorworksExecutionPlan, capabilities: VectorworksCapabilities
) -> None:
    if plan.protocol_version != capabilities.protocol_version:
        raise VectorworksPlanError("Vectorworks execution plan protocol version 不匹配")
    if plan.host_api_version != capabilities.host_api_version:
        raise VectorworksPlanError("Vectorworks host API version 不匹配")
    if plan.units not in capabilities.units:
        raise VectorworksPlanError(f"Vectorworks 不支持计划单位: {plan.units!r}")
    if (
        not capabilities.controlled_save
        or not capabilities.idempotent_receipts
        or not capabilities.semantic_snapshot
    ):
        raise VectorworksPlanError(
            "Vectorworks capability 缺少 controlled_save/idempotent_receipts/semantic_snapshot"
        )
    allowed_ops = set(capabilities.operations)
    allowed_objects = set(capabilities.object_types)
    known_objects = {op.object_id for op in plan.operations if op.operation is VectorworksOperationKind.CREATE_OBJECT}
    for op in plan.operations:
        if op.operation not in allowed_ops:
            raise VectorworksPlanError(f"Vectorworks 能力不允许操作: {op.operation.value}")
        if op.object_type not in allowed_objects:
            raise VectorworksPlanError(f"Vectorworks 能力不允许对象类型: {op.object_type.value}")
        if op.operation is VectorworksOperationKind.CREATE_OBJECT and op.object_type is VectorworksObjectType.PIPE_SEGMENT:
            if not capabilities.pipe_solid_mesh:
                raise VectorworksPlanError("Vectorworks 能力未声明 pipe_solid_mesh，拒绝直管实体计划")
            if op.geometry_kind not in capabilities.geometry_kinds:
                raise VectorworksPlanError(
                    f"Vectorworks 能力不支持直管几何类型: {op.geometry_kind!r}"
                )
        if op.operation is VectorworksOperationKind.SET_RECORD and op.object_id not in known_objects:
            raise VectorworksPlanError(f"set_record 引用未知对象: {op.object_id}")
        if op.operation is VectorworksOperationKind.CONNECT_TOPOLOGY:
            missing = [ref for ref in op.references if ref not in known_objects]
            if missing:
                raise VectorworksPlanError(f"connect_topology 引用未知端口: {missing}")


def validate_plan_capabilities(plan: Any, capabilities: Any) -> None:
    if isinstance(plan, BlenderExecutionPlan) and isinstance(capabilities, BlenderCapabilities):
        validate_blender_plan_capabilities(plan, capabilities)
        return
    if isinstance(plan, VectorworksExecutionPlan) and isinstance(capabilities, VectorworksCapabilities):
        validate_vectorworks_plan_capabilities(plan, capabilities)
        return
    raise TypeError("plan 与 capabilities 类型不匹配")


__all__ = [
    "BLENDER_COLLECTION",
    "BLENDER_HOST_API_VERSION",
    "BLENDER_PLAN_VERSION",
    "BLENDER_PROTOCOL_VERSION",
    "BLENDER_UNIT",
    "BlenderCapabilities",
    "BlenderExecutionPlan",
    "BlenderExecutionReceipt",
    "BlenderObjectType",
    "BlenderOperation",
    "BlenderOperationKind",
    "BlenderOperationReceipt",
    "BlenderPlanError",
    "BlenderPlanExecutor",
    "BlenderPrimitive",
    "BlenderReceiptStatus",
    "Coordinate",
    "CustomProperty",
    "OperationReceipt",
    "ReceiptStatus",
    "RecordField",
    "VECTORWORKS_HOST_API_VERSION",
    "VECTORWORKS_LAYER",
    "VECTORWORKS_PIPE_MESH_SEGMENTS",
    "VECTORWORKS_PLAN_VERSION",
    "VECTORWORKS_PROTOCOL_VERSION",
    "VECTORWORKS_UNIT",
    "VectorworksCapabilities",
    "VectorworksExecutionPlan",
    "VectorworksExecutionReceipt",
    "VectorworksObjectType",
    "VectorworksOperation",
    "VectorworksOperationKind",
    "VectorworksPlanError",
    "VectorworksPlanExecutor",
    "validate_blender_plan_capabilities",
    "validate_plan_capabilities",
    "validate_vectorworks_plan_capabilities",
]
