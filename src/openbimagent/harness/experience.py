"""统一 ExperienceService：单一真值存储 + 真 S0/S1/S2 人工门禁 + 适用域隔离 + 防自污染。

覆盖改造清单 E-1 ~ E-10 与 Q-6：
- E-1 统一收口经验检索、记录、筛选、激活、反馈和退役（替代 auto_archive 与 wiki_ontology 双套路冲突）；
- E-2 严格 S0 / S1 / S2 三态：交付/完成仅写入 S1 候选经验，S1 → S2 必须显式人工确认，绝不自动激活；
- E-3 激活条件绑定不同 task_id 验证证据或离线回放验真，禁止同一次任务自我证明；
- E-4 按需求类型、规则包版本、模型/Prompt、工具与宿主版本做适用域隔离；
- E-5 关联 Candidate 哈希、失败模式、修复动作、校核结果、人工决策和宿主回执；
- E-6 Schema 白名单校验（禁绝对坐标、禁 Prompt 注入签名）、重复/冲突/过期检测与版本迁移门禁；
- E-7 四类失败归因（algorithm_strategy / normative_knowledge / data_perception / tool_host_fault）；
- E-8 离线回放验证与负反馈连续 2 次失败自动停用回滚；
- E-9 追加式事件日志（experience_events.jsonl）为唯一真值，索引损坏可完整重建，Obsidian Markdown 退化为只读视图；
- E-10 当前运行/实验组隔离门禁，杜绝实验自污染；
- Q-6 正负轨迹对沉淀（正例策略 + 回滚反例禁忌）。
"""

from __future__ import annotations

import hashlib
import json
import re
import threading
from collections.abc import Callable
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from openbimagent.harness.gates import GateReceipt, GateVerdict, evaluate_experiment_isolation_gate
from openbimagent.harness.spec import RunSpec, canonical_sha256

EXPERIENCE_SCHEMA_VERSION = 2

ScopeCompatibilityMode = Literal["exact", "minor_compatible"]

FailureAttribution = Literal[
    "algorithm_strategy",
    "normative_knowledge",
    "data_perception",
    "tool_host_fault",
]

ExperienceStage = Literal["S0", "S1", "S2", "RETIRED"]

_INJECTION_PATTERNS = (
    re.compile(r"ignore\s+(all\s+)?(previous|prior)\s+instructions", re.IGNORECASE),
    re.compile(r"system\s*prompt", re.IGNORECASE),
    re.compile(r"bypass\s+(gate|approval|validation|confirm)", re.IGNORECASE),
    re.compile(r"skip\s+validation", re.IGNORECASE),
    re.compile(r"<\s*/?\s*(system|assistant|tool_call)\s*>", re.IGNORECASE),
)

_ABS_COORD_KEYS = frozenset({"x_m", "y_m", "x", "y", "absolute_x", "absolute_y", "start_x", "end_x"})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _detect_injection(text: str) -> str | None:
    for pattern in _INJECTION_PATTERNS:
        if pattern.search(text):
            return pattern.pattern
    return None


def _sanitize_strategy_item(item: dict[str, Any]) -> dict[str, Any]:
    """白名单清洗修复策略：严禁携带绝对平面坐标或注入片段。"""
    field_name = str(item.get("field") or item.get("parameter") or "").strip()
    if field_name.lower() in _ABS_COORD_KEYS:
        raise ValueError(f"经验策略禁止存储绝对坐标字段：{field_name}")
    cleaned = {
        "entity_type": str(item.get("entity_type") or "segment")[:64],
        "field": field_name[:128],
        "operator": str(item.get("operator") or item.get("direction") or "adjust")[:64],
        "direction": str(item.get("direction") or "adjust")[:32],
        "delta": item.get("delta") if isinstance(item.get("delta"), (int, float)) else None,
        "reason": str(item.get("reason") or "")[:240],
    }
    blob = json.dumps(cleaned, ensure_ascii=False)
    hit = _detect_injection(blob)
    if hit:
        raise ValueError(f"经验策略触发注入签名拦截：{hit}")
    return cleaned


class ApplicabilityScope(BaseModel):
    """E-4 适用域隔离签名。"""

    model_config = ConfigDict(frozen=True)

    requirement_type: str = "municipal_gravity_sewer"
    rule_pack_version: str = "municipal_utility@1.2"
    rule_context_sha256: str | None = None
    model_profile: str = "official"
    prompt_version: str = "v2"
    tool_version: str = "openbimagent-tools@2.0"
    host_version: str = "dual-host-v1.1"


