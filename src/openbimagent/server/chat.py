"""工作台对话端点：composer 普通文本 → 真实 LLM 循环（P0-2）。

设计（对照主流 agent 的对话主循环，与「新建任务」pipeline 路径解耦）：
- 端点 ``POST /api/v1/chat``，body ``{message, session_id?}``；属变更方法，天然被 workbench token 守卫。
- 模型 = 基线模型（``llm_baseline.local.toml``，与设置页「设为基线」同一数据源）；
  缺 key/缺 base_url 时 fail-closed 返回 422 引导语，绝不假成功。
- 会话持久化：给定 ``session_id`` 时，用户消息与助手回复成对落 Session JSONL
  （与 pipeline 共用同一事件源——SSE/轮询/导出/检索全部复用，不另起存储）。
- 上下文 = 同会话最近 N 条 message 事件 + 系统提示（BIM 工程助手人设）。
- LLM 调用走 providers.dialects（openai-completions 方言，与 registry 同一底座），
  外层套一次有界重试（429/5xx/瞬时网络错误），不做降级链（对话不吞错，直接可见）。
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import threading
import time
from pathlib import Path
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.responses import StreamingResponse

from openbimagent.env import sanitize_no_proxy
from openbimagent.providers.dialects import (
    Dialect,
    PROVIDER_TYPE_MAP,
    chat as dialect_chat,
    reasoning_payload,
    stream_openai_completions,
    stream_openai_responses,
)

_REPO_ROOT = Path(__file__).resolve().parents[3]
_DEFAULT_BASELINE = _REPO_ROOT / "config" / "llm_baseline.local.toml"
_PLACEHOLDER_PREFIX = "sk-replace-me"

#: 同会话取多少条历史 message 作为上下文（防 context 爆炸；足够维持多轮指代）
_HISTORY_LIMIT = 20
#: 请求超时（秒）——与基线评测配置 request_timeout_s 缺省一致
_TIMEOUT_S = 60
#: 有界重试（429/5xx/瞬时网络）；对话路径不静默降级，失败直接回显
_RETRY_MAX = 2
_RETRY_BASE_MS = 800

_SYSTEM_PROMPT = (
    "你是 openBIMAgent 数字化工程工作台的对话助手，专注市政管网（GB 50289-2016）与 BIM 生成式设计。"
    "回答保持工程口径：涉及净距、覆土、坡度、管径时给出规范条文依据；"
    "需要真实求解、CAD 写盘交付或多步 pipeline 时，引导用户点击「新任务」发起运行（含审批门），"
    "而不是口头模拟执行结果。中文简洁作答。"
)

_baseline_lock = threading.Lock()


def _baseline_path() -> Path:
    override = os.environ.get("OPENBIMAGENT_LLM_BASELINE")
    return Path(override) if override else _DEFAULT_BASELINE


def _read_baseline() -> dict[str, Any]:
    import tomllib

    path = _baseline_path()
    if not path.is_file():
        return {}
    try:
        return tomllib.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def _resolve_llm() -> tuple[str, str, str] | None:
    """(model, base_url, api_key)；若 baseline 为空则回退至首个已启用的自定义供应商。"""
    sanitize_no_proxy()
    raw = _read_baseline()
    model = str(raw.get("model", "")).strip()
    base_url = str(raw.get("base_url", "")).strip().rstrip("/")
    api_key = str(raw.get("api_key", "")).strip()
    if api_key.startswith(_PLACEHOLDER_PREFIX):
        api_key = ""
    if model and base_url and api_key:
        return model, base_url, api_key

    # 回退至自定义供应商列表
    try:
        from openbimagent.server.workbench_io import _read_custom_providers
        for cp in _read_custom_providers():
            if cp.get("enabled", True) and cp.get("base_url") and cp.get("api_key"):
                b_url = str(cp.get("base_url", "")).strip().rstrip("/")
                a_key = str(cp.get("api_key", "")).strip()
                models = cp.get("models") or []
                for m in models:
                    m_name = m.get("name") or m.get("id")
                    if m_name:
                        return str(m_name), b_url, a_key
    except Exception:
        pass
    return None


from openbimagent.server.paths import register_llm_resolver as _register_llm_resolver  # noqa: E402

_register_llm_resolver(_resolve_llm)


def _session_history(session_id: str) -> list[dict[str, str]]:
    """读同会话最近 N 条 message 事件 → OpenAI messages 形态（无会话返回空）。"""
    from openbimagent.session.schema import EventType
    from openbimagent.session.store import SessionStore

    override = os.environ.get("OPENBIMAGENT_SESSIONS_DIR")
    sessions_dir = Path(override) if override else _REPO_ROOT / "out" / "sessions"
    path = sessions_dir / f"{session_id}.jsonl"
    if not path.is_file():
        return []
    try:
        store = SessionStore(path)
        messages: list[dict[str, str]] = []
        for event in store.get_event_chain():
            if event.type != EventType.MESSAGE:
                continue
            payload = event.payload
            if isinstance(payload, dict):  # 原始 dict 形态（旁路写入）
                if payload.get("is_error"):
                    continue  # 失败留痕只给用户看，不回喂模型污染上下文
                role = str(payload.get("role", ""))
                content = str(payload.get("content", ""))
            else:  # MessagePayload pydantic 模型（.get 会 AttributeError，被 except 吞成空历史）
                if getattr(payload, "is_error", False):
                    continue
                role = str(getattr(payload, "role", ""))
                content = str(getattr(payload, "content", ""))
            if role in ("user", "assistant") and content.strip():
                messages.append({"role": role, "content": content})
        return messages[-_HISTORY_LIMIT:]
    except Exception:
        return []


def _append_message(
    session_id: str,
    role: str,
    content: str,
    *,
    extra: dict[str, Any] | None = None,
) -> bool:
    """向会话 JSONL 追加一条 message 事件（事件溯源，只增不改）。

    已存在会话文件（含新建尚未写入的 0 字节文件）或已在 index.json 登记的会话一律落盘，
    保证失败/中断也不丢账本；从未登记的陌生 session_id 不隐式新建幽灵会话。
    返回是否实际写入。
    """
    from openbimagent.session.schema import EventType
    from openbimagent.session.store import SessionStore

    if not session_id or session_id == "__new__":
        return False
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_")
    if not safe:
        return False
    override = os.environ.get("OPENBIMAGENT_SESSIONS_DIR")
    sessions_dir = Path(override) if override else _REPO_ROOT / "out" / "sessions"
    path = sessions_dir / f"{safe}.jsonl"
    if not path.is_file():
        registered = False
        index_path = sessions_dir / "index.json"
        if index_path.is_file():
            try:
                idx = json.loads(index_path.read_text(encoding="utf-8"))
                registered = any(e.get("id") == safe for e in idx.get("sessions", []))
            except Exception:
                registered = False
        if not registered:
            return False
        sessions_dir.mkdir(parents=True, exist_ok=True)
        path.touch(exist_ok=True)
    payload: dict[str, Any] = {"role": role, "content": content}
    if extra:
        payload.update(extra)
    store = SessionStore(path)
    store.append_new(EventType.MESSAGE, payload)
    return True


def _no_llm_payload() -> dict[str, Any]:
    return {
        "status": "error",
        "code": "llm_not_configured",
        "error": "未配置可用模型 API Key。本产品的核心是模型驱动的 Harness，未配置 Key 时不会运行离线模板。请到「设置 → 模型服务」填写 API Key、将模型设为当前模型并点击「测试连接」。",
        "hint": "openSettingsAt('models')",
        "action": "open_settings_models",
    }


def _resolve_dialect_and_headers(model: str, base_url: str) -> tuple[Dialect, dict[str, str] | None]:
    """Resolve provider dialect & default headers from baseline, custom_providers, or models.toml."""
    raw = _read_baseline()
    explicit = str(raw.get("provider_type") or raw.get("api_format") or raw.get("dialect") or "").strip().lower()
    if explicit in PROVIDER_TYPE_MAP:
        return PROVIDER_TYPE_MAP[explicit], None

    norm_base = base_url.strip().rstrip("/")
    try:
        from openbimagent.server.workbench_io import _read_custom_providers

        for cp in _read_custom_providers():
            cp_base = str(cp.get("base_url") or "").strip().rstrip("/")
            fmt = str(cp.get("api_format") or "").strip().lower()
            if cp_base == norm_base and fmt in PROVIDER_TYPE_MAP:
                return PROVIDER_TYPE_MAP[fmt], None
    except Exception:
        pass

    try:
        from openbimagent.providers.registry import DEFAULT_CONFIG_PATH, ModelRegistry

        if DEFAULT_CONFIG_PATH.is_file():
            reg = ModelRegistry.load(DEFAULT_CONFIG_PATH)
            spec = reg.models.get(model)
            if spec is not None and spec.provider in reg.providers:
                prov = reg.providers[spec.provider]
                if prov.type in PROVIDER_TYPE_MAP:
                    return PROVIDER_TYPE_MAP[prov.type], dict(prov.default_headers or {}) or None
            for prov in reg.providers.values():
                if prov.base_url and prov.base_url.strip().rstrip("/") == norm_base and prov.type in PROVIDER_TYPE_MAP:
                    return PROVIDER_TYPE_MAP[prov.type], dict(prov.default_headers or {}) or None
    except Exception:
        pass

    return Dialect.OPENAI_COMPLETIONS, None


def _call_llm(
    model: str,
    base_url: str,
    api_key: str,
    messages: list[dict[str, Any]],
    *,
    dialect: Dialect | None = None,
    default_headers: dict[str, str] | None = None,
) -> dict[str, Any]:
    """单次方言调用 + 有界重试（429/5xx/瞬时网络）；4xx 不重试（鉴权/参数错直接见错）。"""
    from openbimagent.providers.adapter import call_with_resilience

    eff_dialect, eff_headers = (
        (dialect, default_headers) if dialect is not None else _resolve_dialect_and_headers(model, base_url)
    )
    return call_with_resilience(
        lambda _attempt_diag: dialect_chat(
            eff_dialect,
            model=model,
            messages=messages,
            base_url=base_url,
            api_key=api_key,
            timeout_s=_TIMEOUT_S,
            default_headers=eff_headers,
        ),
        retry_max=_RETRY_MAX,
        base_ms=_RETRY_BASE_MS,
        model_name=model,
        provider_name="workbench-chat",
        endpoint=base_url,
        retry_predicate=_is_retryable,
    )


def _is_retryable(exc: Exception) -> bool:
    """429/5xx/网络层瞬时故障才重试；与 registry._is_retryable 同口径（对话路径不复用熔断器）。"""
    from openbimagent.providers.adapter import is_retryable_error

    return is_retryable_error(exc)


def _extract_text(completion: dict[str, Any]) -> str:
    """OpenAI chat.completion 形态 → 文本（choices[0].message.content；缺字段如实报空）。"""
    try:
        content = completion["choices"][0]["message"]["content"]
        return str(content or "").strip()
    except (KeyError, IndexError, TypeError):
        return ""


def _clean_ref_text(val: Any, limit: int = 120) -> str:
    return re.sub(r"[\r\n\x00-\x1f]+", " ", str(val or "")).strip()[:limit]


def _lookup_ir_ref_summary(session_id: str, obj_id: str) -> str:
    """Best-effort, read-only lookup of a referenced node/segment in the session's workflow store."""
    if not session_id or not obj_id:
        return ""
    try:
        from openbimagent.server.municipal_workflow import MunicipalWorkflowStore
        from openbimagent.server.paths import get_default_workflow_store, sessions_dir

        target_root = (sessions_dir() / "municipal").resolve()
        store = get_default_workflow_store()
        if store is None or Path(getattr(store, "root", "")).resolve() != target_root:
            store = MunicipalWorkflowStore(target_root)
        state = store.get(session_id)
    except Exception:
        return ""
    if not isinstance(state, dict):
        return ""
    cand = state.get("candidate") if isinstance(state.get("candidate"), dict) else {}
    for node in cand.get("nodes") or []:
        if isinstance(node, dict) and str(node.get("node_id") or "") == obj_id:
            parts = [
                f"{k}={node[k]}"
                for k in ("x_m", "y_m", "ground_elevation_m", "invert_anchor_m")
                if node.get(k) is not None
            ]
            if parts:
                return f"节点 {obj_id} ({', '.join(parts)})"[:220]
    for seg in cand.get("segments") or []:
        if isinstance(seg, dict) and str(seg.get("segment_id") or "") == obj_id:
            parts = [
                f"{k}={seg[k]}"
                for k in (
                    "start_node_id",
                    "end_node_id",
                    "diameter_mm",
                    "inner_diameter_mm",
                    "outer_diameter_mm",
                    "design_slope",
                    "surface_context",
                )
                if seg.get(k) is not None
            ]
            if parts:
                return f"管段 {obj_id} ({', '.join(parts)})"[:220]
    return ""


