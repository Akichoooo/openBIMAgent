"""项目级工程约束覆层（ProjectConstraintOverlay）：人类经验优先 + 对话式抉择 + 审计留痕。

职责：
1. 持久化《工程规则》页的市政给排水参数配置（默认 out/project_constraints.json 或 OPENBIMAGENT_CONSTRAINTS_FILE）；
2. 硬安全底线阻断：``forbidNegativeSlope=False`` 或明显物理自相矛盾参数直接抛 ``ConstraintOverlayValidationError`` (HTTP 422)；
3. 当项目经验比国家规范标准放宽（如车行道最小覆土 < 0.70 m 或最小排水流速 < 0.60 m/s）时：
   - 未经确认前保持国标底线保护（fail-closed）并生成结构化选择问题卡片（按经验 / 恢复国标 / 自定义数值）；
   - 经用户显式确认（``confirm_human_override=True`` 或通过交互问题卡片作答）后，在物理求解与 CEGIS 修复中严格按人类经验覆写执行，并将前后对照写入 ``human_experience_overrides`` 审计记录；
4. 严格于国标的气候/地方增强约束（如严寒地区 ``localFrostDepthM > 0.80``）自动生效并抬高最小覆土要求。
"""

from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_CONSTRAINTS_FILE = _REPO_ROOT / "out" / "project_constraints.json"
_CONSTRAINTS_LOCK = threading.RLock()

STANDARD_BASELINES: dict[str, dict[str, Any]] = {
    "trafficRoadCoverMinM": {
        "direction": "min",
        "value": 0.70,
        "unit": "m",
        "clause": "GB 50289 / GB 50014 车行道最小覆土",
    },
    "pedestrianCoverMinM": {
        "direction": "min",
        "value": 0.60,
        "unit": "m",
        "clause": "GB 50014 非车行道最小覆土",
    },
    "minVelocityDrainage": {
        "direction": "min",
        "value": 0.60,
        "unit": "m/s",
        "clause": "GB 50014 重力流自清流速",
    },
    "maxVelocityDrainage": {
        "direction": "max",
        "value": 5.00,
        "unit": "m/s",
        "clause": "GB 50014 混凝土管最大允许流速",
    },
    "clearanceWaterSewerM": {
        "direction": "min",
        "value": 0.40,
        "unit": "m",
        "clause": "GB 50289 给水与排水管线最小净距",
    },
    "clearancePowerHeatM": {
        "direction": "min",
        "value": 0.50,
        "unit": "m",
        "clause": "GB 50289 电力与热力管线最小净距",
    },
}


class ConstraintOverlayValidationError(ValueError):
    """工程约束覆层违反刚性物理/规范硬底线（不可放开）。"""


