"""工作台 MCP Server 配置、CAD 宿主管理与工具集路由。"""

from __future__ import annotations

import asyncio
import json
import os
import re
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse


def register_mcp_routes(app: FastAPI, wb: Any) -> None:
    """注册第三方 MCP server、CAD 宿主状态重启与工具集预设切换端点。"""

    @app.get(
        "/api/v1/settings/mcp",
        summary="读取 MCP server 配置（本地持久化文件优先，回读 env；tools 为已挂载 server 的能力清单）",
        tags=["Workbench"],
    )
    async def get_mcp_settings() -> dict[str, Any]:
        with wb._mcp_lock:
            config = wb._read_mcp_config()
        return {
            "status": "success",
            "config": config,
            "tools": wb._mcp_tools_payload(),
            "path": str(wb._mcp_config_path()),
            "env_configured": bool(os.environ.get("OPENBIMAGENT_MCP_SERVERS", "").strip()),
        }

    @app.put(
        "/api/v1/settings/mcp",
        summary="保存 MCP server 配置：写 mcp_servers.local.json + 同步进程环境（重启后挂载；支持 mcpServers 包装格式）",
        tags=["Workbench"],
    )
    async def put_mcp_settings(request: dict[str, Any]) -> JSONResponse:
        config = request.get("config")
        if isinstance(config, dict) and "mcpServers" in config and isinstance(config.get("mcpServers"), dict):
            config = config["mcpServers"]
        if not isinstance(config, dict):
            return JSONResponse(status_code=400, content={"status": "error", "error": "config 必须是对象（server 名 → 连接配置）或含 mcpServers 键"})
        name_re = re.compile(r"^[a-z0-9][a-z0-9\-_]{0,31}$")
        for name, entry in config.items():
            if not name_re.fullmatch(str(name)):
                return JSONResponse(status_code=400, content={"status": "error", "error": f"server 名非法（需小写 slug）: {name}"})
            if not isinstance(entry, dict):
                return JSONResponse(status_code=400, content={"status": "error", "error": f"server {name} 条目必须是对象"})
            if not entry.get("disabled"):
                if not entry.get("url") and not entry.get("command"):
                    return JSONResponse(status_code=400, content={"status": "error", "error": f"server {name} 缺少 url 或 command"})
        with wb._mcp_lock:
            path = wb._mcp_config_path()
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
            tmp.replace(path)
            wb._apply_mcp_env(config)
        return JSONResponse(content={"status": "success", "saved": len(config), "path": str(path)})

    @app.delete(
        "/api/v1/settings/mcp",
        summary="恢复默认：删除本地持久化文件并按启动前 env 原值重置",
        tags=["Workbench"],
    )
    async def delete_mcp_settings() -> JSONResponse:
        path = wb._mcp_config_path()
        with wb._mcp_lock:
            if path.is_file():
                path.unlink()
            if wb._INITIAL_MCP_ENV_CAPTURED:
                if wb._INITIAL_MCP_ENV is None:
                    os.environ.pop("OPENBIMAGENT_MCP_SERVERS", None)
                else:
                    os.environ["OPENBIMAGENT_MCP_SERVERS"] = wb._INITIAL_MCP_ENV
                wb._INITIAL_MCP_ENV_CAPTURED = False
            default_cfg = wb._read_mcp_config()
        return JSONResponse(content={"status": "success", "config": default_cfg})

    @app.get("/api/v1/hosts", summary="CAD 宿主状态（HostSupervisor：up/down/restarting/external；VW 恒 external 不伪探测）", tags=["Workbench"])
    async def hosts_status() -> dict[str, Any]:
        from openbimagent.mcp_clients.supervisor import STATE_EXTERNAL, STATE_UP, default_host_supervisor

        raw_hosts = await asyncio.to_thread(default_host_supervisor().status)
        hosts = []
        for h in raw_hosts:
            hosts.append(
                {
                    **h,
                    "connected": True if h["state"] == STATE_UP else (None if h["state"] == STATE_EXTERNAL else False),
                }
            )
        return {"status": "success", "hosts": hosts}

    @app.post("/api/v1/hosts/{host_id}/restart", summary="有界退避重启宿主（仅 Blender 且配置 exe；超限/未配置/VW 如实拒绝）", tags=["Workbench"])
    async def host_restart(host_id: str) -> JSONResponse:
        from openbimagent.mcp_clients.supervisor import default_host_supervisor

        try:
            state = default_host_supervisor().restart(host_id)
        except KeyError as exc:
            return JSONResponse(status_code=404, content={"status": "error", "error": str(exc)})
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"status": "error", "error": str(exc)})
        return JSONResponse(content={"status": "success", "host": state.to_dict()})

    @app.get("/api/v1/toolset", summary="当前工具集预设与可选项（能力面收敛）与本地引擎真实探测", tags=["Workbench"])
    async def get_toolset() -> dict[str, Any]:
        import shutil
        from pathlib import Path

        from openbimagent.core.toolset import TOOLSET_PRESETS, current_toolset

        oscad_path = shutil.which("openscad")
        if not oscad_path and os.name == "nt":
            for candidate in (
                r"C:\Program Files\OpenSCAD\openscad.exe",
                r"C:\Program Files (x86)\OpenSCAD\openscad.exe",
            ):
                if Path(candidate).is_file():
                    oscad_path = candidate
                    break
        return {
            "status": "success",
            "current": current_toolset(),
            "presets": {k: (list(v) if v else ["*"]) for k, v in TOOLSET_PRESETS.items()},
            "engines": {
                "openscad": {
                    "available": bool(oscad_path),
                    "path": oscad_path,
                    "fallback": "内置 Python CSG 几何内核",
                },
                "python_csg": {"available": True, "path": None},
                "ifc_kernel": {"available": True, "path": None},
            },
        }

    @app.put("/api/v1/toolset", summary="切换工具集预设（minimal/modeling/full；未知名 fail-closed 400）", tags=["Workbench"])
    async def put_toolset(request: dict[str, Any]) -> JSONResponse:
        from openbimagent.core.toolset import set_toolset

        name = str(request.get("name") or request.get("preset") or "").strip()
        try:
            set_toolset(name)
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"status": "error", "error": str(exc)})
        return JSONResponse(content={"status": "success", "current": name})
