"""工作台工程约束覆层（Constraints Overlay）与全局权限档位（Permissions）路由。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import ValidationError


def register_constraints_routes(app: FastAPI, _wb: Any = None) -> None:
    """注册工程规则约束同步端点与全局四档权限切换端点。"""

    @app.get(
        "/api/v1/settings/constraints",
        summary="读取项目工程约束覆层及与国标差异摘要",
        tags=["Workbench"],
    )
    async def get_constraints_settings() -> dict[str, Any]:
        from openbimagent.utility.constraint_overlay import load_project_constraints

        overlay = load_project_constraints()
        return {
            "status": "success",
            "constraints": overlay.model_dump(mode="json"),
            "enforcement_status": overlay.enforcement_status(),
            "effective_limits": overlay.effective_limits(),
            "relaxations": overlay.detect_relaxations(),
            "requires_confirmation": bool(overlay.unconfirmed_relaxations()),
            "choice_questions": overlay.build_choice_questions(),
            "human_experience_overrides": overlay.build_audit_records(),
        }

    @app.put(
        "/api/v1/settings/constraints",
        summary="保存项目工程约束覆层（拦截硬底线违规 422；放宽国标返回抉择确认卡片）",
        tags=["Workbench"],
    )
    async def put_constraints_settings(request: Request) -> JSONResponse:
        from openbimagent.utility.constraint_overlay import (
            ConstraintOverlayValidationError,
            load_project_constraints,
            save_project_constraints,
        )

        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON 对象"})
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON 对象"})
        raw_payload = body.get("constraints") if isinstance(body.get("constraints"), dict) else body
        if "confirm_human_override" in body and "confirm_human_override" not in raw_payload:
            raw_payload = {**raw_payload, "confirm_human_override": body["confirm_human_override"]}
        existing = load_project_constraints().model_dump(mode="json")
        merged_packs = {**(existing.get("packs") or {}), **(raw_payload.get("packs") or {})}
        merged_payload = {**existing, **raw_payload, "packs": merged_packs}
        try:
            saved = save_project_constraints(merged_payload)
        except (ConstraintOverlayValidationError, ValidationError, ValueError) as exc:
            return JSONResponse(
                status_code=422,
                content={
                    "status": "error",
                    "code": "hard_safety_violation",
                    "error": str(exc),
                },
            )
        from openbimagent.audit import log_audit

        overrides = saved.build_audit_records()
        log_audit("constraints_update", {"overrides": overrides, "confirmed": saved.confirm_human_override})
        return JSONResponse(
            content={
                "status": "success",
                "constraints": saved.model_dump(mode="json"),
                "enforcement_status": saved.enforcement_status(),
                "effective_limits": saved.effective_limits(),
                "relaxations": saved.detect_relaxations(),
                "requires_confirmation": bool(saved.unconfirmed_relaxations()),
                "choice_questions": saved.build_choice_questions(),
                "human_experience_overrides": overrides,
            }
        )

    @app.delete(
        "/api/v1/settings/constraints",
        summary="重置工程约束覆层为国标基准默认值",
        tags=["Workbench"],
    )
    async def delete_constraints_settings() -> JSONResponse:
        from openbimagent.utility.constraint_overlay import reset_project_constraints

        reset = reset_project_constraints()
        return JSONResponse(
            content={
                "status": "success",
                "constraints": reset.model_dump(mode="json"),
                "enforcement_status": reset.enforcement_status(),
                "effective_limits": reset.effective_limits(),
                "relaxations": [],
                "requires_confirmation": False,
                "choice_questions": [],
            }
        )

    @app.get(
        "/api/v1/settings/permissions",
        summary="读取全局本地运行权限四档位及元信息",
        tags=["Workbench"],
    )
    async def get_permission_mode_settings() -> dict[str, Any]:
        from openbimagent.core.permissions import (
            LOCAL_PERMISSION_MODE_META,
            get_process_permission_mode,
        )

        current = get_process_permission_mode()
        return {
            "status": "success",
            "permission_mode": current.value,
            "meta": LOCAL_PERMISSION_MODE_META[current],
            "modes": [{"id": mode.value, **meta} for mode, meta in LOCAL_PERMISSION_MODE_META.items()],
        }

    @app.put(
        "/api/v1/settings/permissions",
        summary="切换全局本地运行权限档位（request_review / default / auto / turbo）",
        tags=["Workbench"],
    )
    async def put_permission_mode_settings(request: Request) -> JSONResponse:
        from openbimagent.core.permissions import (
            LOCAL_PERMISSION_MODE_META,
            set_process_permission_mode,
        )

        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON 对象"})
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON 对象"})
        raw_mode = body.get("permission_mode") if "permission_mode" in body else body.get("mode")
        if not raw_mode:
            return JSONResponse(status_code=400, content={"status": "error", "error": "permission_mode 不能为空"})
        try:
            updated = set_process_permission_mode(raw_mode)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"status": "error", "error": f"非法权限档位: {exc}"})
        from openbimagent.audit import log_audit

        log_audit("permission_mode_update", {"permission_mode": updated.value})
        return JSONResponse(
            content={
                "status": "success",
                "permission_mode": updated.value,
                "meta": LOCAL_PERMISSION_MODE_META[updated],
            }
        )