class ProjectConstraintOverlay(BaseModel):
    """与前端 RulesTab EngineeringConstraintsConfig 一一对应的服务端强类型约束覆层。"""

    model_config = ConfigDict(extra="allow")

    minVelocityDrainage: float = 0.6
    maxVelocityDrainage: float = 5.0
    forbidNegativeSlope: bool = True
    localFrostDepthM: float = 0.8
    frostSafetyMarginM: float = 0.15
    trafficRoadCoverMinM: float = 0.7
    pedestrianCoverMinM: float = 0.6
    minSlopeDrainage: float | None = None
    maxManholeSpacingM: float | None = None
    clearanceWaterSewerM: float = 0.4
    clearancePowerHeatM: float = 0.5
    pressureYieldsGravity: bool = True
    dropManholeThresholdSewerM: float = 1.0
    dropManholeThresholdRainM: float = 1.5
    pipeInsulationToleranceMm: float = 50.0
    manholeWorkingSpaceRadiusM: float = 0.7
    enforcePsetCommon: bool = True
    enforceInvertElevation: bool = True

    confirm_human_override: bool = False
    human_confirmed_fields: dict[str, bool] = Field(default_factory=dict)
    override_reason: str = ""
    human_experience_overrides: list[dict[str, Any]] = Field(default_factory=list)
    active_spec_pack: str = "municipal_utility"
    packs: dict[str, dict[str, Any]] = Field(default_factory=dict)
    updated_at: str = ""

    def enforcement_status(self) -> str:
        """返回当前激活规范包在确定性求解链路中的真实执行状态。"""
        if (self.active_spec_pack or "municipal_utility") == "municipal_utility":
            return "active_deterministic_solver"
        return "stored_no_active_solver"

    def __init__(self, /, **data: Any) -> None:
        try:
            super().__init__(**data)
        except ValidationError as exc:
            for err in exc.errors():
                raw_exc = (err.get("ctx") or {}).get("error")
                if isinstance(raw_exc, ConstraintOverlayValidationError):
                    raise raw_exc from None
                msg = str(err.get("msg") or "")
                if "硬安全底线违规" in msg or "必须" in msg or "不可为负数" in msg:
                    raise ConstraintOverlayValidationError(msg) from None
            raise

    @classmethod
    def model_validate(
        cls,
        obj: Any,
        *,
        strict: bool | None = None,
        extra: Any = None,
        from_attributes: bool | None = None,
        context: Any = None,
        by_alias: bool | None = None,
        by_name: bool | None = None,
    ) -> ProjectConstraintOverlay:
        try:
            return super().model_validate(
                obj,
                strict=strict,
                extra=extra,
                from_attributes=from_attributes,
                context=context,
                by_alias=by_alias,
                by_name=by_name,
            )
        except ValidationError as exc:
            for err in exc.errors():
                raw_exc = (err.get("ctx") or {}).get("error")
                if isinstance(raw_exc, ConstraintOverlayValidationError):
                    raise raw_exc from None
                msg = str(err.get("msg") or "")
                if "硬安全底线违规" in msg or "必须" in msg or "不可为负数" in msg:
                    raise ConstraintOverlayValidationError(msg) from None
            raise

    @model_validator(mode="after")
    def _validate_hard_safety_floors(self) -> ProjectConstraintOverlay:
        if self.forbidNegativeSlope is False:
            raise ConstraintOverlayValidationError(
                "硬安全底线违规：重力流严禁逆坡（forbidNegativeSlope 必须保持 True）"
            )
        if self.trafficRoadCoverMinM <= 0:
            raise ConstraintOverlayValidationError("车行道最小覆土 trafficRoadCoverMinM 必须大于 0 m")
        if self.pedestrianCoverMinM <= 0:
            raise ConstraintOverlayValidationError("人行道最小覆土 pedestrianCoverMinM 必须大于 0 m")
        if self.minVelocityDrainage <= 0:
            raise ConstraintOverlayValidationError("最小流速 minVelocityDrainage 必须大于 0 m/s")
        if self.maxVelocityDrainage <= self.minVelocityDrainage:
            raise ConstraintOverlayValidationError(
                "最大流速 maxVelocityDrainage 必须大于最小流速 minVelocityDrainage"
            )
        if self.localFrostDepthM < 0 or self.frostSafetyMarginM < 0:
            raise ConstraintOverlayValidationError("冻土深度与安全裕度不可为负数")
        if self.clearanceWaterSewerM <= 0 or self.clearancePowerHeatM <= 0:
            raise ConstraintOverlayValidationError("管线交叉安全净距必须大于 0 m")
        if self.minSlopeDrainage is not None and self.minSlopeDrainage <= 0:
            raise ConstraintOverlayValidationError("最小设计坡度 minSlopeDrainage 必须大于 0")
        if self.maxManholeSpacingM is not None and self.maxManholeSpacingM <= 0:
            raise ConstraintOverlayValidationError("最大检查井间距 maxManholeSpacingM 必须大于 0 m")
        return self

    def detect_relaxations(self) -> list[dict[str, Any]]:
        """检测相对于国家标准底线被放宽的参数条目。"""
        relaxed: list[dict[str, Any]] = []
        for field_name, meta in STANDARD_BASELINES.items():
            val = float(getattr(self, field_name))
            std_val = float(meta["value"])
            direction = meta["direction"]
            is_relaxed = (val < std_val - 1e-9) if direction == "min" else (val > std_val + 1e-9)
            if is_relaxed:
                confirmed = bool(self.confirm_human_override or self.human_confirmed_fields.get(field_name))
                relaxed.append(
                    {
                        "field": field_name,
                        "human_value": val,
                        "standard_value": std_val,
                        "direction": direction,
                        "unit": meta["unit"],
                        "clause": meta["clause"],
                        "confirmed": confirmed,
                    }
                )
        return relaxed

    def unconfirmed_relaxations(self) -> list[dict[str, Any]]:
        """返回尚待人工二次确认的放宽项。"""
        return [item for item in self.detect_relaxations() if not item["confirmed"]]

    def build_choice_questions(self) -> list[dict[str, Any]]:
        """针对未确认放宽项构造标准化多选 + 自定义输入问题卡片载荷。"""
        questions: list[dict[str, Any]] = []
        for item in self.unconfirmed_relaxations():
            field_name = item["field"]
            hval = item["human_value"]
            sval = item["standard_value"]
            unit = item["unit"]
            questions.append(
                {
                    "title": f"工程规范与经验冲突确认：{field_name}",
                    "prompt": (
                        f"项目覆层参数 {field_name}={hval}{unit} 比《{item['clause']}》"
                        f"标准值 {sval}{unit} 放宽，请确认本轮物理求解采信方案："
                    ),
                    "category": "constraint_relaxation",
                    "allow_custom": True,
                    "custom_placeholder": f"或直接输入数值 ({unit})...",
                    "default_option_id": "use_human_experience",
                    "metadata": dict(item),
                    "options": [
                        {
                            "id": "use_human_experience",
                            "label": f"按人工经验执行 ({hval}{unit})",
                            "description": "采信项目工程经验覆写并在审计报告中记录偏离依据",
                            "recommended": True,
                            "value": hval,
                        },
                        {
                            "id": "use_national_standard",
                            "label": f"恢复国标底线 ({sval}{unit})",
                            "description": f"回退到 {item['clause']} 强制基准 {sval}{unit}",
                            "recommended": False,
                            "value": sval,
                        },
                    ],
                }
            )
        return questions

    def resolve_interactive(
        self,
        question_callback: Callable[[dict[str, Any]], Any] | None,
    ) -> ProjectConstraintOverlay:
        """若存在未确认放宽且提供了交互提问回调，逐项向用户求证并生成审计记录。"""
        pending = self.unconfirmed_relaxations()
        if not pending or question_callback is None:
            return self
        data = self.model_dump()
        confirmed_map = dict(data.get("human_confirmed_fields") or {})
        audits = list(data.get("human_experience_overrides") or [])
        now_iso = datetime.now(timezone.utc).isoformat()
        for q_payload in self.build_choice_questions():
            field_name = q_payload["metadata"]["field"]
            std_val = float(q_payload["metadata"]["standard_value"])
            ans = question_callback(q_payload)
            if isinstance(ans, dict):
                cancelled = bool(ans.get("cancelled", False))
                selected_id = ans.get("selected_id")
                custom_text = ans.get("custom_text")
            else:
                cancelled = bool(getattr(ans, "cancelled", False))
                selected_id = getattr(ans, "selected_id", None)
                custom_text = getattr(ans, "custom_text", None)
            if cancelled:
                # 取消或超时按国标安全底线回退
                data[field_name] = std_val
                confirmed_map[field_name] = True
                audits.append(
                    {
                        "field": field_name,
                        "choice": "fallback_national_standard",
                        "standard_value": std_val,
                        "effective_value": std_val,
                        "reason": "interactive_question_cancelled",
                        "confirmed_at": now_iso,
                    }
                )
                continue
            if custom_text is not None and str(custom_text).strip():
                try:
                    custom_val = float(str(custom_text).strip())
                except ValueError as exc:
                    raise ConstraintOverlayValidationError(
                        f"交互输入的自定义约束 {field_name}={custom_text!r} 不是合法数值"
                    ) from exc
                data[field_name] = custom_val
                confirmed_map[field_name] = True
                audits.append(
                    {
                        "field": field_name,
                        "choice": "custom_input",
                        "standard_value": std_val,
                        "human_value": custom_val,
                        "effective_value": custom_val,
                        "confirmed_at": now_iso,
                    }
                )
            elif selected_id == "use_national_standard":
                data[field_name] = std_val
                confirmed_map[field_name] = True
                audits.append(
                    {
                        "field": field_name,
                        "choice": "use_national_standard",
                        "standard_value": std_val,
                        "human_value": float(getattr(self, field_name)),
                        "effective_value": std_val,
                        "confirmed_at": now_iso,
                    }
                )
            else:
                confirmed_map[field_name] = True
                eff = float(getattr(self, field_name))
                audits.append(
                    {
                        "field": field_name,
                        "choice": "use_human_experience",
                        "standard_value": std_val,
                        "human_value": eff,
                        "effective_value": eff,
                        "confirmed_at": now_iso,
                    }
                )
        data["human_confirmed_fields"] = confirmed_map
        data["human_experience_overrides"] = audits
        data["updated_at"] = now_iso
        return ProjectConstraintOverlay.model_validate(data)

    def build_audit_records(self) -> list[dict[str, Any]]:
        """生成可直接嵌入求解诊断与门禁报告的经验覆盖审计清单。"""
        records: list[dict[str, Any]] = list(self.human_experience_overrides)
        recorded_fields = {r.get("field") for r in records if isinstance(r, dict)}
        now_iso = self.updated_at or datetime.now(timezone.utc).isoformat()
        for item in self.detect_relaxations():
            if item["field"] in recorded_fields:
                continue
            eff = item["human_value"] if item["confirmed"] else item["standard_value"]
            records.append(
                {
                    "field": item["field"],
                    "choice": "confirmed_human_experience" if item["confirmed"] else "unconfirmed_fallback_standard",
                    "standard_value": item["standard_value"],
                    "human_value": item["human_value"],
                    "effective_value": eff,
                    "confirmed": item["confirmed"],
                    "reason": self.override_reason or "project_constraint_overlay",
                    "recorded_at": now_iso,
                }
            )
        # 严格加强项（如严寒冻土深度 > 0.80 m）同样入账
        if self.localFrostDepthM > 0.80 + 1e-9:
            frost_cover = round(self.localFrostDepthM + self.frostSafetyMarginM, 4)
            if "frost_cover_depth" not in recorded_fields:
                records.append(
                    {
                        "field": "localFrostDepthM+frostSafetyMarginM",
                        "choice": "climate_frost_strict_override",
                        "standard_value": 0.70,
                        "human_value": frost_cover,
                        "effective_value": max(self.trafficRoadCoverMinM, frost_cover),
                        "confirmed": True,
                        "reason": "strict_frost_protection",
                        "recorded_at": now_iso,
                    }
                )
        return records

    def effective_limits(self) -> dict[str, Any]:
        """计算最终注入物理求解器与 CEGIS 的有效限值（未确认放宽按国标兜底，严寒加深自动抬升）。"""
        relaxations = {item["field"]: item for item in self.detect_relaxations()}

        def _val(field_name: str) -> float:
            cur = float(getattr(self, field_name))
            rel = relaxations.get(field_name)
            if rel is not None and not rel["confirmed"]:
                return float(rel["standard_value"])
            return cur

        driveway_cover = _val("trafficRoadCoverMinM")
        # 严寒地区明确调高冻深或安全裕度时（超过默认 0.80 + 0.15），抬高最小覆土底线
        if (self.localFrostDepthM > 0.80 + 1e-9 or self.frostSafetyMarginM > 0.15 + 1e-9) and (
            "trafficRoadCoverMinM" not in relaxations
        ):
            driveway_cover = max(driveway_cover, round(self.localFrostDepthM + self.frostSafetyMarginM, 4))

        return {
            "trafficRoadCoverMinM": driveway_cover,
            "pedestrianCoverMinM": _val("pedestrianCoverMinM"),
            "minVelocityDrainage": _val("minVelocityDrainage"),
            "maxVelocityDrainage": _val("maxVelocityDrainage"),
            "clearanceWaterSewerM": _val("clearanceWaterSewerM"),
            "clearancePowerHeatM": _val("clearancePowerHeatM"),
            "minSlopeDrainage": self.minSlopeDrainage,
            "maxManholeSpacingM": self.maxManholeSpacingM,
            "localFrostDepthM": self.localFrostDepthM,
            "frostSafetyMarginM": self.frostSafetyMarginM,
            "forbidNegativeSlope": self.forbidNegativeSlope,
            "human_experience_overrides": self.build_audit_records(),
        }


