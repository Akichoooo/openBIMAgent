"""工作台技能目录与候选审核路由。"""

from __future__ import annotations

import re
from typing import Any

from fastapi import FastAPI
from fastapi.responses import JSONResponse


def register_skills_routes(app: FastAPI, _wb: Any = None) -> None:
    """注册技能清单、按需调用、候选批准与丢弃端点。"""

    @app.get("/api/v1/skills", summary="技能目录（渐进披露：仅 name/description 元数据 + 候选区 + 拒载清单）", tags=["Workbench"])
    async def list_skills() -> dict[str, Any]:
        from openbimagent.skills.registry import candidates_dir, default_skill_registry, load_skill

        registry = default_skill_registry()
        candidates = []
        if candidates_dir().is_dir():
            for p in sorted(candidates_dir().glob("*.md")):
                try:
                    sk = load_skill(p, source="candidate")
                    candidates.append({
                        "id": p.name,
                        "file": p.name,
                        "name": sk.name,
                        "description": sk.description,
                        "when_to_use": sk.when_to_use,
                    })
                except Exception:
                    candidates.append({
                        "id": p.name,
                        "file": p.name,
                        "name": p.stem,
                        "description": "自愈求解沉淀候选经验",
                    })
        return {
            "status": "success",
            "skills": registry.catalog(),
            "candidates": candidates,
            "rejected": registry.rejected,
        }

    @app.post("/api/v1/skills/invoke", summary="调用技能（返回完整正文；渐进披露的付费点）", tags=["Workbench"])
    async def invoke_skill(request: dict[str, Any]) -> JSONResponse:
        from openbimagent.skills.registry import default_skill_registry

        name = str(request.get("name", "")).strip()
        skill = default_skill_registry().get(name)
        if skill is None:
            return JSONResponse(status_code=404, content={"status": "error", "error": f"技能不存在: {name}"})
        return JSONResponse(content={"status": "success", "skill": {**skill.catalog_row(), "body": skill.body}})

    @app.post("/api/v1/skills/candidates/approve", summary="批准自蒸馏候选转正（fail-closed：人工门）", tags=["Workbench"])
    async def approve_candidate(request: dict[str, Any]) -> JSONResponse:
        from openbimagent.skills.registry import builtin_skills_root, candidates_dir, load_skill, reload_skills

        filename = str(request.get("file") or request.get("id") or request.get("name") or "").strip()
        if filename and not filename.endswith(".md"):
            filename = f"{filename}.md"
        if not filename or not re.fullmatch(r"[\w.\-一-鿿]+\.md", filename):
            return JSONResponse(status_code=400, content={"status": "error", "error": "候选文件名非法"})
        src = candidates_dir() / filename
        if not src.is_file():
            return JSONResponse(status_code=404, content={"status": "error", "error": f"候选不存在: {filename}"})
        try:
            skill = load_skill(src, source="distilled")
        except ValueError as exc:
            return JSONResponse(status_code=422, content={"status": "error", "error": f"候选校验失败（不予转正）: {exc}"})
        dest_dir = builtin_skills_root() / skill.name
        dest_dir.mkdir(parents=True, exist_ok=True)
        (dest_dir / "SKILL.md").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        src.unlink()
        reload_skills()
        return JSONResponse(content={"status": "success", "approved": skill.name})

    @app.post("/api/v1/skills/candidates/discard", summary="丢弃自蒸馏候选（删除候选文件；永不自动生效的另一侧门）", tags=["Workbench"])
    async def discard_candidate(request: dict[str, Any]) -> JSONResponse:
        from openbimagent.skills.registry import candidates_dir

        filename = str(request.get("file") or request.get("id") or request.get("name") or "").strip()
        if filename and not filename.endswith(".md"):
            filename = f"{filename}.md"
        if not re.fullmatch(r"[\w.\-一-鿿]+\.md", filename):
            return JSONResponse(status_code=400, content={"status": "error", "error": "候选文件名非法"})
        src = candidates_dir() / filename
        if not src.is_file():
            return JSONResponse(status_code=404, content={"status": "error", "error": f"候选不存在: {filename}"})
        src.unlink()
        return JSONResponse(content={"status": "success", "discarded": filename})
