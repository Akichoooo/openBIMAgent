"""工作台长期记忆管理路由。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse


def register_memory_routes(app: FastAPI, _wb: Any = None) -> None:
    """注册长期记忆查询、记录与删除端点。"""

    @app.get("/api/v1/memory", summary="读取长期记忆（MEMORY.md/USER.md 带行号条目；读取免费）", tags=["Workbench"])
    async def get_memory(n: int = 100) -> dict[str, Any]:
        from openbimagent.core.memory import default_memory_store

        store = default_memory_store()
        return {
            "status": "success",
            "memory": store.read_entries("memory", n),
            "user": store.read_entries("user", n),
            "root": str(store.root),
        }

    @app.post("/api/v1/memory/record", summary="写入长期记忆（prompt 策略门：confirm=true 人工确认语义）", tags=["Workbench"])
    async def record_memory(request: dict[str, Any]) -> JSONResponse:
        from openbimagent.core.plugin import (
            PluginPolicyForbiddenError,
            PluginPolicyPromptRequiredError,
            default_plugin_registry,
        )

        entry = str(request.get("entry") or request.get("text") or "").strip()
        file_key = str(request.get("file", "memory")).strip()
        confirm = bool(request.get("confirm", False))
        try:
            result = default_plugin_registry.invoke("memory:record", file=file_key, entry=entry, confirm=confirm)
        except PluginPolicyForbiddenError as exc:
            return JSONResponse(status_code=403, content={"status": "error", "code": exc.code, "error": str(exc)})
        except PluginPolicyPromptRequiredError as exc:
            return JSONResponse(status_code=409, content={"status": "error", "error": str(exc), "need_confirm": True})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"status": "error", "error": str(exc)})
        return JSONResponse(content={"status": "success", "recorded": result})

    @app.post("/api/v1/memory/delete", summary="删除长期记忆条目（prompt 策略门；按物理行号）", tags=["Workbench"])
    async def delete_memory(request: dict[str, Any]) -> JSONResponse:
        from openbimagent.core.plugin import (
            PluginPolicyForbiddenError,
            PluginPolicyPromptRequiredError,
            default_plugin_registry,
        )

        file_key = str(request.get("file", "memory")).strip()
        confirm = bool(request.get("confirm", False))
        try:
            line = int(request.get("line", 0))
        except (TypeError, ValueError):
            return JSONResponse(status_code=400, content={"status": "error", "error": "line 必须是正整数"})
        try:
            result = default_plugin_registry.invoke("memory:delete", file=file_key, line=line, confirm=confirm)
        except PluginPolicyForbiddenError as exc:
            return JSONResponse(status_code=403, content={"status": "error", "code": exc.code, "error": str(exc)})
        except PluginPolicyPromptRequiredError as exc:
            return JSONResponse(status_code=409, content={"status": "error", "error": str(exc), "need_confirm": True})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"status": "error", "error": str(exc)})
        if not result.get("deleted"):
            return JSONResponse(status_code=404, content={"status": "error", "error": f"行号不存在: {file_key}#{line}"})
        return JSONResponse(content={"status": "success", "deleted": result})
