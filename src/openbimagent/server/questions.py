"""交互式问答通道（Interactive Questions）：支持多选项 + 自定义文本输入 + 打断释放。

对标 Claude Code AskUserQuestion / Codex RequestUserInput：
- 后端运行/验证触发不确定工程抉择或经验覆写确认时，阻塞等待用户选择预置选项或填写自定义文本；
- 前端轮询/SSE 展示可选芯片与自由输入框，POST /api/v1/questions/{question_id}/answer 即刻唤醒运行线程；
- 提问与回答均写入 Session JSONL（interactive_question / interactive_answer）。
"""

from __future__ import annotations

import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


class ChoiceOption(BaseModel):
    """对话内选项条目。"""

    model_config = ConfigDict(extra="allow")

    id: str
    label: str
    description: str = ""
    recommended: bool = False
    value: Any = None


class InteractiveQuestion(BaseModel):
    """阻塞等待用户决策的结构化交互问题卡片。"""

    model_config = ConfigDict(extra="allow")

    question_id: str = ""
    session_id: str = ""
    title: str
    prompt: str
    category: str = "engineering_choice"
    options: list[ChoiceOption] = Field(default_factory=list)
    allow_custom: bool = True
    custom_placeholder: str = "或输入自定义工程参数/指令..."
    default_option_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


class QuestionAnswer(BaseModel):
    """用户或取消信号对交互问题的答复。"""

    model_config = ConfigDict(extra="allow")

    question_id: str
    session_id: str = ""
    selected_id: str | None = None
    custom_text: str | None = None
    actor: str = "human:web-operator"
    cancelled: bool = False
    timed_out: bool = False
    answered_at: str = ""


_questions_lock = threading.Lock()
_pending_questions: dict[str, dict[str, Any]] = {}


def _utcnow() -> str:
    return datetime.now(timezone.utc).isoformat()


def _append_question_event(sessions_dir: Path | None, session_id: str, payload: dict[str, Any]) -> None:
    if sessions_dir is None or not session_id:
        return
    try:
        from openbimagent.session.schema import EventType
        from openbimagent.session.store import SessionStore

        safe = "".join(c for c in session_id if c.isalnum() or c in "-_")
        if not safe:
            return
        sessions_dir.mkdir(parents=True, exist_ok=True)
        store = SessionStore(sessions_dir / f"{safe}.jsonl")
        store.append_new(EventType.CUSTOM, payload)
    except Exception:  # noqa: BLE001 — 事件落盘失败不阻断问答同步原语
        pass


def ask_interactive_question(
    session_id: str,
    question: InteractiveQuestion | dict[str, Any],
    *,
    sessions_dir: Path | None = None,
    cancel_event: threading.Event | None = None,
    timeout_s: float = 1800.0,
) -> QuestionAnswer:
    """发出交互问题卡片并阻塞等待用户作答或取消；提问与回答均记入 SessionStore。"""
    q = question if isinstance(question, InteractiveQuestion) else InteractiveQuestion.model_validate(question)
    qid = q.question_id.strip() or f"q-{uuid4().hex[:12]}"
    q_bound = q.model_copy(update={"question_id": qid, "session_id": session_id or q.session_id})
    sid = q_bound.session_id

    ev = threading.Event()
    entry: dict[str, Any] = {
        "question_id": qid,
        "session_id": sid,
        "question": q_bound,
        "event": ev,
        "answer": None,
        "status": "pending",
        "requested_at": _utcnow(),
    }
    with _questions_lock:
        _pending_questions[qid] = entry

    _append_question_event(
        sessions_dir,
        sid,
        {
            "customType": "interactive_question",
            "question_id": qid,
            "title": q_bound.title,
            "prompt": q_bound.prompt,
            "category": q_bound.category,
            "options": [opt.model_dump(mode="json") for opt in q_bound.options],
            "allow_custom": q_bound.allow_custom,
            "metadata": q_bound.metadata,
        },
    )

    deadline = time.monotonic() + max(0.05, float(timeout_s))
    try:
        while not ev.is_set():
            if cancel_event is not None and cancel_event.is_set():
                ans = QuestionAnswer(
                    question_id=qid,
                    session_id=sid,
                    cancelled=True,
                    answered_at=_utcnow(),
                )
                with _questions_lock:
                    cur = _pending_questions.pop(qid, None)
                    if cur is not None:
                        cur["status"] = "cancelled"
                        cur["answer"] = ans
                _append_question_event(
                    sessions_dir,
                    sid,
                    {
                        "customType": "interactive_answer",
                        "question_id": qid,
                        "cancelled": True,
                        "actor": "system:cancel",
                    },
                )
                return ans
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                ans = QuestionAnswer(
                    question_id=qid,
                    session_id=sid,
                    cancelled=True,
                    timed_out=True,
                    answered_at=_utcnow(),
                )
                with _questions_lock:
                    cur = _pending_questions.pop(qid, None)
                    if cur is not None:
                        cur["status"] = "timed_out"
                        cur["answer"] = ans
                _append_question_event(
                    sessions_dir,
                    sid,
                    {
                        "customType": "interactive_answer",
                        "question_id": qid,
                        "cancelled": True,
                        "timed_out": True,
                        "actor": "system:timeout",
                    },
                )
                return ans
            ev.wait(timeout=min(0.2, remaining))

        with _questions_lock:
            ans = entry.get("answer")
        if not isinstance(ans, QuestionAnswer):
            ans = QuestionAnswer(question_id=qid, session_id=sid, cancelled=True, answered_at=_utcnow())
        _append_question_event(
            sessions_dir,
            sid,
            {
                "customType": "interactive_answer",
                "question_id": qid,
                "selected_id": ans.selected_id,
                "custom_text": ans.custom_text,
                "cancelled": ans.cancelled,
                "actor": ans.actor,
            },
        )
        return ans
    finally:
        with _questions_lock:
            _pending_questions.pop(qid, None)


