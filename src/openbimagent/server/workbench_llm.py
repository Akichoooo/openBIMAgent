"""工作台 LLM registry 适配器：把设置页模型配置投影成 pipeline 需要的 registry.chat 接口。

Web「新建任务」此前不传 registry,planner 只能走确定性占位模板(runs.py 离线安全路径)。
本模块把 chat 端点同源的配置(llm_baseline.local.toml → 自定义供应商回退)包成鸭子类型
registry——planner/clarify/builder 只消费 chat(role, messages);缺 key 返回 None,
调用方退回模板路径并如实发事件(不假成功,与 chat.py fail-closed 同口径)。

方言固定 openai-completions(与 chat.py 一致);custom providers 的 api_format 差异
(anthropic/openai-responses)当前不支持,留待统一供应商方言层后接入。
"""

from __future__ import annotations

import threading
from typing import Any

from openbimagent.providers.adapter import call_with_resilience, is_retryable_error
from openbimagent.providers.dialects import Dialect, aborted_completion
from openbimagent.providers.dialects import chat as dialect_chat
from openbimagent.providers.dialects import reasoning_payload
from openbimagent.providers.registry import REASONING_DEFAULTS, get_delta_sink

#: planner 单次生成整图 Scene Graph IR,比对话轮次长;对齐 registry 韧性超时量级
_TIMEOUT_S = 180
#: 有界重试(429/5xx/瞬时网络);4xx 直接上抛由调用方降级
_RETRY_MAX = 2
_RETRY_BASE_MS = 800


def _is_retryable(exc: Exception) -> bool:
    return is_retryable_error(exc)


class WorkbenchChatRegistry:
    """鸭子类型 ModelRegistry:仅实现 chat();每次调用重读设置(小文件,免缓存陈旧)。"""

    def chat(
        self,
        role: str,
        messages: list[dict[str, Any]],
        tools: list[dict[str, Any]] | None = None,
        cancel_event: threading.Event | None = None,
        tool_choice: str | dict[str, Any] | None = None,
        reasoning_level: str | None = None,
        cancel_reason: str | None = None,
        diagnostics: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        from openbimagent.harness.spec import assert_online_provider_allowed
        from openbimagent.server.chat import _resolve_llm

        assert_online_provider_allowed(f"WorkbenchChatRegistry.chat:{role}")
        resolved = _resolve_llm()
        if resolved is None:
            raise RuntimeError("工作台未配置可用模型(基线缺 key 且无已启用供应商);planner 降级模板")
        model, base_url, api_key = resolved
        level = reasoning_level if reasoning_level is not None else REASONING_DEFAULTS.get(role)
        extra_params = reasoning_payload(model, level) or None
        delta_sink = get_delta_sink()
        if diagnostics is not None:
            diagnostics.setdefault("attempts", [])
            diagnostics["selected_model"] = model
            diagnostics["selected_provider"] = "workbench"
        if cancel_event is not None and cancel_event.is_set():
            if diagnostics is not None:
                diagnostics["cancel_before_model"] = model
            return aborted_completion(reason=cancel_reason or "pre_cancelled")

        def _invoke(attempt_diag: dict[str, Any]) -> dict[str, Any]:
            call_kwargs: dict[str, Any] = {
                "model": model,
                "messages": messages,
                "base_url": base_url,
                "api_key": api_key,
                "tools": tools,
                "tool_choice": tool_choice,
                "timeout_s": _TIMEOUT_S,
                "cancel_event": cancel_event,
                "extra_params": extra_params,
            }
            if cancel_reason is not None:
                call_kwargs["cancel_reason"] = cancel_reason
            if delta_sink is not None:
                call_kwargs["on_delta"] = delta_sink
            if diagnostics is not None:
                call_kwargs["diagnostics"] = attempt_diag
            return dialect_chat(Dialect.OPENAI_COMPLETIONS, **call_kwargs)

        result = call_with_resilience(
            _invoke,
            retry_max=_RETRY_MAX,
            base_ms=_RETRY_BASE_MS,
            model_name=model,
            provider_name="workbench",
            endpoint=base_url,
            cancel_event=cancel_event,
            cancel_reason=cancel_reason,
            diagnostics=diagnostics,
            retry_predicate=_is_retryable,
        )
        if isinstance(result, dict):
            result.setdefault("model_resolved", model)
            if not result.get("aborted"):
                result["model_resolved"] = model
        return result


def workbench_registry() -> WorkbenchChatRegistry | None:
    """设置页可用(基线带 key 或存在已启用供应商)才返回 registry;否则 None → 模板降级。"""
    from openbimagent.server.chat import _resolve_llm

    try:
        return WorkbenchChatRegistry() if _resolve_llm() is not None else None
    except Exception:  # noqa: BLE001 — 配置读取失败视同未配置,降级模板
        return None
