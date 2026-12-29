"""实例级运行态注册表（RunStateRegistry）——取代 runs.py 模块级进程全局字典。

支持：
- 在 `AppContainer` 中按应用/测试实例独立构造，彻底消除多实例/并行测试之间的隐式串状态；
- 同时保留对旧版 `server.runs` 模块级 `_runs`/`_run_lock`/`_resumable_runs` 的无缝向后兼容绑定。
"""

from __future__ import annotations

import threading
from typing import Any

from openbimagent.server.sse_endpoint import M2SseStreamBudget

MAX_TERMINATED_RUNS = 200
TERMINAL_RUN_STATUSES = frozenset({"done", "completed", "failed", "cancelled", "interrupted", "partial"})


class RunStateRegistry:
    """封装单应用实例的活跃运行表、取消信号、工作线程与 SSE 并发预算。"""

    def __init__(self, *, max_terminated: int = MAX_TERMINATED_RUNS) -> None:
        self.lock = threading.Lock()
        self.runs: dict[str, dict[str, Any]] = {}
        self.cancel_events: dict[str, threading.Event] = {}
        self.threads: dict[str, threading.Thread] = {}
        self.resumable_runs: dict[str, dict[str, Any]] = {}
        self.sse_budget = M2SseStreamBudget()
        self.max_terminated = max(1, int(max_terminated))

    def evict_terminated_locked(self) -> None:
        """在持有 self.lock 时按结束时间淘汰超限已终结 run，防内存泄漏。"""
        terminated = [
            (str(r.get("done_at") or r.get("started_at") or ""), sid)
            for sid, r in self.runs.items()
            if not r.get("active") and r.get("status") in TERMINAL_RUN_STATUSES
        ]
        if len(terminated) <= self.max_terminated:
            return
        terminated.sort(key=lambda item: item[0])
        for _, sid in terminated[: len(terminated) - self.max_terminated]:
            self.runs.pop(sid, None)
            self.cancel_events.pop(sid, None)

    def register(
        self,
        session_id: str,
        entry: dict[str, Any],
        *,
        cancel_event: threading.Event | None = None,
    ) -> dict[str, Any]:
        with self.lock:
            self.runs[session_id] = dict(entry)
            if cancel_event is not None:
                self.cancel_events[session_id] = cancel_event
            return dict(self.runs[session_id])

    def update(self, session_id: str, **fields: Any) -> None:
        with self.lock:
            entry = self.runs.get(session_id)
            if entry is not None:
                entry.update(fields)
            if fields.get("active") is False:
                self.evict_terminated_locked()

    def snapshot(self, session_id: str) -> dict[str, Any] | None:
        with self.lock:
            entry = self.runs.get(session_id)
            return dict(entry) if entry is not None else None

    def active_runs(self) -> list[dict[str, Any]]:
        with self.lock:
            return [dict(r) for r in self.runs.values() if r.get("active")]

    def consume_steer_queue(
        self,
        session_id: str,
        store: Any | None = None,
        *,
        phase: str = "",
    ) -> tuple[str, ...]:
        """取出当前 run 待消费的 steer 指令，并在传入 SessionStore 时落盘收据。"""
        with self.lock:
            run = self.runs.get(session_id)
            if run is None:
                return ()
            queue = run.get("steer_queue")
            if not queue:
                return ()
            drained = tuple(str(item).strip() for item in queue if str(item).strip())
            queue.clear()
            if drained:
                run.setdefault("consumed_steers", []).extend(drained)
        if store is not None and drained:
            from openbimagent.session.schema import CustomType, EventType

            for instruction in drained:
                try:
                    store.append_new(
                        EventType.MESSAGE,
                        {"role": "user", "content": f"[steer] {instruction}", "steer": True},
                    )
                    store.append_new(
                        EventType.CUSTOM,
                        {
                            "customType": CustomType.STEER_RECEIPT,
                            "instruction": instruction,
                            "phase": phase or "runtime",
                        },
                    )
                except Exception:  # noqa: BLE001 — 事件落盘失败不影响队列消费状态
                    pass
        return drained

    def clear(self) -> None:
        with self.lock:
            self.runs.clear()
            self.cancel_events.clear()
            self.threads.clear()
            self.resumable_runs.clear()


__all__ = [
    "MAX_TERMINATED_RUNS",
    "RunStateRegistry",
    "TERMINAL_RUN_STATUSES",
]