def submit_question_answer(
    question_id: str,
    *,
    selected_id: str | None = None,
    custom_text: str | None = None,
    actor: str = "human:web-operator",
    cancelled: bool = False,
) -> QuestionAnswer | None:
    """提交交互问题答复并立即唤醒等待中的运行线程。"""
    clean_selected = str(selected_id).strip() if selected_id is not None and str(selected_id).strip() else None
    clean_custom = str(custom_text).strip() if custom_text is not None and str(custom_text).strip() else None

    with _questions_lock:
        entry = _pending_questions.get(question_id)
        if entry is None:
            return None
        q: InteractiveQuestion = entry["question"]
        if not cancelled:
            if clean_selected is None and clean_custom is None:
                raise ValueError("必须选择预置选项 (selected_id) 或填写自定义输入 (custom_text)")
            if clean_custom is not None and clean_selected is None and not q.allow_custom:
                raise ValueError("该交互问题不允许自定义输入")
            if clean_selected is not None and q.options:
                valid_ids = {opt.id for opt in q.options}
                if clean_selected not in valid_ids:
                    raise ValueError(f"非法选项 {clean_selected!r}；可选: {sorted(valid_ids)}")
        ans = QuestionAnswer(
            question_id=question_id,
            session_id=entry["session_id"],
            selected_id=clean_selected,
            custom_text=clean_custom,
            actor=actor,
            cancelled=cancelled,
            answered_at=_utcnow(),
        )
        entry["status"] = "cancelled" if cancelled else "answered"
        entry["answer"] = ans
        _pending_questions.pop(question_id, None)
        entry["event"].set()
        return ans


def cancel_questions_for_session(session_id: str) -> int:
    """运行中止或被打断时，批量取消并唤醒该会话全部待答交互问题。"""
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_")
    woken = 0
    with _questions_lock:
        matching = [qid for qid, item in _pending_questions.items() if item.get("session_id") == safe]
        for qid in matching:
            entry = _pending_questions.pop(qid, None)
            if entry is None:
                continue
            ans = QuestionAnswer(
                question_id=qid,
                session_id=safe,
                cancelled=True,
                actor="system:interrupt",
                answered_at=_utcnow(),
            )
            entry["status"] = "cancelled"
            entry["answer"] = ans
            entry["event"].set()
            woken += 1
    return woken


def list_pending_questions(session_id: str | None = None) -> list[dict[str, Any]]:
    """列出待答交互问题（支持按 session_id 过滤）。"""
    safe = "".join(c for c in session_id if c.isalnum() or c in "-_") if session_id else None
    with _questions_lock:
        items: list[dict[str, Any]] = []
        for qid, entry in _pending_questions.items():
            if safe and entry.get("session_id") != safe:
                continue
            q: InteractiveQuestion = entry["question"]
            items.append(
                {
                    "id": qid,
                    "question_id": qid,
                    "session_id": entry["session_id"],
                    "title": q.title,
                    "prompt": q.prompt,
                    "category": q.category,
                    "options": [opt.model_dump(mode="json") for opt in q.options],
                    "allow_custom": q.allow_custom,
                    "custom_placeholder": q.custom_placeholder,
                    "default_option_id": q.default_option_id,
                    "metadata": q.metadata,
                    "status": entry["status"],
                    "requested_at": entry["requested_at"],
                }
            )
        return items


def add_questions(app: FastAPI) -> None:
    """挂载对话内交互式问答端点。"""

    @app.get("/api/v1/questions", summary="查询待答交互问题卡片（支持按 session_id 过滤）", tags=["Workbench"])
    async def get_questions(session_id: str | None = None) -> dict[str, Any]:
        items = list_pending_questions(session_id=session_id)
        return {"status": "success", "items": items, "questions": items}

    @app.post("/api/v1/questions/{question_id}/answer", summary="提交交互问题选择或自定义输入", tags=["Workbench"])
    async def answer_question(question_id: str, request: dict[str, Any] | None = None) -> JSONResponse:
        body = request or {}
        selected_id = body.get("selected_id") if "selected_id" in body else body.get("choice_id")
        custom_text = body.get("custom_text") if "custom_text" in body else body.get("custom_value")
        actor = str(body.get("actor") or "human:web-operator").strip() or "human:web-operator"
        cancelled = bool(body.get("cancelled", False))
        try:
            ans = submit_question_answer(
                question_id,
                selected_id=selected_id,
                custom_text=custom_text,
                actor=actor,
                cancelled=cancelled,
            )
        except ValueError as exc:
            return JSONResponse(status_code=400, content={"status": "error", "error": str(exc)})
        if ans is None:
            return JSONResponse(status_code=404, content={"status": "error", "error": f"交互问题不存在或已处理: {question_id}"})
        return JSONResponse(
            content={
                "status": "success",
                "question_id": question_id,
                "answer": ans.model_dump(mode="json"),
            }
        )
