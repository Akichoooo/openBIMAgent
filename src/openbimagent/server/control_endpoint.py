"""M2 P3 受控写控制网络端点。

将认证后的远程控制请求经 M2ControlPreflight 策略核、M2IdempotencyTransaction
幂等状态机收敛为可审计的 Runtime IPC 代理，再经注入的 ipc_caller 转发到唯一
Runtime lease owner。本模块不持有 Runtime lease、不读取 IPC discovery token、
不构造 Runtime。幂等键同键同义复用、同键异义冲突。

认证主体由 principal_provider 注入（server 配置决定的受信任身份来源），
任何客户端都不能自行声明 actor 或角色。
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from openbimagent.server.authentication import M2AuthenticatedPrincipal
from openbimagent.server.contracts import (
    M2_API_PROTOCOL_VERSION,
    M2ApiEnvelope,
    M2ControlRequest,
    M2ErrorCode,
    make_m2_api_error,
    validate_m2_correlation_id,
)
from openbimagent.server.control_preflight import (
    M2ControlPreflight,
    M2ControlPreflightError,
    M2ControlProxyPlan,
)
from openbimagent.server.idempotency_transaction import (
    M2IdempotencyCasCommand,
    M2IdempotencyRecord,
    M2IdempotencyStore,
    M2IdempotencyTransaction,
    M2IdempotencyTransactionDisposition,
    M2IdempotencyTransactionError,
)

M2_CONTROL_ENDPOINT_VERSION = "0.1"

PrincipalProvider = Callable[[Request], M2AuthenticatedPrincipal]
IpcCaller = Callable[[M2ControlProxyPlan], dict[str, Any]]
IdempotencyStore = Callable[[str], M2IdempotencyRecord | None]
IdempotencyWriter = Callable[[M2IdempotencyCasCommand], Any]


def _safe_request_id(raw: str | None) -> str:
    try:
        return validate_m2_correlation_id(raw or "invalid-request")
    except ValueError:
        return "invalid-request"


def _error_response(status_code: int, error: Any) -> JSONResponse:
    envelope = M2ApiEnvelope(
        protocol_version=M2_API_PROTOCOL_VERSION,
        request_id=error.request_id,
        ok=False,
        error=error,
    )
    return JSONResponse(status_code=status_code, content=envelope.model_dump(mode="json"))


def add_control_endpoint(
    app: FastAPI,
    *,
    principal_provider: PrincipalProvider,
    ipc_caller: IpcCaller,
    idempotency_store: IdempotencyStore | M2IdempotencyStore,
    idempotency_writer: IdempotencyWriter | None = None,
    preflight: M2ControlPreflight | None = None,
    transaction: M2IdempotencyTransaction | None = None,
) -> None:
    preflight = preflight or M2ControlPreflight()
    transaction = transaction or M2IdempotencyTransaction()
    mem_records: dict[str, M2IdempotencyRecord] = {}
    store_lock = threading.Lock()

    def _read_record(scope: str) -> M2IdempotencyRecord | None:
        record: M2IdempotencyRecord | None
        if callable(idempotency_store):
            record = idempotency_store(scope)
        elif hasattr(idempotency_store, "read"):
            record = idempotency_store.read(scope)
        else:
            raise TypeError("idempotency_store 必须是可调用对象或实现 read() 的存储实例")
        if record is None and idempotency_writer is None and not (
            hasattr(idempotency_store, "compare_and_swap")
            or hasattr(idempotency_store, "apply_cas")
            or hasattr(idempotency_store, "put")
        ):
            with store_lock:
                return mem_records.get(scope)
        return record

    def _apply_mutation(command: M2IdempotencyCasCommand) -> bool:
        if idempotency_writer is not None:
            result = idempotency_writer(command)
            return bool(result.applied) if hasattr(result, "applied") else True
        if hasattr(idempotency_store, "compare_and_swap"):
            result = idempotency_store.compare_and_swap(command)
            return bool(result.applied)
        if hasattr(idempotency_store, "apply_cas"):
            result = idempotency_store.apply_cas(command)
            return bool(result.applied) if hasattr(result, "applied") else True
        if hasattr(idempotency_store, "put"):
            idempotency_store.put(command.idempotency_scope_sha256, command.replacement)
            return True
        with store_lock:
            current = mem_records.get(command.idempotency_scope_sha256)
            current_rev = current.revision if current is not None else None
            if current_rev != command.expected_revision:
                return False
            mem_records[command.idempotency_scope_sha256] = command.replacement
            return True

    @app.post("/api/v1/control")
    async def _control(request: Request) -> JSONResponse:
        request_id = _safe_request_id(request.headers.get("x-request-id"))
        try:
            principal = principal_provider(request)
        except Exception:
            error = make_m2_api_error(
                code=M2ErrorCode.UNAUTHORIZED, message="认证失败", request_id=request_id
            )
            return _error_response(401, error)

        try:
            body = await request.json()
            control_request = M2ControlRequest(**body)
        except Exception:
            error = make_m2_api_error(
                code=M2ErrorCode.INVALID_REQUEST, message="控制请求无效", request_id=request_id
            )
            return _error_response(400, error)

        try:
            plan = preflight.prepare(principal=principal, request=control_request)
        except M2ControlPreflightError as exc:
            error = exc.to_api_error(request_id)
            status = 403 if exc.code is M2ErrorCode.FORBIDDEN else 400
            return _error_response(status, error)

        reservation_id = f"res-{uuid.uuid4().hex}"
        try:
            existing = _read_record(plan.idempotency_scope_sha256)
            decision = transaction.reserve(
                plan=plan,
                existing=existing,
                reservation_id=reservation_id,
            )
        except M2IdempotencyTransactionError as exc:
            return _error_response(409, exc.to_api_error(request_id))

        if decision.disposition is M2IdempotencyTransactionDisposition.REPLAY:
            envelope = M2ApiEnvelope(
                protocol_version=M2_API_PROTOCOL_VERSION,
                request_id=request_id,
                ok=True,
                data={"receipt_id": decision.receipt_id, "replayed": True},
            )
            return JSONResponse(status_code=200, content=envelope.model_dump(mode="json"))
        if decision.disposition is not M2IdempotencyTransactionDisposition.ACQUIRED:
            error = make_m2_api_error(
                code=M2ErrorCode.IDEMPOTENCY_CONFLICT,
                message="幂等键冲突或在途",
                request_id=request_id,
            )
            return _error_response(409, error)

        if decision.mutation is not None and not _apply_mutation(decision.mutation):
            error = make_m2_api_error(
                code=M2ErrorCode.IDEMPOTENCY_CONFLICT,
                message="幂等键并发冲突",
                request_id=request_id,
            )
            return _error_response(409, error)

        reserved_record = decision.mutation.replacement if decision.mutation is not None else existing

        try:
            response = ipc_caller(plan)
        except Exception as exc:
            error = make_m2_api_error(
                code=M2ErrorCode.RUNTIME_UNAVAILABLE,
                message=f"Runtime IPC 调用失败: {exc}",
                request_id=request_id,
            )
            return _error_response(503, error)

        raw_receipt = (response or {}).get("receipt_id") if isinstance(response, dict) else None
        receipt_id = str(raw_receipt or f"rcpt-{plan.idempotency_scope_sha256[:16]}")
        if reserved_record is not None:
            try:
                commit_decision = transaction.complete(
                    plan=plan,
                    existing=reserved_record,
                    reservation_id=reservation_id,
                    receipt_id=receipt_id,
                )
                if commit_decision.mutation is not None:
                    _apply_mutation(commit_decision.mutation)
            except M2IdempotencyTransactionError:
                pass

        envelope = M2ApiEnvelope(
            protocol_version=M2_API_PROTOCOL_VERSION,
            request_id=request_id,
            ok=True,
            data=response,
        )
        return JSONResponse(status_code=200, content=envelope.model_dump(mode="json"))