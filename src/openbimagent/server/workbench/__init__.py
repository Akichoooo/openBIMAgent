"""工作台子路由聚合装配包（providers / mcp / skills / uploads / memory / constraints & permissions）。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI

from openbimagent.server.workbench.constraints_routes import register_constraints_routes
from openbimagent.server.workbench.mcp_routes import register_mcp_routes
from openbimagent.server.workbench.memory_routes import register_memory_routes
from openbimagent.server.workbench.providers_routes import register_providers_routes
from openbimagent.server.workbench.skills_routes import register_skills_routes
from openbimagent.server.workbench.uploads_routes import register_uploads_routes


def register_workbench_routes(app: FastAPI, facade: Any) -> None:
    """统一注册全部工作台领域子路由，并向子路由注入共享 Facade 状态。"""
    register_providers_routes(app, facade)
    register_mcp_routes(app, facade)
    register_skills_routes(app, facade)
    register_memory_routes(app, facade)
    register_uploads_routes(app, facade)
    register_constraints_routes(app, facade)


__all__ = [
    "register_constraints_routes",
    "register_mcp_routes",
    "register_memory_routes",
    "register_providers_routes",
    "register_skills_routes",
    "register_uploads_routes",
    "register_workbench_routes",
]