def _format_refs_context(raw_refs: Any, session_id: str = "") -> str:
    """将前端 @mention refs 规范化为有界只读提示段（不读取宿主文件系统路径）。"""
    if not isinstance(raw_refs, list) or not raw_refs:
        return ""
    lines: list[str] = []
    seen: set[tuple[str, str]] = set()
    for item in raw_refs:
        if not isinstance(item, dict):
            continue
        kind = _clean_ref_text(item.get("kind"), 16).lower()
        name = _clean_ref_text(item.get("name"), 120)
        if kind not in {"ir", "rule", "file", "memory"} or not name:
            continue
        if kind == "file":
            # 仅保留文件名，绝不回显或探测本地目录路径
            name = Path(name.replace("\\", "/")).name
            if not name or name in {".", ".."}:
                continue
        key = (kind, name)
        if key in seen:
            continue
        seen.add(key)
        extra = _lookup_ir_ref_summary(session_id, name) if kind == "ir" else ""
        entry = f"- @{kind}:{name}" + (f" -> {extra}" if extra else "")
        lines.append(entry[:220])
        if len(lines) >= 8:
            break
    if not lines:
        return ""
    section = "[用户显式引用上下文]\n" + "\n".join(lines)
    return section[:1500]


def add_chat(app: FastAPI) -> None:
    """注册 POST /api/v1/chat（由 build_demo_app 调用；变更方法，受 token 守卫）。"""

    @app.post(
        "/api/v1/chat",
        summary="对话主循环：composer 普通文本 → 基线 LLM 真实回复（会话事件成对落盘）",
        tags=["Workbench"],
    )
    async def workbench_chat(request: Request) -> JSONResponse:
        try:
            body: dict[str, Any] = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体须为 JSON"})
        message = str(body.get("message", "")).strip()
        session_id = str(body.get("session_id", "") or "").strip()
        session_id = "".join(c for c in session_id if c.isalnum() or c in "-_")
        if not message:
            return JSONResponse(status_code=400, content={"status": "error", "error": "消息不能为空"})
        if len(message) > 8000:
            return JSONResponse(status_code=413, content={"status": "error", "error": "消息过长（>8000 字符）"})

        resolved = _resolve_llm()
        if resolved is None:
            return JSONResponse(status_code=422, content=_no_llm_payload())
        model, base_url, api_key = resolved

        history = _session_history(session_id) if session_id else []
        sys_prompt = _SYSTEM_PROMPT
        refs_ctx = _format_refs_context(body.get("refs"), session_id)
        if refs_ctx:
            sys_prompt += "\n" + refs_ctx
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_prompt},
            *history,
            {"role": "user", "content": message},
        ]
        # 先读历史再落盘 user，确保失败也能在账本看到提问且历史不重复
        try:
            _append_message(session_id, "user", message)
        except Exception:
            pass
        try:
            _t0 = time.monotonic()
            completion = await asyncio.to_thread(_call_llm, model, base_url, api_key, messages)
            latency_ms = int((time.monotonic() - _t0) * 1000)
        except Exception as exc:
            detail = _friendly_stream_error(exc)
            try:
                _append_message(session_id, "assistant", detail, extra={"is_error": True})
            except Exception:
                pass
            return JSONResponse(
                status_code=502,
                content={"status": "error", "error": detail},
            )
        reply = _extract_text(completion)
        usage = completion.get("usage") or {}
        if not reply:
            empty_msg = "模型返回为空（未收到任何正文内容），请稍后重试或更换模型。"
            try:
                _append_message(session_id, "assistant", empty_msg, extra={"is_error": True})
            except Exception:
                pass
            return JSONResponse(
                status_code=502,
                content={"status": "error", "error": empty_msg},
            )

        try:
            _append_message(session_id, "assistant", reply, extra={"usage": usage} if usage else None)
        except Exception:
            pass
        # 真实调用入用量流水账（append-only out/usage_log.jsonl；设置页「用量」仪表盘数据源）
        try:
            from openbimagent.server.usage_ledger import record_call

            record_call(
                model=model,
                prompt_tokens=usage.get("prompt_tokens"),
                completion_tokens=usage.get("completion_tokens"),
                total_tokens=usage.get("total_tokens"),
                source="chat",
                session_id=session_id or None,
                latency_ms=latency_ms,
            )
        except Exception:
            pass  # 记账失败不影响对话主流程
        return JSONResponse(
            content={
                "status": "success",
                "reply": reply,
                "model": model,
                "session_id": session_id or None,
                "persisted": bool(session_id),
                "usage": {
                    "prompt_tokens": usage.get("prompt_tokens"),
                    "completion_tokens": usage.get("completion_tokens"),
                    "total_tokens": usage.get("total_tokens"),
                    "latency_ms": latency_ms,
                },
            }
        )


