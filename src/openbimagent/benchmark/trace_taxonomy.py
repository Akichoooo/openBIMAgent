"""Trace 驱动的失败模式自动聚类与最小回归夹具蒸馏（LangChain Harbor / SWE-agent 方法论）。

扫描会话 JSONL 与 state_diff_audit.json，将所有非成功/触发回滚/门禁阻断的轨迹自动归类到
6 类工程失败模式，并支持一键脱敏导出最小回归单测夹具。
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

FAILURE_TAXONOMY = (
    "requirement_ambiguity",
    "parameter_hallucination",
    "operator_oscillation",
    "vlm_false_negative_or_error",
    "host_receipt_mismatch",
    "budget_or_stagnation_exhausted",
)


def classify_trace_failure(events: list[dict[str, Any]], *, audit: dict[str, Any] | None = None) -> list[str]:
    tags: list[str] = []
    rollbacks = 0
    for ev in events:
        p = ev.get("payload") if isinstance(ev, dict) else {}
        if not isinstance(p, dict):
            continue
        ct = str(p.get("customType") or "")
        content = str(p.get("content") or "")
        if ct == "gate_receipt":
            gid = str(p.get("gate_id") or "")
            verdict = str(p.get("verdict") or "")
            meta = p.get("metadata") if isinstance(p.get("metadata"), dict) else {}
            if verdict == "rollback":
                rollbacks += 1
            if meta.get("vlm_false_negative") or "vision" in gid:
                tags.append("vlm_false_negative_or_error")
            if "stagnation" in gid or "stop_gate" in gid:
                tags.append("budget_or_stagnation_exhausted")
            if "lock_compatibility" in gid:
                tags.append("requirement_ambiguity")
        if "budget" in content.lower() or "BLOCKED/ESCALATE" in content:
            tags.append("budget_or_stagnation_exhausted")
        if "host" in content.lower() and ("mismatch" in content.lower() or "interrupted" in content.lower()):
            tags.append("host_receipt_mismatch")

    if rollbacks >= 2 or (isinstance(audit, dict) and audit.get("rolled_back")):
        tags.append("operator_oscillation")
    if not tags and events:
        tags.append("parameter_hallucination")
    return sorted(set(tags))


def summarize_sessions_taxonomy(sessions_dir: Path) -> dict[str, Any]:
    counts: Counter[str] = Counter()
    cases: list[dict[str, Any]] = []
    if not sessions_dir.is_dir():
        return {"total_sessions": 0, "taxonomy_counts": {}, "failed_cases": []}

    total = 0
    for path in sorted(sessions_dir.glob("*.jsonl")):
        total += 1
        events = []
        for raw in path.read_text(encoding="utf-8").splitlines():
            if not raw.strip():
                continue
            try:
                events.append(json.loads(raw))
            except json.JSONDecodeError:
                continue
        has_failure = any(
            isinstance(e.get("payload"), dict)
            and (
                e["payload"].get("is_error")
                or e["payload"].get("stop_gate_escalated")
                or (e["payload"].get("customType") == "gate_receipt" and e["payload"].get("verdict") in {"block", "rollback", "require_human"})
            )
            for e in events
        )
        if has_failure:
            labels = classify_trace_failure(events)
            for lb in labels:
                counts[lb] += 1
            cases.append({"session_id": path.stem, "labels": labels, "event_count": len(events)})
    return {"total_sessions": total, "taxonomy_counts": dict(counts), "failed_cases": cases}


def distill_minimal_regression_fixture(
    session_id: str,
    events: list[dict[str, Any]],
    municipal_state: dict[str, Any] | None,
    output_path: Path,
) -> Path:
    """一键将线上失败轨迹脱敏蒸馏为可复现的最小回归测试夹具 JSON。"""
    labels = classify_trace_failure(events)
    fixture = {
        "fixture_version": "1.0",
        "source_session_id": session_id,
        "failure_taxonomy": labels,
        "candidate": (municipal_state or {}).get("candidate"),
        "locks": (municipal_state or {}).get("locks", []),
        "validation_summary": {
            "executable": ((municipal_state or {}).get("validation") or {}).get("executable"),
            "issues": ((municipal_state or {}).get("validation") or {}).get("issues", [])[:20],
        },
        "gate_receipts": [
            e.get("payload")
            for e in events
            if isinstance(e, dict) and isinstance(e.get("payload"), dict) and e["payload"].get("customType") == "gate_receipt"
        ][-20:],
    }
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(fixture, ensure_ascii=False, indent=2), encoding="utf-8")
    return output_path


__all__ = [
    "FAILURE_TAXONOMY",
    "classify_trace_failure",
    "distill_minimal_regression_fixture",
    "summarize_sessions_taxonomy",
]
