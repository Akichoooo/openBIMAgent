"""工作台模型、供应商与 LLM 用量路由（由 workbench_io Facade 注入共享状态对象）。"""

from __future__ import annotations

import json
import os
import time
from typing import Any
from uuid import uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from openbimagent.env import sanitize_no_proxy


def register_providers_routes(app: FastAPI, wb: Any) -> None:
    """注册 LLM 基线设置、供应商增删改测、模型列表与用量汇总端点。"""

    @app.get(
        "/api/v1/settings/llm",
        summary="读取 LLM 设置（基线模型/端点 + provider key 状态；永不含 key 本体）",
        tags=["Workbench"],
    )
    async def get_llm_settings() -> dict[str, Any]:
        return wb._settings_payload()

    @app.put(
        "/api/v1/settings/llm",
        summary="保存 LLM 设置：写 llm_baseline.local.toml；provider key 入环境并持久化 .env",
        tags=["Workbench"],
    )
    async def put_llm_settings(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001 — json() 对非法 body 抛多种异常
            return JSONResponse(status_code=400, content={"status": "error", "error": "body 必须是 JSON 对象"})
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"status": "error", "error": "body 必须是 JSON 对象"})

        with wb._providers_lock, wb._baseline_lock:
            raw = wb._read_baseline_raw()
            warning: str | None = None
            for field in ("model", "base_url", "api_key"):
                value = body.get(field)
                if isinstance(value, str) and value.strip():
                    raw[field] = value.strip()
            model_name = str(raw.get("model", "")).strip()
            if model_name and "base_url" not in body:
                custom_provs = wb._read_custom_providers()
                found_custom = False
                for cp in custom_provs:
                    for m in cp.get("models", []):
                        if m.get("name") == model_name:
                            raw["base_url"] = str(cp.get("base_url", "")).rstrip("/")
                            if cp.get("api_key"):
                                raw["api_key"] = cp.get("api_key")
                            found_custom = True
                            break
                    if found_custom:
                        break
                if not found_custom:
                    for pp in wb._PRESET_PROVIDERS:
                        for m in pp.get("models", []):
                            if m.get("name") == model_name:
                                raw["base_url"] = str(pp.get("base_url", "")).rstrip("/")
                                key_env = pp.get("api_key_env", "")
                                env_key = os.environ.get(key_env, "") if key_env else ""
                                if env_key:
                                    raw["api_key"] = env_key
                                found_custom = True
                                break
                        if found_custom:
                            break
                if not found_custom:
                    try:
                        from openbimagent.providers.registry import DEFAULT_CONFIG_PATH, ModelRegistry

                        registry = ModelRegistry.load(DEFAULT_CONFIG_PATH)
                        declared = registry.models.get(model_name)
                        if declared is not None:
                            provider = registry.providers.get(declared.provider)
                            if provider is not None and getattr(provider, "base_url", ""):
                                raw["base_url"] = str(provider.base_url).rstrip("/")
                            key_env = getattr(provider, "api_key_env", "") if provider else ""
                            env_key = os.environ.get(key_env, "") if key_env else ""
                            if env_key:
                                raw["api_key"] = env_key
                            else:
                                warning = f"provider {declared.provider} 的 {key_env or 'API key'} 未配置，切换后请在设置页补 key"
                    except Exception:  # noqa: BLE001 — models.toml 不可用时不阻断保存
                        pass
            for key, default in {"max_scenarios": 10, "repetitions": 3, "temperature": 0.0, "request_timeout_s": 60}.items():
                raw.setdefault(key, default)
            try:
                wb._write_toml_flat(wb._baseline_path(), raw)
            except OSError as exc:
                return JSONResponse(status_code=500, content={"status": "error", "error": f"配置写入失败: {exc}"})

        provider_keys = body.get("provider_keys")
        env_updates: dict[str, str] = {}
        if isinstance(provider_keys, dict):
            for env_name, value in provider_keys.items():
                if env_name in wb._PROVIDER_ENV_KEYS and isinstance(value, str) and value.strip():
                    os.environ[env_name] = value.strip()
                    env_updates[env_name] = value.strip()
        if env_updates:
            try:
                wb._update_env_file(env_updates)
            except OSError:
                pass
        payload = wb._settings_payload()
        if warning:
            payload["warning"] = warning
        return JSONResponse(content=payload)

    @app.get(
        "/api/v1/settings/models",
        summary="按 provider 分组的模型清单（key 只回 key_set 布尔，绝不回显本体）",
        tags=["Workbench"],
    )
    async def list_switchable_models() -> dict[str, Any]:
        preset_list: list[dict[str, Any]] = []
        raw_base = wb._read_baseline_raw()
        glm_key = os.environ.get("GLM_API_KEY", "") or (
            raw_base.get("api_key") if raw_base.get("base_url", "").startswith("https://open.bigmodel.cn") else ""
        )
        glm_key_set = bool(glm_key)
        for p in wb._PRESET_PROVIDERS:
            pc = dict(p)
            pc.pop("api_key", None)
            pc["key_set"] = glm_key_set
            preset_list.append(pc)

        custom_list = wb._read_custom_providers()
        merged_providers = []
        for p in preset_list:
            merged_providers.append({
                "id": p["id"],
                "name": p["name"],
                "group": p.get("group", "智谱"),
                "type": p.get("api_format", "openai-compatible"),
                "base_url": p.get("base_url", ""),
                "api_format": p.get("api_format", "Chat Completions (/chat/completions)"),
                "key_set": p.get("key_set", False),
                "enabled": p.get("enabled", True),
                "is_preset": True,
                "models": p.get("models", []),
            })
        for p in custom_list:
            key_set = bool(p.get("api_key"))
            merged_providers.append({
                "id": p.get("id", ""),
                "name": p.get("name") or p.get("id") or "自定义供应商",
                "group": p.get("group", "自定义供应商"),
                "type": p.get("api_format", "openai-compatible"),
                "base_url": p.get("base_url", ""),
                "api_format": p.get("api_format", "Chat Completions (/chat/completions)"),
                "key_set": key_set,
                "enabled": p.get("enabled", True),
                "is_preset": False,
                "models": p.get("models", []),
            })

        safe_custom = []
        for p in custom_list:
            q = dict(p)
            key_set = bool(q.pop("api_key", None))
            q["key_set"] = key_set
            safe_custom.append(q)
        has_models = any(p.get("models") for p in merged_providers if p.get("enabled", True))
        active_current = str(raw_base.get("model") or "").strip() if has_models else str(raw_base.get("model") or "").strip()

        # 与 /chat 完全同一判定源（经 server.paths 弱注册解析，避免 chat ↔ workbench 环依赖）
        from openbimagent.server.paths import resolve_registered_llm

        resolved = resolve_registered_llm()
        llm_ready = resolved is not None
        baseline_info: dict[str, Any] = {
            "model": str(raw_base.get("model") or "").strip(),
            "base_url": str(raw_base.get("base_url") or "").strip(),
            "api_key_set": bool(str(raw_base.get("api_key") or "").strip()) or bool(os.environ.get("GLM_API_KEY", "").strip()),
            "source": "baseline",
            "effective_model": "",
            "effective_base_url": "",
            "llm_ready": llm_ready,
        }
        if resolved is not None:
            eff_model, eff_base, eff_key = resolved
            baseline_info["effective_model"] = eff_model
            baseline_info["effective_base_url"] = eff_base
            is_direct_baseline = (
                eff_model == baseline_info["model"]
                and eff_base.rstrip("/") == baseline_info["base_url"].rstrip("/")
            )
            baseline_info["source"] = "baseline" if is_direct_baseline else "custom_fallback"
            if not baseline_info["model"]:
                baseline_info["model"] = eff_model
                baseline_info["base_url"] = eff_base
            if not active_current:
                active_current = eff_model
            baseline_info["api_key_set"] = True
        return {
            "status": "success",
            "presets": preset_list,
            "custom": safe_custom,
            "providers": merged_providers,
            "current": active_current,
            "baseline": baseline_info,
            "llm_ready": llm_ready,
            "error": None,
        }

    @app.post(
        "/api/v1/settings/models/baseline/clear",
        summary="清除基线模型 API Key 与当前模型（回到未配置状态，Harness 将拒绝无 Key 运行）",
        tags=["Workbench"],
    )
    async def clear_baseline_model() -> JSONResponse:
        with wb._providers_lock, wb._baseline_lock:
            raw_base = wb._read_baseline_raw()
            raw_base["api_key"] = ""
            raw_base["model"] = ""
            try:
                wb._write_toml_flat(wb._baseline_path(), raw_base)
            except OSError as exc:
                return JSONResponse(status_code=500, content={"status": "error", "error": f"写入配置失败: {exc}"})
        if "GLM_API_KEY" in os.environ:
            os.environ.pop("GLM_API_KEY", None)
        try:
            wb._update_env_file({"GLM_API_KEY": ""})
        except Exception:
            pass
        from openbimagent.server.paths import resolve_registered_llm

        return JSONResponse(content={"status": "success", "message": "已清除基线模型配置", "llm_ready": resolve_registered_llm() is not None})

    @app.post(
        "/api/v1/settings/models/baseline/probe",
        summary="探测当前实际生效模型（按 _resolve_llm 解析出的同一组 model/base_url/key 直连测试）",
        tags=["Workbench"],
    )
    async def probe_baseline_model() -> JSONResponse:
        from openbimagent.server.paths import resolve_registered_llm

        resolved = resolve_registered_llm()
        if resolved is None:
            return JSONResponse(content={"status": "error", "latency_ms": 0, "error": "未配置完整模型（模型名 / Base URL / API Key 缺一不可）"})
        model, base_url, api_key = resolved
        headers = {"User-Agent": "openBIMAgent/1.0", "Authorization": f"Bearer {api_key}"}
        start_t = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
                resp = await client.get(f"{base_url.rstrip('/')}/models", headers=headers)
                elapsed_ms = int((time.perf_counter() - start_t) * 1000)
                if resp.status_code in (200, 201):
                    return JSONResponse(content={"status": "success", "latency_ms": elapsed_ms, "model": model, "base_url": base_url})
                if resp.status_code in (401, 403):
                    return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "model": model, "error": f"鉴权失败 (HTTP {resp.status_code})：API Key 无效或无权限"})
                return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "model": model, "error": f"端点返回 HTTP {resp.status_code}"})
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start_t) * 1000)
            return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "model": model, "error": f"无法连接模型服务: {exc.__class__.__name__} ({str(exc)[:120]})"})

    @app.put(
        "/api/v1/settings/models",
        summary="全量保存模型与供应商设置",
        tags=["Workbench"],
    )
    async def save_models_settings(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON"})
        if not isinstance(body, dict):
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON 对象"})

        with wb._providers_lock, wb._baseline_lock:
            curr = body.get("current")
            if curr and isinstance(curr, str) and curr.strip():
                raw_base = wb._read_baseline_raw()
                raw_base["model"] = curr.strip()
                custom_provs = wb._read_custom_providers()
                found_p = False
                for cp in custom_provs:
                    for m in cp.get("models", []):
                        if m.get("name") == curr.strip() or m.get("id") == curr.strip():
                            raw_base["base_url"] = str(cp.get("base_url", "")).rstrip("/")
                            if cp.get("api_key"):
                                raw_base["api_key"] = cp.get("api_key")
                            found_p = True
                            break
                    if found_p:
                        break
                if not found_p:
                    for pp in wb._PRESET_PROVIDERS:
                        for m in pp.get("models", []):
                            if m.get("name") == curr.strip() or m.get("id") == curr.strip():
                                raw_base["base_url"] = str(pp.get("base_url", "")).rstrip("/")
                                key_env = pp.get("api_key_env", "")
                                if key_env and os.environ.get(key_env):
                                    raw_base["api_key"] = os.environ[key_env]
                                found_p = True
                                break
                        if found_p:
                            break
                try:
                    wb._write_toml_flat(wb._baseline_path(), raw_base)
                except OSError:
                    pass

            prov_list = body.get("providers")
            if isinstance(prov_list, list):
                preset_ids = {p["id"] for p in wb._PRESET_PROVIDERS}
                existing_custom = wb._read_custom_providers()
                existing_map = {cp.get("id"): cp for cp in existing_custom if cp.get("id")}
                new_custom = []
                for p in prov_list:
                    if not isinstance(p, dict):
                        continue
                    pid = str(p.get("id") or "").strip()
                    if pid in preset_ids:
                        if p.get("api_key") and str(p["api_key"]).strip():
                            key_val = str(p["api_key"]).strip()
                            os.environ["GLM_API_KEY"] = key_val
                            wb._update_env_file({"GLM_API_KEY": key_val})
                            raw_base = wb._read_baseline_raw()
                            if raw_base.get("base_url", "").startswith("https://open.bigmodel.cn"):
                                raw_base["api_key"] = key_val
                                try:
                                    wb._write_toml_flat(wb._baseline_path(), raw_base)
                                except OSError:
                                    pass
                    else:
                        old = existing_map.get(pid, {})
                        old_key = old.get("api_key", "")
                        key_val = str(p.get("api_key", "")).strip() or old_key
                        raw_models = p.get("models") or []
                        models = []
                        for m in raw_models:
                            if isinstance(m, dict):
                                mname = str(m.get("name") or m.get("id") or "").strip()
                                if mname:
                                    models.append({
                                        "name": mname,
                                        "context_window": int(m.get("context_window") or m.get("context_length", 128000)),
                                        "max_tokens": int(m.get("max_tokens") or m.get("max_output_tokens", 128000)),
                                        "capabilities": list(m.get("capabilities") or ["tools"]),
                                        "input_types": list(m.get("input_types") or ["text"]),
                                        "output_types": list(m.get("output_types") or ["text"]),
                                    })
                        new_custom.append({
                            "id": pid or ("prov_" + uuid4().hex[:8]),
                            "name": str(p.get("name") or "自定义供应商").strip(),
                            "group": str(p.get("group") or "自定义供应商"),
                            "enabled": bool(p.get("enabled", True)),
                            "base_url": str(p.get("base_url") or "").strip(),
                            "api_format": str(p.get("api_format") or "Chat Completions (/chat/completions)").strip(),
                            "api_key": key_val,
                            "models": models,
                        })
                wb._write_custom_providers(new_custom)

        return JSONResponse(content={"status": "success", "message": "配置已保存"})

    @app.post("/api/v1/settings/providers", summary="添加自定义供应商", tags=["Workbench"])
    async def create_provider(request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON"})
        name = str(body.get("name") or "自定义供应商").strip()
        base_url = str(body.get("base_url") or "").strip()
        api_format = str(body.get("api_format") or "Chat Completions (/chat/completions)").strip()
        api_key = str(body.get("api_key") or "").strip()
        enabled = bool(body.get("enabled", True))
        raw_models = body.get("models") or []
        models = []
        for m in raw_models:
            if isinstance(m, dict) and m.get("name"):
                models.append({
                    "name": str(m["name"]).strip(),
                    "context_window": int(m.get("context_window", 1000000)),
                    "max_tokens": int(m.get("max_tokens", 128000)),
                    "capabilities": list(m.get("capabilities") or ["tools"]),
                })
        new_provider = {
            "id": "prov_" + uuid4().hex[:8],
            "name": name,
            "group": "自定义供应商",
            "enabled": enabled,
            "base_url": base_url,
            "api_format": api_format,
            "api_key": api_key,
            "models": models,
        }
        with wb._providers_lock:
            custom = wb._read_custom_providers()
            custom.append(new_provider)
            wb._write_custom_providers(custom)
        safe = dict(new_provider)
        safe.pop("api_key", None)
        safe["key_set"] = bool(api_key)
        return JSONResponse(content={"status": "success", "provider": safe})

    @app.patch("/api/v1/settings/providers/{provider_id}", summary="更新自定义供应商", tags=["Workbench"])
    async def update_provider(provider_id: str, request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON"})
        with wb._providers_lock:
            custom = wb._read_custom_providers()
            target = next((p for p in custom if p.get("id") == provider_id), None)
            if not target:
                for p in wb._PRESET_PROVIDERS:
                    if p.get("id") == provider_id:
                        if "api_key" in body:
                            key_val = str(body["api_key"]).strip()
                            if key_val:
                                os.environ["GLM_API_KEY"] = key_val
                                wb._update_env_file({"GLM_API_KEY": key_val})
                                with wb._baseline_lock:
                                    raw = wb._read_baseline_raw()
                                    if raw.get("base_url", "").startswith("https://open.bigmodel.cn"):
                                        raw["api_key"] = key_val
                                        wb._write_toml_flat(wb._baseline_path(), raw)
                        safe = dict(p)
                        safe.pop("api_key", None)
                        safe["key_set"] = bool(os.environ.get("GLM_API_KEY"))
                        return JSONResponse(content={"status": "success", "provider": safe})
                return JSONResponse(status_code=404, content={"status": "error", "error": "供应商不存在"})

            if "name" in body and str(body["name"]).strip():
                target["name"] = str(body["name"]).strip()
            if "base_url" in body:
                target["base_url"] = str(body["base_url"]).strip()
            if "api_format" in body:
                target["api_format"] = str(body["api_format"]).strip()
            if "api_key" in body:
                key_val = str(body["api_key"]).strip()
                if key_val:
                    target["api_key"] = key_val
            if "enabled" in body:
                target["enabled"] = bool(body["enabled"])
            wb._write_custom_providers(custom)
            safe = dict(target)
        safe.pop("api_key", None)
        safe["key_set"] = bool(target.get("api_key"))
        return JSONResponse(content={"status": "success", "provider": safe})

    @app.delete("/api/v1/settings/providers/{provider_id}", summary="删除自定义供应商", tags=["Workbench"])
    @app.delete("/api/v1/settings/models/providers/{provider_id}", include_in_schema=False)
    async def delete_provider(provider_id: str) -> JSONResponse:
        with wb._providers_lock:
            custom = wb._read_custom_providers()
            initial_len = len(custom)
            custom = [p for p in custom if p.get("id") != provider_id]
            if len(custom) == initial_len:
                return JSONResponse(status_code=404, content={"status": "error", "error": "供应商不存在或不可删除"})
            wb._write_custom_providers(custom)
        return JSONResponse(content={"status": "success", "deleted": provider_id})

    @app.post("/api/v1/settings/providers/{provider_id}/models", summary="为供应商添加模型", tags=["Workbench"])
    async def add_provider_model(provider_id: str, request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON"})
        mname = str(body.get("name") or "").strip()
        if not mname:
            return JSONResponse(status_code=400, content={"status": "error", "error": "模型名称不能为空"})
        ctx = int(body.get("context_window") or body.get("context_length", 1000000))
        max_tok = int(body.get("max_tokens") or body.get("max_output_tokens", 128000))
        caps = list(body.get("capabilities") or ["tools"])
        in_types = list(body.get("input_types") or ["text"])
        out_types = list(body.get("output_types") or ["text"])

        with wb._providers_lock:
            custom = wb._read_custom_providers()
            target = next((p for p in custom if p.get("id") == provider_id), None)
            if not target:
                target = next((p for p in wb._PRESET_PROVIDERS if p.get("id") == provider_id), None)
                if not target:
                    return JSONResponse(status_code=404, content={"status": "error", "error": "供应商不存在"})
            models = target.setdefault("models", [])
            existing = next((m for m in models if m.get("name") == mname), None)
            if existing:
                existing["context_window"] = ctx
                existing["max_tokens"] = max_tok
                existing["capabilities"] = caps
                existing["input_types"] = in_types
                existing["output_types"] = out_types
            else:
                models.append({
                    "name": mname,
                    "context_window": ctx,
                    "max_tokens": max_tok,
                    "capabilities": caps,
                    "input_types": in_types,
                    "output_types": out_types,
                })
            wb._write_custom_providers(custom)
            safe = dict(target)
        safe.pop("api_key", None)
        safe["key_set"] = bool(target.get("api_key"))
        return JSONResponse(content={"status": "success", "provider": safe})

    @app.patch("/api/v1/settings/providers/{provider_id}/models/{model_name}", summary="修改模型", tags=["Workbench"])
    async def update_provider_model(provider_id: str, model_name: str, request: Request) -> JSONResponse:
        try:
            body = await request.json()
        except Exception:
            return JSONResponse(status_code=400, content={"status": "error", "error": "请求体必须为 JSON"})
        with wb._providers_lock:
            custom = wb._read_custom_providers()
            target = next((p for p in custom if p.get("id") == provider_id), None)
            if not target:
                target = next((p for p in wb._PRESET_PROVIDERS if p.get("id") == provider_id), None)
                if not target:
                    return JSONResponse(status_code=404, content={"status": "error", "error": "供应商不存在"})
            models = target.get("models", [])
            model_obj = next((m for m in models if m.get("name") == model_name), None)
            if not model_obj:
                return JSONResponse(status_code=404, content={"status": "error", "error": f"模型 {model_name} 不存在"})
            if "new_name" in body and str(body["new_name"]).strip():
                model_obj["name"] = str(body["new_name"]).strip()
            if "context_window" in body:
                model_obj["context_window"] = int(body["context_window"])
            elif "context_length" in body:
                model_obj["context_window"] = int(body["context_length"])
            if "max_tokens" in body:
                model_obj["max_tokens"] = int(body["max_tokens"])
            elif "max_output_tokens" in body:
                model_obj["max_tokens"] = int(body["max_output_tokens"])
            if "capabilities" in body:
                model_obj["capabilities"] = list(body["capabilities"])
            if "input_types" in body:
                model_obj["input_types"] = list(body["input_types"])
            if "output_types" in body:
                model_obj["output_types"] = list(body["output_types"])
            wb._write_custom_providers(custom)
            safe = dict(target)
        safe.pop("api_key", None)
        safe["key_set"] = bool(target.get("api_key"))
        return JSONResponse(content={"status": "success", "provider": safe})

    @app.delete("/api/v1/settings/providers/{provider_id}/models/{model_name}", summary="删除模型", tags=["Workbench"])
    async def delete_provider_model(provider_id: str, model_name: str) -> JSONResponse:
        with wb._providers_lock:
            custom = wb._read_custom_providers()
            target = next((p for p in custom if p.get("id") == provider_id), None)
            if not target:
                target = next((p for p in wb._PRESET_PROVIDERS if p.get("id") == provider_id), None)
                if not target:
                    return JSONResponse(status_code=404, content={"status": "error", "error": "供应商不存在"})
            models = target.get("models", [])
            target["models"] = [m for m in models if m.get("name") != model_name]
            wb._write_custom_providers(custom)
            safe = dict(target)
        safe.pop("api_key", None)
        safe["key_set"] = bool(target.get("api_key"))
        return JSONResponse(content={"status": "success", "provider": safe})

    def _resolve_probe_target(body: dict[str, Any], target: dict[str, Any] | None) -> tuple[str, str, JSONResponse | None]:
        saved_base_url = str(target.get("base_url") or "").strip().rstrip("/") if target else ""
        body_base_url = str(body.get("base_url") or "").strip().rstrip("/")
        body_api_key = str(body.get("api_key") or "").strip()
        if target is not None and body_base_url and body_base_url != saved_base_url and not body_api_key:
            return "", "", JSONResponse(
                status_code=400,
                content={
                    "status": "error",
                    "latency_ms": 0,
                    "error": "修改 base_url 测速时必须同时重新提供 api_key，防止已存密钥外泄",
                },
            )
        base_url = body_base_url or saved_base_url
        api_key = body_api_key or str((target.get("api_key") if target else "") or "").strip()
        return base_url, api_key, None

    async def _execute_provider_probe(request: Request, provider_id: str | None = None) -> JSONResponse:
        sanitize_no_proxy()
        body: dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:
            pass

        target = None
        is_preset = False
        if provider_id and provider_id != "undefined" and provider_id != "null":
            target, is_preset = wb._find_provider(provider_id)

        base_url, api_key, reject_resp = _resolve_probe_target(body, target)
        if reject_resp is not None:
            return reject_resp
        if not base_url:
            return JSONResponse(content={"status": "error", "error": "未配置 Base URL", "latency_ms": 0})
        if is_preset and not api_key:
            api_key = os.environ.get("GLM_API_KEY", "") or wb._read_baseline_raw().get("api_key", "")
        if not api_key:
            return JSONResponse(content={"status": "error", "error": "未填写 API Key，请先配置有效 Key 后测速", "latency_ms": 0})
        headers = {"User-Agent": "openBIMAgent/1.0", "Authorization": f"Bearer {api_key}"}

        start_t = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=6.0, trust_env=False) as client:
                probe_url = base_url + "/models"
                try:
                    resp = await client.get(probe_url, headers=headers)
                    elapsed_ms = int((time.perf_counter() - start_t) * 1000)
                    if resp.status_code in (200, 201):
                        models_data = []
                        try:
                            rj = resp.json()
                            raw_list = rj.get("data") if isinstance(rj.get("data"), list) else rj.get("models")
                            if isinstance(raw_list, list):
                                models_data = [
                                    m.get("id") or m.get("name")
                                    for m in raw_list
                                    if isinstance(m, dict) and (m.get("id") or m.get("name"))
                                ]
                        except Exception:
                            pass
                        return JSONResponse(content={
                            "status": "success",
                            "latency_ms": elapsed_ms,
                            "message": f"连接正常 ({elapsed_ms}ms)",
                            "models": models_data,
                        })
                    if resp.status_code in (401, 403):
                        return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "error": f"鉴权未通过 (HTTP {resp.status_code})：请检查 API Key"})
                    return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "error": f"端点异常 (HTTP {resp.status_code})"})
                except httpx.HTTPStatusError as e:
                    elapsed_ms = int((time.perf_counter() - start_t) * 1000)
                    return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "error": f"HTTP 错误: {e.response.status_code}"})
        except Exception as exc:
            elapsed_ms = int((time.perf_counter() - start_t) * 1000)
            err_msg = str(exc)
            if "ConnectTimeout" in err_msg or "ReadTimeout" in err_msg:
                return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "error": "请求超时 (6s)"})
            return JSONResponse(content={"status": "error", "latency_ms": elapsed_ms, "error": f"网络不可达: {exc.__class__.__name__}"})

    @app.post("/api/v1/settings/providers/probe", summary="连通性测速探针 (临时配置)", tags=["Workbench"])
    async def probe_provider_adhoc(request: Request) -> JSONResponse:
        return await _execute_provider_probe(request, None)

    @app.post("/api/v1/settings/providers/{provider_id}/probe", summary="连通性测速探针", tags=["Workbench"])
    async def probe_provider(request: Request, provider_id: str) -> JSONResponse:
        return await _execute_provider_probe(request, provider_id)

    async def _execute_fetch_models(request: Request, provider_id: str | None = None) -> JSONResponse:
        sanitize_no_proxy()
        body: dict[str, Any] = {}
        try:
            body = await request.json()
        except Exception:
            pass
        target = None
        if provider_id and provider_id != "undefined" and provider_id != "null":
            target, _ = wb._find_provider(provider_id)
        base_url, api_key, reject_resp = _resolve_probe_target(body, target)
        if reject_resp is not None:
            return reject_resp
        if not base_url:
            return JSONResponse(content={"status": "error", "error": "未配置 Base URL", "models": []})
        if not api_key:
            return JSONResponse(content={"status": "error", "error": "未填写 API Key", "models": []})

        headers = {"User-Agent": "openBIMAgent/1.0", "Authorization": f"Bearer {api_key}"}
        start_t = time.perf_counter()
        try:
            async with httpx.AsyncClient(timeout=8.0, trust_env=False) as client:
                resp = await client.get(f"{base_url}/models", headers=headers)
                elapsed_ms = int((time.perf_counter() - start_t) * 1000)
                if resp.status_code in (200, 201):
                    rj = resp.json()
                    raw_list = rj.get("data") if isinstance(rj.get("data"), list) else rj.get("models")
                    if isinstance(raw_list, list):
                        models_data = []
                        for m in raw_list:
                            if isinstance(m, dict):
                                mid = m.get("id") or m.get("name")
                                if mid:
                                    models_data.append({
                                        "id": str(mid),
                                        "name": str(mid),
                                        "input_types": m.get("input_modalities") or ["text"],
                                    })
                        return JSONResponse(content={
                            "status": "success",
                            "latency_ms": elapsed_ms,
                            "models": models_data,
                            "count": len(models_data),
                        })
                    return JSONResponse(content={"status": "error", "error": "接口未返回预期的模型数组", "models": []})
                if resp.status_code in (401, 403):
                    return JSONResponse(content={"status": "error", "error": f"鉴权失败 (HTTP {resp.status_code})，请检查 API Key", "models": []})
                return JSONResponse(content={"status": "error", "error": f"端点返回 HTTP {resp.status_code}", "models": []})
        except Exception as exc:
            return JSONResponse(content={"status": "error", "error": f"拉取失败: {str(exc)}", "models": []})

    @app.post("/api/v1/settings/providers/fetch_models", summary="拉取可用模型列表 (临时配置)", tags=["Workbench"])
    async def fetch_provider_models_adhoc(request: Request) -> JSONResponse:
        return await _execute_fetch_models(request, None)

    @app.post("/api/v1/settings/providers/{provider_id}/fetch_models", summary="拉取可用模型列表", tags=["Workbench"])
    async def fetch_provider_models(request: Request, provider_id: str) -> JSONResponse:
        return await _execute_fetch_models(request, provider_id)

    @app.post("/api/v1/settings/models/probe", summary="连通性测速探针 (按模型别名)", tags=["Workbench"], include_in_schema=False)
    async def probe_model_alias(request: Request) -> JSONResponse:
        try:
            body = await request.json()
            pid = str(body.get("provider_id") or "").strip()
            return await probe_provider(request, pid)
        except Exception as e:
            return JSONResponse(status_code=400, content={"status": "error", "error": str(e)})

    @app.get(
        "/api/v1/usage",
        summary="LLM 用量仪表盘（真实调用流水账 out/usage_log.jsonl 聚合：总量/按日/按模型/最近）",
        tags=["Workbench"],
    )
    async def usage_summary() -> dict[str, Any]:
        from openbimagent.server.usage_ledger import _iter_entries, aggregate

        if not _iter_entries():
            path = wb._REPO_ROOT / "out" / "usage_summary.json"
            if path.is_file():
                try:
                    legacy = json.loads(path.read_text(encoding="utf-8"))
                    if legacy.get("total", {}).get("calls"):
                        return {"status": "success", "usage": legacy, "source": "legacy"}
                except (json.JSONDecodeError, OSError):
                    pass
            return {"status": "success", "usage": None}
        return {"status": "success", "usage": aggregate(), "source": "ledger"}