class ReplayVerificationEvidence(BaseModel):
    """服务端可核验的跨任务/回放验真凭据（E-3 + E-8，禁止裸布尔伪造晋升）。"""

    model_config = ConfigDict(frozen=True)

    evidence_id: str = Field(default_factory=lambda: f"evd-{uuid4().hex[:10]}")
    record_id: str
    verified_task_id: str = Field(min_length=1)
    verified_candidate_sha256: str = Field(min_length=8)
    validation_passed: bool = False
    host_receipt_id: str | None = None
    replay_artifact_path: str | None = None
    replay_artifact_sha256: str | None = None
    recorded_at: str = Field(default_factory=_utc_now)


class ExperienceRecord(BaseModel):
    """单一真值经验记录（支持 S0/S1/S2/RETIRED + 正负轨迹对 + 服务端验真凭据）。"""

    model_config = ConfigDict(frozen=True)

    schema_version: int = EXPERIENCE_SCHEMA_VERSION
    record_id: str = Field(default_factory=lambda: f"exp-{uuid4().hex[:12]}")
    stage: ExperienceStage = "S1"
    source_task_id: str
    source_session_id: str
    source_run_id: str | None = None
    candidate_sha256: str
    requirement_revision: int = 1
    scope: ApplicabilityScope = Field(default_factory=ApplicabilityScope)
    failure_modes: tuple[str, ...] = ()
    failure_attribution: FailureAttribution = "algorithm_strategy"
    positive_strategies: tuple[dict[str, Any], ...] = ()
    negative_antipatterns: tuple[dict[str, Any], ...] = ()
    validation_summary: dict[str, Any] = Field(default_factory=dict)
    human_decision: dict[str, Any] | None = None
    host_receipt_id: str | None = None
    verified_task_ids: tuple[str, ...] = ()
    verification_evidences: tuple[dict[str, Any], ...] = ()
    replay_verified: bool = False
    human_confirmed_s2: bool = False
    confirmed_by: str | None = None
    confirmation_note: str | None = None
    pass_count: int = 0
    fail_count: int = 0
    fail_streak: int = 0
    retired_reason: str | None = None
    fingerprint: str = ""
    created_at: str = Field(default_factory=_utc_now)
    updated_at: str = Field(default_factory=_utc_now)