def constraints_file_path() -> Path:
    override = os.environ.get("OPENBIMAGENT_CONSTRAINTS_FILE")
    return Path(override) if override else _DEFAULT_CONSTRAINTS_FILE


def load_project_constraints() -> ProjectConstraintOverlay:
    """读取已保存的项目工程约束覆层；文件缺失或损坏时回退国标默认值。"""
    path = constraints_file_path()
    with _CONSTRAINTS_LOCK:
        if not path.is_file():
            return ProjectConstraintOverlay()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            return ProjectConstraintOverlay()
        if not isinstance(raw, dict):
            return ProjectConstraintOverlay()
        try:
            return ProjectConstraintOverlay.model_validate(raw)
        except ConstraintOverlayValidationError:
            return ProjectConstraintOverlay()


def save_project_constraints(payload: ProjectConstraintOverlay | dict[str, Any]) -> ProjectConstraintOverlay:
    """校验并原子落盘项目工程约束覆层；硬安全底线违例直接抛 ConstraintOverlayValidationError。"""
    overlay = (
        payload
        if isinstance(payload, ProjectConstraintOverlay)
        else ProjectConstraintOverlay.model_validate(payload)
    )
    now_iso = datetime.now(timezone.utc).isoformat()
    stamped = overlay.model_copy(
        update={
            "updated_at": now_iso,
            "human_experience_overrides": overlay.build_audit_records(),
        }
    )
    path = constraints_file_path()
    with _CONSTRAINTS_LOCK:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(stamped.model_dump(mode="json"), ensure_ascii=False, indent=2), encoding="utf-8")
        tmp.replace(path)
    return stamped


def reset_project_constraints() -> ProjectConstraintOverlay:
    """重置项目工程约束覆层为国标默认基准并清除覆盖文件。"""
    path = constraints_file_path()
    with _CONSTRAINTS_LOCK:
        if path.is_file():
            path.unlink()
    return ProjectConstraintOverlay()