def _sse(event: str, data: dict[str, Any]) -> str:
    """SSE 帧：event + JSON data（前端 fetch 流按 \n\n 分帧解析）。"""
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


def _friendly_stream_error(exc: Exception) -> str:
    """上游异常 → 对话可读口径（与非流式 /chat 的 502 语义一致）。"""
    detail = str(exc)
    if "401" in detail or "Unauthorized" in detail:
        detail = "鉴权未通过（HTTP 401）：请检查该供应商的 API Key"
    return f"上游模型调用失败：{detail[:300]}"


def add_chat_stream(app: FastAPI) -> None:
    """注册 POST /api/v1/chat/stream（真流式 SSE；由 build_demo_app 调用，受 token 守卫）。

    对照主流 agent（ZCode/Codex/OpenAI playground）的流式口径：
    - 上游走 ``stream_openai_completions`` 逐行消费，逐 delta 下发 ``event: delta``；
      reasoning 模型的思维链走 ``event: reasoning``（前端思考态展示，不落会话）。
    - 仅在**尚未产出任何正文**时的瞬时故障（429/5xx/网络）才有界重试；正文一旦开始
      流出就不再重试（半截内容不能重复投递）。
    - 中断（用户点停止/关页面）：cancel_event 置位即断上游，已生成的部分照常成对落
      Session JSONL（对齐 Codex/ZCode 中断语义——已见内容不丢）。
    - 事件序列：meta → (reasoning|delta)* → usage? → done；异常路径以 error 事件收尾。
    """

    @app.post(
        "/api/v1/chat/stream",
        summary="对话流式端点：逐字下发正文/思维链分片（SSE），结束成对落盘并记账",
        tags=["Workbench"],
        response_model=None,  # 返回 StreamingResponse | JSONResponse 二态：响应模型交给实际返回对象
    )
    async def workbench_chat_stream(request: Request):
        try:
            body: dict[str, Any] = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体须为 JSON"})
        message = str(body.get("message", "")).strip()
        session_id = str(body.get("session_id", "") or "").strip()
        session_id = "".join(c for c in session_id if c.isalnum() or c in "-_")
        effort = str(body.get("effort", "") or "").strip()  # 统一思考档位(off/low/medium/high/max)
        mode = str(body.get("mode", "") or "").strip()  # 权限模式(plan只读/agent审批/yolo自主)
        if not mode and session_id:
            try:
                from openbimagent.session.store import INDEX_FILENAME
                from openbimagent.server.workspaces import _sessions_dir, get_workspace_execution_mode
                import json
                index_path = _sessions_dir() / INDEX_FILENAME
                if index_path.is_file():
                    idx_data = json.loads(index_path.read_text(encoding="utf-8"))
                    s_entry = next((e for e in idx_data.get("sessions", []) if e.get("id") == session_id), None)
                    if s_entry and s_entry.get("workspace"):
                        mode = get_workspace_execution_mode(s_entry["workspace"])
            except Exception:
                pass
        if not mode:
            mode = "agent"
        permission_mode = str(body.get("permission_mode") or "").strip()
        if permission_mode:
            sys_extra_perm = f"\n[运行审批档位] 当前用户选择的操作审批档位为 {permission_mode}；该档位只控制写操作确认严格度，不影响你正常分析与调用工具（只读规划模式除外）。"
        else:
            sys_extra_perm = ""
        if mode == "plan":
            from openbimagent.audit import log_audit

            log_audit("mode_set", {"mode": mode, "session": session_id or "(new)"})
        if not message:
            return JSONResponse(status_code=400, content={"status": "error", "error": "消息不能为空"})
        if len(message) > 8000:
            return JSONResponse(status_code=413, content={"status": "error", "error": "消息过长（>8000 字符）"})
        resolved = _resolve_llm()
        if resolved is None:
            return JSONResponse(status_code=422, content=_no_llm_payload())
        model, base_url, api_key = resolved
        eff_dialect, eff_headers = _resolve_dialect_and_headers(model, base_url)
        history = _session_history(session_id) if session_id else []
        # 提前落盘本轮用户提问：无论后续模型成功、报错、空回复或被中断，账本始终保留提问
        try:
            _append_message(session_id, "user", message)
        except Exception:
            pass
        sys_prompt = _SYSTEM_PROMPT + sys_extra_perm
        refs_ctx = _format_refs_context(body.get("refs"), session_id)
        if refs_ctx:
            sys_prompt += "\n" + refs_ctx
        if mode == "plan":
            sys_prompt += "\n[只读模式] 仅输出方案/计划/分析,禁止调用任何写工具或修改操作。"
        messages: list[dict[str, Any]] = [
            {"role": "system", "content": sys_prompt},
            *history,
            {"role": "user", "content": message},
        ]

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue[dict[str, Any] | None] = asyncio.Queue()
        cancel = threading.Event()
        t0 = time.monotonic()
        state: dict[str, Any] = {"content": [], "usage": {}, "error": None, "persisted": False}

        def _put(item: dict[str, Any] | None) -> None:
            loop.call_soon_threadsafe(queue.put_nowait, item)

        def _worker() -> None:
            """消费上游 SSE：转发分片进 asyncio 队列；finally 统一落盘+记账+收尾哨兵。"""
            saw_delta = False
            extra = reasoning_payload(model, effort) if effort else None
            try:
                for attempt in range(_RETRY_MAX):
                    try:
                        if eff_dialect is Dialect.OPENAI_RESPONSES:
                            stream_iter = stream_openai_responses(
                                model=model,
                                messages=messages,
                                base_url=base_url,
                                api_key=api_key,
                                timeout_s=_TIMEOUT_S,
                                cancel_event=cancel,
                                extra_params=extra,
                                default_headers=eff_headers,
                            )
                        elif eff_dialect is Dialect.OPENAI_COMPLETIONS:
                            stream_kwargs: dict[str, Any] = {
                                "model": model,
                                "messages": messages,
                                "base_url": base_url,
                                "api_key": api_key,
                                "timeout_s": _TIMEOUT_S,
                                "cancel_event": cancel,
                                "extra_params": extra,
                            }
                            if eff_headers:
                                stream_kwargs["default_headers"] = eff_headers
                            stream_iter = stream_openai_completions(**stream_kwargs)
                        else:
                            # Anthropic / Google GenAI fallback via dialect_chat on_delta
                            def _on_delta(ev_kind: str, text: str) -> None:
                                nonlocal saw_delta
                                if cancel.is_set() or not text:
                                    return
                                if ev_kind == "delta":
                                    saw_delta = True
                                    state["content"].append(text)
                                _put({"type": ev_kind, "text": text})

                            completion = dialect_chat(
                                eff_dialect,
                                model=model,
                                messages=messages,
                                base_url=base_url,
                                api_key=api_key,
                                timeout_s=_TIMEOUT_S,
                                cancel_event=cancel,
                                default_headers=eff_headers,
                                extra_params=extra,
                                on_delta=_on_delta,
                            )
                            if not state["content"]:
                                full_text = _extract_text(completion)
                                if full_text:
                                    saw_delta = True
                                    state["content"].append(full_text)
                                    _put({"type": "delta", "text": full_text})
                            if completion.get("usage"):
                                state["usage"] = completion["usage"]
                            stream_iter = iter(())

                        for ev in stream_iter:
                            if cancel.is_set():
                                break
                            kind = ev.get("type")
                            if kind == "delta":
                                saw_delta = True
                                state["content"].append(ev["text"])
                                _put(ev)
                            elif kind == "reasoning":
                                _put(ev)
                            elif kind == "usage":
                                state["usage"] = ev.get("usage") or {}
                        break  # 流正常结束
                    except Exception as exc:  # noqa: BLE001 — 错误口径统一在 SSE error 事件
                        if saw_delta or not _is_retryable(exc) or attempt == _RETRY_MAX - 1:
                            state["error"] = exc
                            break
                        time.sleep(_RETRY_BASE_MS / 1000 * (2**attempt))
            finally:
                # 落盘与记账收敛到 worker 单点（正常/中断/异常共用一条路径，user 已在入队前落盘，此处绝不双写）：
                reply = "".join(state["content"]).strip()
                usage = state["usage"] or {}
                try:
                    if reply and state["error"] is None:
                        extra: dict[str, Any] = {}
                        if usage:
                            extra["usage"] = usage
                        if cancel.is_set():
                            extra["interrupted"] = True
                            reply = reply + "\n\n*（本次生成已中断，以上为已产出的部分内容）*"
                        _append_message(session_id, "assistant", reply, extra=extra or None)
                    elif state["error"] is not None:
                        err_text = _friendly_stream_error(state["error"])
                        if reply:
                            err_text = f"{err_text}\n\n已接收到的部分内容：\n{reply}"
                        _append_message(
                            session_id,
                            "assistant",
                            err_text,
                            extra={"is_error": True, "usage": usage} if usage else {"is_error": True},
                        )
                    elif cancel.is_set() and session_id:
                        _append_message(
                            session_id,
                            "assistant",
                            "本次生成在开始输出前被手动中断。可点击「重试」重新发送上一条指令。",
                            extra={"interrupted": True},
                        )
                    elif session_id:
                        _append_message(
                            session_id,
                            "assistant",
                            "模型返回为空（未收到任何正文分片），请稍后重试或更换模型。",
                            extra={"is_error": True},
                        )
                    state["persisted"] = bool(session_id)
                except Exception:
                    pass
                if reply:
                    usage = state["usage"] or {}
                    try:
                        from openbimagent.server.usage_ledger import record_call

                        record_call(
                            model=model,
                            prompt_tokens=usage.get("prompt_tokens"),
                            completion_tokens=usage.get("completion_tokens"),
                            total_tokens=usage.get("total_tokens"),
                            source="chat",
                            session_id=session_id or None,
                            latency_ms=int((time.monotonic() - t0) * 1000),
                        )
                    except Exception:
                        pass
                _put(None)  # 收尾哨兵

        threading.Thread(target=_worker, daemon=True).start()

        async def _gen():
            yield _sse("meta", {"model": model, "session_id": session_id or None})
            try:
                while True:
                    item = await queue.get()
                    if item is None:
                        break
                    if item.get("type") == "delta":
                        yield _sse("delta", {"text": item["text"]})
                    elif item.get("type") == "reasoning":
                        yield _sse("reasoning", {"text": item["text"]})
                if state["error"] is not None:
                    yield _sse("error", {"error": _friendly_stream_error(state["error"])})
                    return
                reply = "".join(state["content"]).strip()
                if not reply:
                    yield _sse("error", {"error": "模型返回为空（未收到任何正文分片），请稍后重试或换模型"})
                    return
                usage = state["usage"] or {}
                yield _sse(
                    "usage",
                    {
                        "prompt_tokens": usage.get("prompt_tokens"),
                        "completion_tokens": usage.get("completion_tokens"),
                        "total_tokens": usage.get("total_tokens"),
                        "latency_ms": int((time.monotonic() - t0) * 1000),
                    },
                )
                yield _sse("done", {"session_id": session_id or None, "persisted": state["persisted"]})
            except (GeneratorExit, asyncio.CancelledError):
                # 客户端断开：置 cancel 让 worker 关上游连接；落盘由 worker finally 兜底
                cancel.set()
                raise

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )
