"""LLM 调用韧性与诊断兼容适配器（Step 4 治理收口）。

将分散在 `providers.registry`、`server.workbench_llm` 与 `server.chat` 的：
1. 瞬时故障重试判定（`is_retryable_error`）
2. 指数退避、取消事件短路径中断（`cancel_event.wait`）、诊断计时采集（`call_with_resilience`）

收口为单一共用原语，同时保留各调用方原有的方言入口绑定（包括测试 monkeypatch 点
`openbimagent.server.chat.dialect_chat`、`openbimagent.server.workbench_llm.dialect_chat`
与 `openbimagent.providers.dialects.chat`）。
"""

from __future__ import annotations

import threading
import time
from typing import Any, Callable

import httpx

from openbimagent.providers import dialects


def is_retryable_error(exc: Exception) -> bool:
    """瞬时故障才重试：网络层错误（含 WAFChallengeError）、429、5xx；4xx 与参数错误不重试。"""
    seen: set[int] = set()
    cur: BaseException | None = exc
    while cur is not None and id(cur) not in seen:
        seen.add(id(cur))
        if isinstance(cur, httpx.HTTPStatusError):
            status_code = cur.response.status_code
            return status_code == 429 or status_code >= 500
        if isinstance(cur, httpx.TransportError):
            return True
        cur = cur.__cause__ if cur.__cause__ is not None else cur.__context__
    return False


def call_with_resilience(
    invoke_attempt: Callable[[dict[str, Any]], dict[str, Any]],
    *,
    retry_max: int = 3,
    base_ms: int = 1000,
    model_name: str = "",
    provider_name: str = "",
    endpoint: str | None = None,
    cancel_event: threading.Event | None = None,
    cancel_reason: str | None = None,
    diagnostics: dict[str, Any] | None = None,
    retry_predicate: Callable[[Exception], bool] = is_retryable_error,
    on_attempt_outcome: Callable[[bool], None] | None = None,
) -> dict[str, Any]:
    """统一有界重试 + cancel_event 退避中断 + 调用诊断采样原语。"""
    attempts = max(1, int(retry_max))
    last_exc: Exception | None = None
    for attempt in range(attempts):
        attempt_diag: dict[str, Any] = {
            "model": model_name,
            "provider": provider_name,
            "endpoint": endpoint,
            "retry_index": attempt,
            "started_at": time.time(),
            "request_sent": False,
        }
        if cancel_event is not None and cancel_event.is_set():
            attempt_diag.update(outcome="cancelled_before_request", duration_ms=0.0)
            if diagnostics is not None:
                diagnostics.setdefault("attempts", []).append(attempt_diag)
            result = dialects.aborted_completion(
                reason=cancel_reason or "pre_cancelled", diagnostics=attempt_diag
            )
            if on_attempt_outcome is not None:
                on_attempt_outcome(False)
            return result

        attempt_started = time.perf_counter()
        try:
            result = invoke_attempt(attempt_diag)
        except Exception as exc:
            last_exc = exc
            attempt_diag.update(
                outcome="error",
                duration_ms=round((time.perf_counter() - attempt_started) * 1000, 1),
                error_type=type(exc).__name__,
                error=str(exc)[:500],
                http_status=(
                    exc.response.status_code
                    if isinstance(exc, httpx.HTTPStatusError)
                    else attempt_diag.get("http_status")
                ),
            )
            if diagnostics is not None:
                diagnostics.setdefault("attempts", []).append(attempt_diag)
            if on_attempt_outcome is not None:
                on_attempt_outcome(False)
            if cancel_event is not None and cancel_event.is_set():
                raise
            if not retry_predicate(exc) or attempt == attempts - 1:
                raise
            delay_s = max(0.0, int(base_ms) / 1000.0 * (2**attempt))
            if cancel_event is not None:
                if cancel_event.wait(delay_s):
                    raise
            else:
                time.sleep(delay_s)
        else:
            attempt_diag["duration_ms"] = round((time.perf_counter() - attempt_started) * 1000, 1)
            is_aborted = isinstance(result, dict) and bool(result.get("aborted"))
            attempt_diag["outcome"] = "aborted" if is_aborted else "completed"
            attempt_diag["aborted"] = is_aborted
            attempt_diag["response_model"] = (
                result.get("response_model") if isinstance(result, dict) else None
            )
            if diagnostics is not None:
                diagnostics.setdefault("attempts", []).append(attempt_diag)
            if on_attempt_outcome is not None:
                on_attempt_outcome(not is_aborted)
            if is_aborted:
                if diagnostics is not None:
                    diagnostics["aborted"] = True
                    diagnostics["cancel_reason"] = (
                        result.get("cancel_reason") or cancel_reason or "cancel_event"
                    )
                return result
            return result
    raise last_exc  # type: ignore[misc]


__all__ = ["call_with_resilience", "is_retryable_error"]