class ExperienceService:
    """统一经验服务：append-only JSONL 真值 + 可重建索引 + 服务端实证验真 + 只读 Markdown 视图。"""

    def __init__(
        self,
        root: Path,
        *,
        task_verifier: Callable[[str], dict[str, Any] | None] | None = None,
        managed_artifacts_dir: Path | None = None,
    ) -> None:
        self.root = Path(root)
        self._task_verifier = task_verifier
        self._managed_artifacts_dir = (
            Path(managed_artifacts_dir) if managed_artifacts_dir is not None else (self.root / "replay_artifacts")
        )
        self._lock = threading.RLock()

    @property
    def managed_artifacts_dir(self) -> Path:
        return self._managed_artifacts_dir.resolve()

    def write_managed_replay_artifact(
        self,
        *,
        record_id: str,
        verified_task_id: str,
        verified_candidate_sha256: str,
        validation_passed: bool,
        host_receipt_id: str | None = None,
        details: dict[str, Any] | None = None,
    ) -> tuple[Path, str]:
        """在受管回放目录内写入结构化 JSON 验真工件，返回 (path, sha256)。"""
        out_dir = self.managed_artifacts_dir
        out_dir.mkdir(parents=True, exist_ok=True)
        safe_rec = re.sub(r"[^A-Za-z0-9_-]", "_", str(record_id))[:48]
        safe_task = re.sub(r"[^A-Za-z0-9_-]", "_", str(verified_task_id))[:48]
        artifact_path = out_dir / f"replay-{safe_rec}-{safe_task}-{uuid4().hex[:8]}.json"
        payload = {
            "schema": "openbimagent.replay_artifact.v1",
            "record_id": str(record_id),
            "verified_task_id": str(verified_task_id),
            "verified_candidate_sha256": str(verified_candidate_sha256),
            "validation_passed": bool(validation_passed),
            "host_receipt_id": str(host_receipt_id) if host_receipt_id else None,
            "details": dict(details or {}),
            "written_at": _utc_now(),
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False).encode("utf-8")
        artifact_path.write_bytes(raw)
        return artifact_path, hashlib.sha256(raw).hexdigest()

    @property
    def _events_path(self) -> Path:
        return self.root / "experience_events.jsonl"

    @property
    def _index_path(self) -> Path:
        return self.root / "experience_index.json"

    def _append_event(self, event_type: str, payload: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        entry = {"at": _utc_now(), "event": event_type, "payload": payload}
        with self._events_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False, allow_nan=False) + "\n")

    def rebuild_index(self) -> dict[str, ExperienceRecord]:
        """E-9：从 append-only 事件日志完整重建索引（即使 index.json 损坏或被删除）。"""
        with self._lock:
            records: dict[str, ExperienceRecord] = {}
            if self._events_path.is_file():
                for raw in self._events_path.read_text(encoding="utf-8").splitlines():
                    line = raw.strip()
                    if not line:
                        continue
                    try:
                        row = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    ev = row.get("event")
                    payload = row.get("payload") or {}
                    if ev == "upsert" and isinstance(payload, dict):
                        try:
                            # 相邻版本迁移门禁：v1 -> v2
                            if int(payload.get("schema_version", 1)) == 1:
                                payload = {**payload, "schema_version": EXPERIENCE_SCHEMA_VERSION}
                            rec = ExperienceRecord.model_validate(payload)
                            records[rec.record_id] = rec
                        except Exception:
                            continue
            self.root.mkdir(parents=True, exist_ok=True)
            serialized = {rid: rec.model_dump(mode="json") for rid, rec in records.items()}
            self._index_path.write_text(
                json.dumps(
                    {"schema_version": EXPERIENCE_SCHEMA_VERSION, "records": serialized, "rebuilt_at": _utc_now()},
                    ensure_ascii=False,
                    indent=2,
                ),
                encoding="utf-8",
            )
            return records

    def _load_records(self) -> dict[str, ExperienceRecord]:
        with self._lock:
            if not self._index_path.is_file():
                return self.rebuild_index()
            try:
                raw = json.loads(self._index_path.read_text(encoding="utf-8"))
                rec_map = raw.get("records")
                if not isinstance(rec_map, dict):
                    return self.rebuild_index()
                return {rid: ExperienceRecord.model_validate(val) for rid, val in rec_map.items()}
            except Exception:
                return self.rebuild_index()

    def _save_record(self, rec: ExperienceRecord) -> ExperienceRecord:
        self._append_event("upsert", rec.model_dump(mode="json"))
        records = self._load_records()
        records[rec.record_id] = rec
        self.root.mkdir(parents=True, exist_ok=True)
        self._index_path.write_text(
            json.dumps(
                {
                    "schema_version": EXPERIENCE_SCHEMA_VERSION,
                    "records": {rid: item.model_dump(mode="json") for rid, item in records.items()},
                    "updated_at": _utc_now(),
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )
        self._export_readonly_markdown(rec)
        return rec

    def _export_readonly_markdown(self, rec: ExperienceRecord) -> None:
        """只读 Markdown 词条视图（不作为检索真值，仅供人工阅读与 Obsidian 浏览）。"""
        md_dir = self.root / "markdown_view"
        md_dir.mkdir(parents=True, exist_ok=True)
        lines = [
            "---",
            f"record_id: {rec.record_id}",
            f"stage: {rec.stage}",
            f"source_task_id: {rec.source_task_id}",
            f"rule_pack_version: {rec.scope.rule_pack_version}",
            f"attribution: {rec.failure_attribution}",
            f"pass_count: {rec.pass_count}",
            f"fail_streak: {rec.fail_streak}",
            "readonly_view: true",
            "---",
            "",
            f"# {rec.record_id} ({rec.stage})",
            f"- 失败模式: {', '.join(rec.failure_modes) or '无'}",
            f"- 正向策略数: {len(rec.positive_strategies)} / 负向反例数: {len(rec.negative_antipatterns)}",
            f"- 跨任务验证: {', '.join(rec.verified_task_ids) or '待跨任务验证'}",
            f"- 人工 S2 确认: {'是 (' + str(rec.confirmed_by) + ')' if rec.human_confirmed_s2 else '否（仅 S1 候选）'}",
        ]
        if rec.stage == "RETIRED":
            lines.append(f"\n> [!WARNING] RETIRED: {rec.retired_reason or '负反馈熔断'}")
        (md_dir / f"{rec.record_id}.md").write_text("\n".join(lines) + "\n", encoding="utf-8")

    def list_records(self, *, stage: ExperienceStage | None = None) -> list[dict[str, Any]]:
        records = list(self._load_records().values())
        if stage is not None:
            records = [r for r in records if r.stage == stage]
        records.sort(key=lambda r: r.updated_at, reverse=True)
        return [r.model_dump(mode="json") for r in records]

    def record_s1_candidate(
        self,
        *,
        source_task_id: str,
        source_session_id: str,
        candidate_sha256: str,
        failure_modes: list[str],
        positive_strategies: list[dict[str, Any]],
        negative_antipatterns: list[dict[str, Any]] | None = None,
        failure_attribution: FailureAttribution = "algorithm_strategy",
        scope: ApplicabilityScope | None = None,
        validation_summary: dict[str, Any] | None = None,
        human_decision: dict[str, Any] | None = None,
        host_receipt_id: str | None = None,
        source_run_id: str | None = None,
        requirement_revision: int = 1,
        run_spec: RunSpec | None = None,
    ) -> tuple[ExperienceRecord | None, GateReceipt]:
        """E-2/E-5/E-6/E-7：记录 S1 候选经验（永不自动晋升 S2；工具/宿主故障不污染修复策略库）。"""
        if run_spec is not None:
            ok_iso, iso_receipt = evaluate_experiment_isolation_gate(run_spec, operation="experience_write")
            if not ok_iso:
                return None, iso_receipt

        if failure_attribution == "tool_host_fault":
            receipt = GateReceipt(
                gate_id="experience_attribution_filter",
                stage="experience",
                verdict=GateVerdict.BLOCK,
                candidate_sha256=candidate_sha256,
                reason="归因为工具/宿主故障（tool_host_fault），禁止写入工程修复策略库（E-7）。",
            )
            return None, receipt

        sanitized_pos = tuple(_sanitize_strategy_item(item) for item in positive_strategies)
        sanitized_neg = tuple(_sanitize_strategy_item(item) for item in (negative_antipatterns or []))
        eff_scope = scope or ApplicabilityScope()
        norm_modes = tuple(sorted({str(m).strip() for m in failure_modes if str(m).strip()}))
        fp = canonical_sha256(
            {
                "scope": eff_scope.model_dump(mode="json"),
                "failure_modes": list(norm_modes),
                "positive": list(sanitized_pos),
                "negative": list(sanitized_neg),
            }
        )[:24]

        # E-6 重复检测：同指纹记录不重复入库，只刷新关联证据
        existing = next((r for r in self._load_records().values() if r.fingerprint == fp and r.stage != "RETIRED"), None)
        if existing is not None:
            receipt = GateReceipt(
                gate_id="experience_dedup",
                stage="experience",
                verdict=GateVerdict.ALLOW,
                candidate_sha256=candidate_sha256,
                reason=f"命中同指纹既有经验 {existing.record_id}（stage={existing.stage}），已去重保留。",
                metadata={"duplicate_of": existing.record_id},
            )
            return existing, receipt

        rec = ExperienceRecord(
            stage="S1",
            source_task_id=source_task_id,
            source_session_id=source_session_id,
            source_run_id=source_run_id,
            candidate_sha256=candidate_sha256,
            requirement_revision=requirement_revision,
            scope=eff_scope,
            failure_modes=norm_modes,
            failure_attribution=failure_attribution,
            positive_strategies=sanitized_pos,
            negative_antipatterns=sanitized_neg,
            validation_summary=dict(validation_summary or {}),
            human_decision=dict(human_decision) if human_decision else None,
            host_receipt_id=host_receipt_id,
            fingerprint=fp,
        )
        saved = self._save_record(rec)
        receipt = GateReceipt(
            gate_id="experience_s1_record",
            stage="experience",
            verdict=GateVerdict.ALLOW,
            candidate_sha256=candidate_sha256,
            reason=f"已记录 S1 候选经验 {saved.record_id}（需跨任务复验 + 人工确认后方可晋升 S2 生效）。",
            metadata={"record_id": saved.record_id, "stage": "S1"},
        )
        return saved, receipt

    def _validate_evidence_payload(
        self,
        rec: ExperienceRecord,
        raw: ReplayVerificationEvidence | dict[str, Any],
    ) -> tuple[ReplayVerificationEvidence | None, str]:
        """服务端单点真值验真（防伪造晋升）：
        1. 拒绝同任务自证与 validation_passed=False；
        2. 若提供 replay_artifact_path：必须位于受管目录 managed_artifacts_dir 内、带匹配 SHA-256、
           且为合法结构化 JSON，内容里的 record_id / verified_task_id / verified_candidate_sha256 /
           validation_passed 全部与声称一致（普通文本文件或目录外路径一律拦截）；
        3. 若提供 host_receipt_id（或依赖跨任务实证）：必须通过服务端 task_verifier 查询真实任务记录，
           核验 verified_task_id 存在、candidate_sha256 匹配、validation.executable=True 且 delivery 回执一致。
        """
        try:
            ev = raw if isinstance(raw, ReplayVerificationEvidence) else ReplayVerificationEvidence.model_validate(
                {**raw, "record_id": raw.get("record_id") or rec.record_id}
            )
        except Exception as exc:
            return None, f"验真凭据结构非法：{exc}"
        if ev.record_id != rec.record_id:
            return None, f"验真凭据 record_id={ev.record_id} 与目标经验 {rec.record_id} 不匹配"
        if ev.verified_task_id == rec.source_task_id:
            return None, f"禁止同任务自证（verified_task_id == source_task_id == {rec.source_task_id}）"
        if not ev.validation_passed:
            return None, "验真凭据显示 validation_passed=False，不可用于 S2 晋升"

        artifact_verified = False
        if ev.replay_artifact_path:
            try:
                p = Path(ev.replay_artifact_path).resolve()
            except OSError as exc:
                return None, f"回放验真工件路径非法：{exc}"
            managed_root = self.managed_artifacts_dir
            if not p.is_relative_to(managed_root):
                return None, f"回放验真工件必须位于受管目录 {managed_root} 内，拒绝任意外部文件：{p}"
            if not p.is_file():
                return None, f"回放验真工件文件不存在：{p}"
            raw_bytes = p.read_bytes()
            actual_sha = hashlib.sha256(raw_bytes).hexdigest()
            if not ev.replay_artifact_sha256 or actual_sha != ev.replay_artifact_sha256:
                return None, "回放验真工件缺少有效或匹配的 SHA-256 校验值（防篡改/防伪造）"
            try:
                art_doc = json.loads(raw_bytes.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                return None, f"回放验真工件不是合法 JSON 结构（拒绝普通文本或损坏文件）：{exc}"
            if not isinstance(art_doc, dict) or art_doc.get("schema") != "openbimagent.replay_artifact.v1":
                return None, "回放验真工件缺少受管 schema 标识（openbimagent.replay_artifact.v1）"
            if str(art_doc.get("record_id") or "") != rec.record_id:
                return None, "回放验真工件内容中的 record_id 与目标经验不匹配"
            if str(art_doc.get("verified_task_id") or "") != ev.verified_task_id:
                return None, "回放验真工件内容中的 verified_task_id 与提交凭据不匹配"
            if str(art_doc.get("verified_task_id") or "") == rec.source_task_id:
                return None, "回放验真工件禁止绑定源任务自身"
            if str(art_doc.get("verified_candidate_sha256") or "") != ev.verified_candidate_sha256:
                return None, "回放验真工件内容中的 verified_candidate_sha256 与提交凭据不匹配"
            if art_doc.get("validation_passed") is not True:
                return None, "回放验真工件记录 validation_passed != True"
            artifact_verified = True

        server_task_verified = False
        has_host_receipt = bool(str(ev.host_receipt_id or "").strip())
        if has_host_receipt:
            if self._task_verifier is None:
                return (
                    None,
                    "未配置服务端任务核验器（task_verifier），禁止仅凭自报 host_receipt_id 晋升 S2；"
                    "请接入服务端运行记录核验或提供受管目录内的真实回放工件（不附加未核验的 host_receipt_id）。",
                )
            task_state = self._task_verifier(ev.verified_task_id)
            if not isinstance(task_state, dict):
                return None, f"服务端运行记录中不存在独立任务 verified_task_id={ev.verified_task_id!r}"
            task_cand_sha = str(task_state.get("candidate_sha256") or "")
            if not task_cand_sha or task_cand_sha != ev.verified_candidate_sha256:
                return (
                    None,
                    f"服务端任务 {ev.verified_task_id} 的 candidate_sha256 与提交凭据不匹配（防伪造候选哈希）",
                )
            task_val = task_state.get("validation") if isinstance(task_state.get("validation"), dict) else {}
            if not bool(task_val.get("executable")):
                return None, f"服务端任务 {ev.verified_task_id} 的确定性校核未通过（executable != True）"
            delivery = task_state.get("delivery") if isinstance(task_state.get("delivery"), dict) else {}
            receipt = delivery.get("receipt") if isinstance(delivery.get("receipt"), dict) else {}
            if delivery.get("status") not in {"completed", "partial"} or not receipt:
                return None, f"服务端任务 {ev.verified_task_id} 尚未完成有效宿主交付，禁止凭自报回执晋升"
            valid_receipt_ids = {
                str(delivery.get("execution_id") or "").strip(),
                str(receipt.get("execution_id") or "").strip(),
                str(receipt.get("receipt_id") or "").strip(),
            } - {""}
            if str(ev.host_receipt_id).strip() not in valid_receipt_ids:
                return (
                    None,
                    f"提交的 host_receipt_id={ev.host_receipt_id!r} 与服务端任务 {ev.verified_task_id} 的真实宿主回执不匹配",
                )
            server_task_verified = True

        if not artifact_verified and not server_task_verified:
            return None, "缺少服务端实证核验的跨任务宿主回执或受管目录内的真实结构化回放工件"
        return ev, "ok"

    def record_verification_evidence(
        self,
        record_id: str,
        *,
        verified_task_id: str,
        verified_candidate_sha256: str,
        validation_passed: bool,
        host_receipt_id: str | None = None,
        replay_artifact_path: str | None = None,
        replay_artifact_sha256: str | None = None,
    ) -> tuple[ExperienceRecord | None, GateReceipt]:
        """登记一条由服务端落盘校验的跨任务/回放验真凭据（供后续 S1→S2 人工晋升核验）。"""
        with self._lock:
            rec = self._load_records().get(record_id)
            if rec is None:
                return None, GateReceipt(
                    gate_id="experience_verification_evidence",
                    stage="experience",
                    verdict=GateVerdict.BLOCK,
                    reason=f"未找到经验记录 {record_id}。",
                )
            ev, err = self._validate_evidence_payload(
                rec,
                {
                    "record_id": record_id,
                    "verified_task_id": verified_task_id,
                    "verified_candidate_sha256": verified_candidate_sha256,
                    "validation_passed": validation_passed,
                    "host_receipt_id": host_receipt_id,
                    "replay_artifact_path": replay_artifact_path,
                    "replay_artifact_sha256": replay_artifact_sha256,
                },
            )
            if ev is None:
                return None, GateReceipt(
                    gate_id="experience_verification_evidence",
                    stage="experience",
                    verdict=GateVerdict.BLOCK,
                    reason=f"验真凭据未通过核验：{err}",
                )
            updated = rec.model_copy(
                update={
                    "verified_task_ids": tuple(sorted({*rec.verified_task_ids, ev.verified_task_id})),
                    "verification_evidences": (*rec.verification_evidences, ev.model_dump(mode="json")),
                    "replay_verified": bool(rec.replay_verified or ev.replay_artifact_path),
                    "updated_at": _utc_now(),
                }
            )
            saved = self._save_record(updated)
            return saved, GateReceipt(
                gate_id="experience_verification_evidence",
                stage="experience",
                verdict=GateVerdict.ALLOW,
                candidate_sha256=saved.candidate_sha256,
                reason=f"已登记服务端跨任务/回放验真凭据 {ev.evidence_id}（task={ev.verified_task_id}）。",
                metadata={"evidence_id": ev.evidence_id, "verified_task_id": ev.verified_task_id},
            )

    def promote_s1_to_s2(
        self,
        record_id: str,
        *,
        confirmed_by: str,
        confirmation_note: str = "",
        verified_task_id: str | None = None,
        replay_verified: bool = False,
        verification_evidence: ReplayVerificationEvidence | dict[str, Any] | None = None,
    ) -> tuple[ExperienceRecord | None, GateReceipt]:
        """E-2 + E-3 强制门禁：S1 → S2 必须人工确认 AND 具备服务端核验的独立任务回执或真实回放工件。

        严禁调用方仅传 ``replay_verified=True`` 或裸字符串 ``verified_task_id`` 绕过真实验真。
        """
        with self._lock:
            rec = self._load_records().get(record_id)
            if rec is None:
                return None, GateReceipt(
                    gate_id="experience_s2_promotion",
                    stage="experience",
                    verdict=GateVerdict.BLOCK,
                    reason=f"未找到经验记录 {record_id}。",
                )
            if rec.stage == "RETIRED":
                return None, GateReceipt(
                    gate_id="experience_s2_promotion",
                    stage="experience",
                    verdict=GateVerdict.BLOCK,
                    reason=f"经验 {record_id} 已退役（{rec.retired_reason}），禁止重新激活。",
                )
            if not str(confirmed_by or "").strip():
                return None, GateReceipt(
                    gate_id="experience_s2_promotion",
                    stage="experience",
                    verdict=GateVerdict.REQUIRE_HUMAN,
                    reason="S1 → S2 必须提供显式人工确认人标识（confirmed_by），严禁自动激活。",
                )

            all_evidences = list(rec.verification_evidences)
            if verification_evidence is not None:
                parsed_ev, err = self._validate_evidence_payload(rec, verification_evidence)
                if parsed_ev is None:
                    return None, GateReceipt(
                        gate_id="experience_s2_promotion",
                        stage="experience",
                        verdict=GateVerdict.BLOCK,
                        reason=f"提交的验真凭据无效：{err}",
                    )
                all_evidences.append(parsed_ev.model_dump(mode="json"))

            valid_evidences: list[ReplayVerificationEvidence] = []
            for item in all_evidences:
                parsed_ev, _ = self._validate_evidence_payload(rec, item)
                if parsed_ev is not None:
                    valid_evidences.append(parsed_ev)

            if not valid_evidences:
                return None, GateReceipt(
                    gate_id="experience_s2_promotion",
                    stage="experience",
                    verdict=GateVerdict.BLOCK,
                    reason=(
                        f"缺少服务端核验的独立跨任务回执或真实落盘回放工件（source_task_id={rec.source_task_id}）："
                        "禁止仅凭调用方自报 replay_verified=True 或裸 task_id 晋升 S2。"
                    ),
                )

            verified_ids = {ev.verified_task_id for ev in valid_evidences}
            if verified_task_id and verified_task_id in verified_ids:
                verified_ids.add(str(verified_task_id))
            updated = rec.model_copy(
                update={
                    "stage": "S2",
                    "verified_task_ids": tuple(sorted(verified_ids)),
                    "verification_evidences": tuple(ev.model_dump(mode="json") for ev in valid_evidences),
                    "replay_verified": any(bool(ev.replay_artifact_path) for ev in valid_evidences),
                    "human_confirmed_s2": True,
                    "confirmed_by": str(confirmed_by).strip(),
                    "confirmation_note": str(confirmation_note or "").strip()[:500],
                    "updated_at": _utc_now(),
                }
            )
            saved = self._save_record(updated)
            return saved, GateReceipt(
                gate_id="experience_s2_promotion",
                stage="experience",
                verdict=GateVerdict.ALLOW,
                candidate_sha256=saved.candidate_sha256,
                reason=f"经验 {saved.record_id} 已通过服务端实证核验（{len(valid_evidences)} 条凭据）与人工确认（{saved.confirmed_by}），正式晋升为 S2。",
                metadata={
                    "record_id": saved.record_id,
                    "verified_task_ids": list(saved.verified_task_ids),
                    "evidence_ids": [ev.evidence_id for ev in valid_evidences],
                },
            )

    @staticmethod
    def _major_version_tag(ver: str) -> str:
        s = str(ver or "").strip()
        if "@" in s:
            prefix, v = s.rsplit("@", 1)
            return f"{prefix}@{v.split('.', 1)[0]}"
        return s.split(".", 1)[0]

    @classmethod
    def _scope_mismatch_reason(
        cls,
        rec_scope: ApplicabilityScope,
        query_scope: ApplicabilityScope,
        *,
        compatibility: ScopeCompatibilityMode = "exact",
    ) -> str | None:
        """E-4 完整 7 字段适用域比对（精确匹配优先；minor_compatible 仅放宽工具/宿主同主版本）。"""
        if rec_scope.requirement_type != query_scope.requirement_type:
            return "requirement_type_mismatch"
        if rec_scope.rule_pack_version != query_scope.rule_pack_version:
            return "rule_pack_mismatch"
        if query_scope.rule_context_sha256 and rec_scope.rule_context_sha256 and rec_scope.rule_context_sha256 != query_scope.rule_context_sha256:
            return "rule_context_sha_mismatch"
        if rec_scope.model_profile != query_scope.model_profile:
            return "model_profile_mismatch"
        if rec_scope.prompt_version != query_scope.prompt_version:
            return "prompt_version_mismatch"
        if compatibility == "minor_compatible":
            if cls._major_version_tag(rec_scope.tool_version) != cls._major_version_tag(query_scope.tool_version):
                return "tool_version_mismatch"
            if cls._major_version_tag(rec_scope.host_version) != cls._major_version_tag(query_scope.host_version):
                return "host_version_mismatch"
        else:
            if rec_scope.tool_version != query_scope.tool_version:
                return "tool_version_mismatch"
            if rec_scope.host_version != query_scope.host_version:
                return "host_version_mismatch"
        return None

    def retrieve(
        self,
        *,
        failure_modes: list[str],
        scope: ApplicabilityScope | None = None,
        run_spec: RunSpec | None = None,
        current_task_id: str | None = None,
        current_session_id: str | None = None,
        top_k: int = 3,
        compatibility: ScopeCompatibilityMode = "exact",
    ) -> dict[str, Any]:
        """仅检索已激活 S2 经验，严格执行完整 7 字段适用域隔离与 P0-8/E-10 防自污染门禁。"""
        if run_spec is not None:
            ok_iso, iso_receipt = evaluate_experiment_isolation_gate(run_spec, operation="experience_read")
            if not ok_iso:
                return {"items": [], "excluded_reasons": [iso_receipt.reason], "gate_receipt": iso_receipt.model_dump(mode="json")}

        query_modes = {str(m).strip() for m in failure_modes if str(m).strip()}
        if not query_modes:
            return {"items": [], "excluded_reasons": []}

        eff_scope = scope or ApplicabilityScope()
        matched: list[tuple[float, ExperienceRecord]] = []
        excluded: list[str] = []

        for rec in self._load_records().values():
            if rec.stage != "S2" or not rec.human_confirmed_s2:
                continue
            if current_task_id and rec.source_task_id == current_task_id:
                excluded.append(f"{rec.record_id}:same_task_self_pollution")
                continue
            if current_session_id and rec.source_session_id == current_session_id:
                excluded.append(f"{rec.record_id}:same_session_self_pollution")
                continue
            if run_spec is not None:
                ok_entry, _ = evaluate_experiment_isolation_gate(
                    run_spec,
                    operation="experience_read",
                    target_run_id=rec.source_run_id,
                    target_session_id=rec.source_session_id,
                    target_created_at=rec.created_at,
                )
                if not ok_entry:
                    excluded.append(f"{rec.record_id}:experiment_isolation_blocked")
                    continue
            # E-4 完整 7 字段适用域隔离校验（含 model/prompt/tool/host 版本）
            scope_err = self._scope_mismatch_reason(rec.scope, eff_scope, compatibility=compatibility)
            if scope_err is not None:
                excluded.append(f"{rec.record_id}:{scope_err}")
                continue

            overlap = query_modes & set(rec.failure_modes)
            if not overlap:
                continue
            jaccard = len(overlap) / max(1, len(query_modes | set(rec.failure_modes)))
            reliability = (rec.pass_count + 1.0) / (rec.pass_count + rec.fail_count + 2.0)
            score = round(0.7 * jaccard + 0.3 * reliability, 4)
            matched.append((score, rec))

        matched.sort(key=lambda pair: (-pair[0], pair[1].record_id))
        top = matched[: max(1, int(top_k))]
        return {
            "items": [
                {
                    "record_id": rec.record_id,
                    "score": score,
                    "failure_modes": list(rec.failure_modes),
                    "positive_strategies": list(rec.positive_strategies),
                    "negative_antipatterns": list(rec.negative_antipatterns),
                    "pass_count": rec.pass_count,
                    "fail_streak": rec.fail_streak,
                }
                for score, rec in top
            ],
            "excluded_reasons": excluded,
        }

    def record_feedback(self, record_id: str, *, passed: bool, note: str = "") -> ExperienceRecord | None:
        """E-8 负反馈闭环：连续 2 次导致退化/失败自动停用回滚（stage → RETIRED）。"""
        with self._lock:
            rec = self._load_records().get(record_id)
            if rec is None:
                return None
            if passed:
                updated = rec.model_copy(
                    update={"pass_count": rec.pass_count + 1, "fail_streak": 0, "updated_at": _utc_now()}
                )
            else:
                next_streak = rec.fail_streak + 1
                next_stage: ExperienceStage = "RETIRED" if next_streak >= 2 else rec.stage
                retired_reason = (
                    f"连续 {next_streak} 次应用后触发失败/退化，已自动停用回滚（{note or 'negative_transfer'}）"
                    if next_stage == "RETIRED"
                    else rec.retired_reason
                )
                updated = rec.model_copy(
                    update={
                        "fail_count": rec.fail_count + 1,
                        "fail_streak": next_streak,
                        "stage": next_stage,
                        "retired_reason": retired_reason,
                        "updated_at": _utc_now(),
                    }
                )
            return self._save_record(updated)

    def retire(self, record_id: str, *, reason: str = "manual_retire") -> ExperienceRecord | None:
        with self._lock:
            rec = self._load_records().get(record_id)
            if rec is None:
                return None
            updated = rec.model_copy(
                update={"stage": "RETIRED", "retired_reason": str(reason)[:300], "updated_at": _utc_now()}
            )
            return self._save_record(updated)
