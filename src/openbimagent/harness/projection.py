"""后端统一 RunProjection 投影器：实时 SSE 与历史回放严格同源（U-1 ~ U-9）。

将 Session JSONL 事件流、市政工作台状态、活跃运行状态、待办审批/提问编译为一份强类型前端视图模型，
消除前端从自然语言文本猜角色、猜 IR 更新、猜门禁状态的启发式逻辑。
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from openbimagent.harness.gates import (
    blocking_issue_identities,
    build_gate_status_rail,
    summarize_gate_interceptions,
)

PROJECTION_VERSION = "2.0"


def _event_payload(ev: Any) -> dict[str, Any]:
    if isinstance(ev, dict):
        p = ev.get("payload")
        return p if isinstance(p, dict) else {}
    p = getattr(ev, "payload", None)
    if isinstance(p, dict):
        return p
    if hasattr(p, "model_dump"):
        return p.model_dump(mode="json")
    return {}


def _event_field(ev: Any, key: str, default: Any = None) -> Any:
    if isinstance(ev, dict):
        return ev.get(key, default)
    return getattr(ev, key, default)


def _extract_viewpoints(
    municipal_state: dict[str, Any] | None,
    *,
    nbv_resolver: Any | None = None,
) -> list[dict[str, Any]]:
    """从市政状态提取 BCF 式视点书签（冲突对象、NBV 冲突焦点与净距指标），供 3D 视口一键飞镜。"""
    if not isinstance(municipal_state, dict):
        return []
    candidate = municipal_state.get("candidate")
    validation = municipal_state.get("validation")
    if not isinstance(candidate, dict) or not isinstance(validation, dict):
        return []
    nodes_by_id = {
        str(n.get("node_id")): n
        for n in (candidate.get("nodes") or [])
        if isinstance(n, dict) and n.get("node_id")
    }
    segs_by_id = {
        str(s.get("segment_id")): s
        for s in (candidate.get("segments") or [])
        if isinstance(s, dict) and s.get("segment_id")
    }
    viewpoints: list[dict[str, Any]] = []
    for idx, issue in enumerate(validation.get("issues") or []):
        if not isinstance(issue, dict):
            continue
        status = str(issue.get("status") or "").lower()
        if status not in {"fail", "unknown", "review_required"}:
            continue
        object_ids = [str(o) for o in (issue.get("object_ids") or []) if o]
        focus = None
        for oid in object_ids:
            if oid in nodes_by_id:
                n = nodes_by_id[oid]
                focus = [float(n.get("x_m", 0.0)), float(n.get("y_m", 0.0)), float(n.get("invert_m", n.get("ground_m", 0.0)))]
                break
            if oid in segs_by_id:
                s = segs_by_id[oid]
                sn = nodes_by_id.get(str(s.get("start_node_id") or ""))
                en = nodes_by_id.get(str(s.get("end_node_id") or ""))
                if sn and en:
                    focus = [
                        (float(sn.get("x_m", 0.0)) + float(en.get("x_m", 0.0))) / 2.0,
                        (float(sn.get("y_m", 0.0)) + float(en.get("y_m", 0.0))) / 2.0,
                        (float(sn.get("invert_m", 0.0)) + float(en.get("invert_m", 0.0))) / 2.0,
                    ]
                    break
        nbv = None
        if callable(nbv_resolver):
            try:
                seg_target = next((oid for oid in object_ids if oid in segs_by_id), None)
                if seg_target:
                    nbv = nbv_resolver(candidate, segment_id=seg_target)
                    if isinstance(nbv, dict) and isinstance(nbv.get("focus_center_m"), (list, tuple)):
                        focus = [float(v) for v in nbv["focus_center_m"]]
            except Exception:
                nbv = None
        viewpoints.append(
            {
                "viewpoint_id": f"vp-{idx + 1}-{issue.get('rule_id') or 'issue'}",
                "rule_id": issue.get("rule_id"),
                "check_name": issue.get("check_name"),
                "status": status,
                "detail": issue.get("detail") or "",
                "object_ids": object_ids,
                "field_path": issue.get("field_path"),
                "measured_value": issue.get("measured_value"),
                "required_value": issue.get("required_value"),
                "unit": issue.get("unit"),
                "focus_center_m": focus,
                "nbv": nbv,
            }
        )
    return viewpoints


def _candidate_diff_from_history(municipal_state: dict[str, Any] | None) -> list[dict[str, Any]]:
    """从市政修订历史生成结构化候选 Diff 摘要（供回合卡展示，不靠前端猜文本）。"""
    if not isinstance(municipal_state, dict):
        return []
    history = [h for h in (municipal_state.get("history") or []) if isinstance(h, dict)]
    diffs: list[dict[str, Any]] = []
    for entry in history:
        action = entry.get("action")
        if action in {"repair", "auto_loop_rollback", "save", "confirm", "export", "reconfirm_locks"}:
            patches = entry.get("patches") if isinstance(entry.get("patches"), list) else []
            diffs.append(
                {
                    "action": action,
                    "source": entry.get("source"),
                    "revision": entry.get("revision"),
                    "requirement_revision": entry.get("requirement_revision"),
                    "at": entry.get("at"),
                    "patch_count": len(patches),
                    "patches": patches[:12],
                    "rolled_back": action == "auto_loop_rollback",
                    "reason": entry.get("reason"),
                    "engineering_cost": entry.get("engineering_cost"),
                    "gate_receipt": entry.get("gate_receipt"),
                }
            )
    return diffs[-20:]


def project_run(
    events: list[Any],
    *,
    session_id: str,
    municipal_state: dict[str, Any] | None = None,
    active_run: dict[str, Any] | None = None,
    approvals: list[dict[str, Any]] | None = None,
    questions: list[dict[str, Any]] | None = None,
    nbv_resolver: Any | None = None,
    read_errors: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """纯函数投影：把事件流 + 状态编译为统一前端视图模型（实时与回放完全一致）。"""
    gate_receipts: list[dict[str, Any]] = []
    if isinstance(municipal_state, dict):
        for r in municipal_state.get("gate_receipts") or []:
            if isinstance(r, dict):
                gate_receipts.append(r)

    subagents: dict[str, dict[str, Any]] = {}
    turns: list[dict[str, Any]] = []
    current_turn: dict[str, Any] | None = None
    pinned_errors: list[dict[str, Any]] = []
    pinned_rollbacks: list[dict[str, Any]] = []
    prompt_tokens = 0
    completion_tokens = 0
    goal = ""
    active_action = ""
    ir_updated_seq = 0
    last_event_id: str | None = None
    first_ts: str | None = None
    last_ts: str | None = None

    def _ensure_turn(turn_id: str, at: str | None) -> dict[str, Any]:
        nonlocal current_turn
        if current_turn is None:
            current_turn = {
                "turn_id": turn_id,
                "started_at": at,
                "user_message": None,
                "assistant_messages": [],
                "decision_summaries": [],
                "tools": [],
                "checkpoints": [],
                "gate_receipts": [],
                "subagents": [],
                "has_error": False,
                "has_rollback": False,
            }
            turns.append(current_turn)
        return current_turn

    tool_cards_by_id: dict[str, dict[str, Any]] = {}

    for idx, ev in enumerate(events or []):
        ev_id = str(_event_field(ev, "id", f"ev-{idx}"))
        ev_type = str(_event_field(ev, "type", ""))
        ts = _event_field(ev, "timestamp")
        last_event_id = ev_id
        if first_ts is None and ts:
            first_ts = str(ts)
        if ts:
            last_ts = str(ts)
        p = _event_payload(ev)

        if ev_type == "message":
            role = str(p.get("role") or "")
            content = str(p.get("content") or "")
            if p.get("gen_ai.usage.prompt_tokens"):
                prompt_tokens += int(p["gen_ai.usage.prompt_tokens"])
            if p.get("gen_ai.usage.completion_tokens"):
                completion_tokens += int(p["gen_ai.usage.completion_tokens"])
            if role == "user" and not p.get("stop_gate"):
                if not goal and content.strip():
                    goal = content.strip()[:240]
                current_turn = {
                    "turn_id": ev_id,
                    "started_at": ts,
                    "user_message": {"id": ev_id, "content": content, "steer": bool(p.get("steer")), "at": ts},
                    "assistant_messages": [],
                    "decision_summaries": [],
                    "tools": [],
                    "checkpoints": [],
                    "gate_receipts": [],
                    "subagents": [],
                    "has_error": False,
                    "has_rollback": False,
                }
                turns.append(current_turn)
            elif role == "assistant":
                t = _ensure_turn(ev_id, ts)
                is_err = bool(p.get("is_error") or p.get("stop_gate_escalated"))
                msg_entry = {
                    "id": ev_id,
                    "content": content,
                    "model": p.get("gen_ai.request.model"),
                    "is_error": is_err,
                    "terminal_status": p.get("terminal_status"),
                    "at": ts,
                }
                t["assistant_messages"].append(msg_entry)
                if is_err:
                    t["has_error"] = True
                    pinned_errors.append({"id": ev_id, "kind": "error", "title": "执行受阻 / 错误", "detail": content[:300], "at": ts})

        elif ev_type == "tool_call":
            t = _ensure_turn(ev_id, ts)
            call_id = str(p.get("toolCallId") or ev_id)
            tool_name = str(p.get("toolName") or "tool")
            phase = str(p.get("phase") or "call")
            card = tool_cards_by_id.get(call_id)
            if card is None:
                card = {
                    "tool_call_id": call_id,
                    "tool_name": tool_name,
                    "args_summary": p.get("args_summary") or "",
                    "status": "running",
                    "ui_view": None,
                    "llm_view": None,
                    "started_at": ts,
                    "finished_at": None,
                }
                tool_cards_by_id[call_id] = card
                t["tools"].append(card)
            if phase == "result" or p.get("status") is not None:
                card["status"] = str(p.get("status") or "ok")
                card["ui_view"] = p.get("result_ui_view")
                card["llm_view"] = p.get("result_llm_view")
                card["finished_at"] = ts
                active_action = ""
            else:
                active_action = tool_name

        elif ev_type == "custom":
            ct = str(p.get("customType") or "")
            t = _ensure_turn(ev_id, ts)
            if ct == "gate_receipt":
                gate_receipts.append(p)
                t["gate_receipts"].append(p)
                if p.get("verdict") == "rollback":
                    t["has_rollback"] = True
                    pinned_rollbacks.append(
                        {
                            "id": p.get("receipt_id") or ev_id,
                            "kind": "rollback",
                            "title": f"防退化回滚 · {p.get('gate_id')}",
                            "detail": p.get("reason") or "",
                            "at": p.get("at") or ts,
                        }
                    )
                elif p.get("verdict") in {"block", "require_human"}:
                    pinned_errors.append(
                        {
                            "id": p.get("receipt_id") or ev_id,
                            "kind": "gate_blocked",
                            "title": f"门禁阻断 · {p.get('gate_id')}",
                            "detail": p.get("reason") or "",
                            "remediation": p.get("remediation_hint") or "",
                            "at": p.get("at") or ts,
                        }
                    )
            elif ct == "decision_summary":
                t["decision_summaries"].append(p)
            elif ct == "municipal_checkpoint":
                t["checkpoints"].append(p)
                ir_updated_seq += 1
            elif ct == "artifact_committed":
                art = p.get("artifact") if isinstance(p.get("artifact"), dict) else {}
                if str(art.get("kind") or "") in {"compiled_utility_ir", "ir"}:
                    ir_updated_seq += 1
            elif ct.startswith("subagent_"):
                rid = str(p.get("request_id") or ev_id)
                node = subagents.setdefault(
                    rid,
                    {
                        "request_id": rid,
                        "agent_id": p.get("agent_id") or "",
                        "role": str(p.get("role") or "subagent"),
                        "task": str(p.get("task") or p.get("objective") or ""),
                        "status": "queued",
                        "started_at": ts,
                        "finished_at": None,
                        "summary": "",
                        "error": None,
                        "artifacts": [],
                    },
                )
                status_str = ct.replace("subagent_", "")
                node["status"] = status_str
                if p.get("role"):
                    node["role"] = str(p["role"])
                if p.get("summary"):
                    node["summary"] = str(p["summary"])[:400]
                if p.get("error"):
                    node["error"] = p["error"] if isinstance(p["error"], str) else str(p["error"].get("message") or p["error"])
                if status_str in {"completed", "failed", "cancelled"}:
                    node["finished_at"] = ts
                if node not in t["subagents"]:
                    t["subagents"].append(node)

    # 汇总置顶待办槽（待审批 + 待回答 + 锁冲突 + 回滚 + 阻塞错误，永不被刷走）
    pinned_actions: list[dict[str, Any]] = []
    for ap in approvals or []:
        if not isinstance(ap, dict) or ap.get("status") not in {None, "pending"}:
            continue
        pinned_actions.append(
            {
                "id": ap.get("id") or ap.get("approval_id") or "approval",
                "kind": "approval",
                "title": f"待人工审批 · {ap.get('operation') or ap.get('tool') or '高危操作'}",
                "detail": ap.get("reason") or ap.get("summary") or "执行宿主写入或敏感变更前需人工确认",
                "dry_run_manifest": {
                    "target": ap.get("target") or (municipal_state or {}).get("delivery", {}).get("host"),
                    "candidate_sha256": (municipal_state or {}).get("candidate_sha256"),
                    "revision": (municipal_state or {}).get("revision"),
                    "params": ap.get("params") or {},
                },
                "raw": ap,
            }
        )
    for q in questions or []:
        if not isinstance(q, dict) or q.get("status") not in {None, "pending"}:
            continue
        pinned_actions.append(
            {
                "id": q.get("id") or q.get("question_id") or "question",
                "kind": "question",
                "title": "待人工补充工程条件",
                "detail": q.get("question") or q.get("prompt") or "",
                "raw": q,
            }
        )
    if isinstance(municipal_state, dict):
        for lock_item in municipal_state.get("pending_lock_resolutions") or []:
            if isinstance(lock_item, dict):
                pinned_actions.append(
                    {
                        "id": f"lock-{lock_item.get('path')}",
                        "kind": "lock_reconfirm",
                        "title": (
                            f"需求变更锁冲突 · {lock_item.get('path')}"
                            if lock_item.get("status") == "conflict_requires_human"
                            else f"旧锁待一键续认 · {lock_item.get('path')}"
                        ),
                        "detail": lock_item.get("reason") or "",
                        "raw": lock_item,
                    }
                )
    pinned_actions.extend(pinned_rollbacks[-3:])
    pinned_actions.extend(pinned_errors[-3:])
    normalized_read_errors = [dict(err) for err in (read_errors or []) if isinstance(err, dict)]
    for idx_err, r_err in enumerate(normalized_read_errors):
        pinned_actions.append(
            {
                "id": f"read-error-{idx_err}-{r_err.get('source', 'projection')}",
                "kind": "error",
                "title": f"状态读取失败 · {r_err.get('source', 'unknown')}（UNKNOWN）",
                "detail": str(r_err.get("error") or "未知读取异常"),
                "raw": r_err,
            }
        )

    validation = (municipal_state or {}).get("validation") if isinstance(municipal_state, dict) else {}
    blocking = blocking_issue_identities(validation) if isinstance(validation, dict) and validation else {}
    gate_rail = build_gate_status_rail(municipal_state, gate_receipts)
    interceptions = summarize_gate_interceptions(gate_receipts)

    status = "idle"
    blocking_reason: str | None = None
    if normalized_read_errors:
        status = "unknown"
        blocking_reason = f"存在 {len(normalized_read_errors)} 项状态源读取失败，请勿当作空闲或成功态"
    elif isinstance(active_run, dict):
        status = str(active_run.get("status") or ("running" if active_run.get("active") else "idle"))
        if active_run.get("error"):
            blocking_reason = str(active_run["error"])
    if not blocking_reason and blocking:
        blocking_reason = f"存在 {len(blocking)} 项未解决阻断违规（含 FAIL/UNKNOWN）"
    if not blocking_reason and pinned_actions:
        blocking_reason = str(pinned_actions[0].get("title") or "")

    stage = "unknown" if normalized_read_errors else "idle"
    if not normalized_read_errors and isinstance(municipal_state, dict):
        delivery = municipal_state.get("delivery") or {}
        if delivery.get("status") in {"completed", "partial"}:
            stage = "delivered"
        elif municipal_state.get("confirmation"):
            stage = "confirmed"
        elif (validation or {}).get("executable"):
            stage = "ready_for_confirm"
        elif municipal_state.get("candidate"):
            stage = "refining"

    elapsed_ms = 0
    if first_ts and last_ts:
        try:
            t0 = datetime.fromisoformat(first_ts.replace("Z", "+00:00"))
            t1 = datetime.fromisoformat(last_ts.replace("Z", "+00:00"))
            elapsed_ms = max(0, int((t1 - t0).total_seconds() * 1000))
        except Exception:
            elapsed_ms = 0

    return {
        "projection_version": PROJECTION_VERSION,
        "session_id": session_id,
        "run_id": (active_run or {}).get("run_id"),
        "engine": (active_run or {}).get("engine") or "model",
        "status": status,
        "goal": goal or str((municipal_state or {}).get("requirement_brief") or (active_run or {}).get("brief") or ""),
        "stage": stage,
        "active_action": active_action,
        "elapsed_ms": elapsed_ms,
        "blocking_reason": blocking_reason,
        "budget": {
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
        },
        "gate_rail": gate_rail,
        "gate_receipts": gate_receipts[-50:],
        "gate_interceptions": interceptions,
        "pinned_actions": pinned_actions,
        "turns": turns,
        "subagent_tree": list(subagents.values()),
        "candidate_summary": {
            "revision": (municipal_state or {}).get("revision"),
            "requirement_revision": (municipal_state or {}).get("requirement_revision"),
            "candidate_sha256": (municipal_state or {}).get("candidate_sha256"),
            "executable": bool((validation or {}).get("executable", False)),
            "blocking_count": len(blocking),
            "locks_count": len((municipal_state or {}).get("locks") or []) if isinstance(municipal_state, dict) else 0,
            "degradation_rollback": bool((municipal_state or {}).get("degradation_rollback", False)),
            "diffs": _candidate_diff_from_history(municipal_state),
            "viewpoints": _extract_viewpoints(municipal_state, nbv_resolver=nbv_resolver),
        },
        "degraded": bool(normalized_read_errors),
        "read_errors": normalized_read_errors,
        "ir_updated_seq": ir_updated_seq,
        "last_event_id": last_event_id,
        "event_count": len(events or []),
        "projected_at": datetime.now(timezone.utc).isoformat(),
    }
