"""工作台附件上传与删除路由（由 workbench_io Facade 注入共享状态对象）。"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse


def register_uploads_routes(app: FastAPI, wb: Any) -> None:
    """注册附件清单查询、原始字节流上传与删除端点。"""

    @app.get("/api/v1/uploads", summary="上传附件清单（manifest 索引）", tags=["Workbench"])
    async def list_uploads() -> dict[str, Any]:
        with wb._uploads_lock:
            items = wb._read_upload_index(wb._uploads_dir())
        return {"status": "success", "items": items}

    @app.post("/api/v1/uploads", summary="上传附件（原始字节流；sha256 manifest 落盘）", tags=["Workbench"])
    async def upload_file(request: Request) -> JSONResponse:
        data = await request.body()
        if not data:
            return JSONResponse(status_code=400, content={"status": "error", "error": "空 body"})
        if len(data) > wb._MAX_UPLOAD_BYTES:
            return JSONResponse(status_code=413, content={"status": "error", "error": "超过 64MB 上限"})
        original = request.query_params.get("name") or request.headers.get("x-filename") or "file.bin"
        uploads = wb._uploads_dir()
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        stored = f"{stamp}_{uuid4().hex[:6]}_{wb._safe_filename(original)}"
        with wb._uploads_lock:
            uploads.mkdir(parents=True, exist_ok=True)
            try:
                (uploads / stored).write_bytes(data)
                item = {
                    "id": stored,
                    "name": Path(original).name,
                    "size": len(data),
                    "sha256": hashlib.sha256(data).hexdigest(),
                    "uploaded_at": stamp,
                }
                index = wb._read_upload_index(uploads)
                index.append(item)
                (uploads / wb._UPLOAD_INDEX).write_text(json.dumps(index, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError as exc:
                return JSONResponse(status_code=500, content={"status": "error", "error": f"落盘失败: {exc}"})
        return JSONResponse(content={"status": "success", "item": item})

    @app.delete("/api/v1/uploads/{item_id}", summary="删除上传附件（manifest 移除 + 文件删除；id 即落盘文件名）", tags=["Workbench"])
    async def delete_upload(item_id: str) -> JSONResponse:
        uploads = wb._uploads_dir()
        safe = Path(item_id).name
        if safe != item_id or not item_id:
            return JSONResponse(status_code=400, content={"status": "error", "error": "非法附件 id"})
        with wb._uploads_lock:
            index = wb._read_upload_index(uploads)
            item = next((it for it in index if it.get("id") == item_id), None)
            if item is None:
                return JSONResponse(status_code=404, content={"status": "error", "error": f"附件不存在: {item_id}"})
            target = uploads / safe
            try:
                if target.is_file():
                    target.unlink()
                remaining = [it for it in index if it.get("id") != item_id]
                (uploads / wb._UPLOAD_INDEX).write_text(json.dumps(remaining, ensure_ascii=False, indent=1), encoding="utf-8")
            except OSError as exc:
                return JSONResponse(status_code=500, content={"status": "error", "error": f"删除失败: {exc}"})
        return JSONResponse(content={"status": "success", "deleted": item_id})
