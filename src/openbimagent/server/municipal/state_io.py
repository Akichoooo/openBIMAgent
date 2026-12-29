"""市政工作台 JSON-Pointer 操作、哈希/审阅凭证、违规键聚合与沙箱账本辅助函数。"""

from __future__ import annotations

import hashlib
import json
from copy import deepcopy
from datetime import datetime, timezone
from typing import Any

from openbimagent.server.paths import WorkflowError


def _hash(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(
            value,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            allow_nan=False,
        ).encode()
    ).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _review_token(state: dict) -> str:
    return _hash({key: state.get(key) for key in ("revision", "candidate_sha256", "validation", "visual", "locks")})


def _tokens(path: str) -> list[str]:
    if not isinstance(path, str) or not path.startswith("/") or path == "/":
        raise WorkflowError("参数路径无效。", 422)
    return [part.replace("~1", "/").replace("~0", "~") for part in path[1:].split("/")]


def _at(value: Any, path: str) -> Any:
    try:
        for key in _tokens(path):
            value = value[int(key)] if isinstance(value, list) else value[key]
        return value
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise WorkflowError(f"参数已不存在：{path}。请刷新任务。") from exc


def _replace(value: dict, path: str, replacement: Any) -> None:
    keys = _tokens(path)
    parent: Any = value
    try:
        for key in keys[:-1]:
            parent = parent[int(key)] if isinstance(parent, list) else parent[key]
        key = int(keys[-1]) if isinstance(parent, list) else keys[-1]
        parent[key] = deepcopy(replacement)
    except (KeyError, IndexError, ValueError, TypeError) as exc:
        raise WorkflowError(f"无法修改参数：{path}。", 422) from exc


def _validate(candidate: dict, context: dict | None) -> dict:
    from openbimagent.utility.candidate import (
        FrozenRuleContext,
        UtilityCandidate,
        validate_utility_candidate,
    )

    result = validate_utility_candidate(
        UtilityCandidate(solver_input=candidate),
        rule_context=FrozenRuleContext.model_validate(context) if context else None,
    )
    return result.model_dump(mode="json")


def _is_tier2_exempt(issue: dict) -> bool:
    return bool(issue.get("exception_applied") or (issue.get("evidence") or {}).get("exception_applied"))


def _blocking(validation: dict) -> set[str]:
    return {
        f"{i.get('rule_id')}|{i.get('check_name')}|{i.get('object_ids')}|{i.get('field_path')}"
        for i in validation.get("issues", [])
        if i.get("status") in {"fail", "unknown"} and i.get("severity") != "info" and not _is_tier2_exempt(i)
    }


def _compact_sandbox_ledger(ledger: dict) -> dict:
    """压缩沙箱帕累托账本以便写进 history（去掉补丁正文，保留比选指标）。"""
    return {
        "winning_operator": ledger.get("winning_operator"),
        "baseline": ledger.get("baseline"),
        "pareto_proposals": [
            {key: value for key, value in proposal.items() if key not in {"patches", "engineering_cost"}}
            for proposal in ledger.get("pareto_proposals", [])
        ],
    }


def _safe_sandbox_ledger(state: dict, operator_priority: list[str] | None = None) -> dict | None:
    """计算当前状态的 CEGIS 沙箱账本；任何失败都不得阻断主流程。"""
    try:
        from openbimagent.utility.candidate import UtilityCandidate, propose_candidate_repairs_with_ledger

        candidate = state.get("candidate")
        if not isinstance(candidate, dict):
            return None
        return propose_candidate_repairs_with_ledger(
            UtilityCandidate(solver_input=deepcopy(candidate)),
            rule_context=state.get("rule_context"),
            locked_paths=[item.get("path") for item in state.get("locks", []) if isinstance(item, dict)],
            operator_priority=operator_priority,
        )
    except Exception:  # noqa: BLE001 — 账本只做审计，绝不影响迭代主路径
        return None


def _safe_engineering_cost(candidate: dict) -> dict | None:
    try:
        from openbimagent.utility.candidate_cost import compute_engineering_cost

        return compute_engineering_cost(candidate)
    except Exception:  # noqa: BLE001
        return None


def _hard_failure_keys(validation: dict) -> set[str]:
    """P0-1：硬失败与阻断统计同时覆盖 FAIL / UNKNOWN / REVIEW_REQUIRED（排除 info 与 Tier-2 特批）。"""
    return {
        f"{i.get('rule_id')}|{i.get('check_name')}|{i.get('object_ids')}|{i.get('field_path')}"
        for i in validation.get("issues", [])
        if str(i.get("status") or "").lower() in {"fail", "unknown", "review_required"}
        and str(i.get("severity") or "error").lower() != "info"
        and not _is_tier2_exempt(i)
    }


def _failure_rule_ids(validation: dict) -> set[str]:
    return {
        str(i.get("rule_id"))
        for i in validation.get("issues", [])
        if i.get("status") in {"fail", "unknown"} and i.get("severity") != "info" and i.get("rule_id")
    }


__all__ = [
    "_at",
    "_blocking",
    "_compact_sandbox_ledger",
    "_failure_rule_ids",
    "_hard_failure_keys",
    "_hash",
    "_is_tier2_exempt",
    "_now",
    "_replace",
    "_review_token",
    "_safe_engineering_cost",
    "_safe_sandbox_ledger",
    "_tokens",
    "_validate",
]
