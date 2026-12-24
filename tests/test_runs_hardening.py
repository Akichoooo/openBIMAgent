"""Step 5 回归测试：brief 透传、PipelineResult 诚实状态、/stop cancel_event 并发锁与归档打通。"""
from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

from openbimagent.assembly.pipeline import PipelineResult, run_pipeline
from openbimagent.server import runs as runs_mod
from openbimagent.server.approvals import make_web_approval_fn
from openbimagent.server.fastapi_app import AppSettings, create_app


@pytest.fixture
def isolated_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    ws = tmp_path / "ws"
    ws.mkdir()
    for key, name in {
        "SESSIONS_DIR": "sessions",
        "WORKSPACES_FILE": "workspaces.json",
        "PENDING_APPROVALS": "pending.json",
        "ARCHIVE_DIR": "archive",
        "SKILLS_ROOT": "skills",
        "AUDIT_LOG": "audit.jsonl",
        "LLM_BASELINE": "baseline.toml",
        "CUSTOM_PROVIDERS": "providers.json",
    }.items():
        monkeypatch.setenv("OPENBIMAGENT_" + key, str(ws / name))
    monkeypatch.setenv("OPENBIMAGENT_RUN_LLM", "0")
    with runs_mod._run_lock:
        runs_mod._runs.clear()
        runs_mod._run_cancel_events.clear()
    yield ws
    with runs_mod._run_lock:
        runs_mod._runs.clear()
        runs_mod._run_cancel_events.clear()


@pytest.fixture
def client(isolated_env: Path) -> TestClient:
    app = create_app(AppSettings(token="tok", workspace_roots=(isolated_env.parent,)))
    c = TestClient(
        app,
        base_url="http://localhost",
        headers={"Authorization": "Bearer tok", "X-Request-ID": "step5-test"},
    )
    ws_resp = c.post("/api/v1/workspaces", json={"path": str(isolated_env)})
    assert ws_resp.status_code == 200
    return c


def test_execute_run_forwards_brief_and_reports_failed_pipeline_truthfully(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    captured: dict[str, Any] = {}
    offline_calls: list[Path] = []

    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        captured.update(kwargs)
        return PipelineResult(
            ok=False,
            error="domain_gate blocked: unknown cover depth",
            domain_gate=SimpleNamespace(ok=False, rework_instruction="补充覆土深度"),
        )

    monkeypatch.setattr("openbimagent.assembly.pipeline.run_pipeline", fake_pipeline)
    monkeypatch.setattr(runs_mod, "_deliver_offline_ifc", lambda out_dir, store: offline_calls.append(out_dir))

    resp = client.post(
        "/api/v1/runs",
        json={"brief": "新建DN400雨水管段并校核净距", "playbook": "municipal_utility", "engine": "offline"},
    )
    assert resp.status_code == 200
    sid = resp.json()["session_id"]

    for _ in range(100):
        data = client.get("/api/v1/runs/active").json()["runs"]
        mine = next((r for r in data if r["session_id"] == sid), None)
        if mine and not mine["active"]:
            break
        time.sleep(0.02)

    assert captured["brief"] == "新建DN400雨水管段并校核净距"
    assert isinstance(captured["cancel_event"], threading.Event)
    assert mine is not None
    assert mine["status"] == "failed"
    assert "domain_gate blocked" in (mine["error"] or "")
    assert mine["pipeline_ok"] is False
    assert offline_calls == []


def test_execute_run_marks_offline_host_escalation_as_partial(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    def fake_pipeline(**kwargs: Any) -> PipelineResult:
        return PipelineResult(
            ok=False,
            error=None,
            domain_gate=SimpleNamespace(ok=True),
            delivery=SimpleNamespace(ok=True, missing=()),
            plan_run=SimpleNamespace(ok=False, escalated=("blender", "vectorworks")),
        )

    monkeypatch.setattr("openbimagent.assembly.pipeline.run_pipeline", fake_pipeline)
    monkeypatch.setattr(
        runs_mod,
        "_deliver_offline_ifc",
        lambda out_dir, store: {"status": "ok", "validation_status": "pass"},
    )

    resp = client.post("/api/v1/runs", json={"brief": "离线市政校验", "playbook": "municipal_utility", "engine": "offline"})
    assert resp.status_code == 200
    sid = resp.json()["session_id"]

    for _ in range(100):
        data = client.get("/api/v1/runs/active").json()["runs"]
        mine = next((r for r in data if r["session_id"] == sid), None)
        if mine and not mine["active"]:
            break
        time.sleep(0.02)

    assert mine is not None
    assert mine["status"] == "partial"
    assert mine["pipeline_ok"] is False
    assert mine["offline_only"] is True
    assert mine["host_escalated"] == ["blender", "vectorworks"]
    assert mine["ifc_delivery"] == {"status": "ok", "validation_status": "pass"}


def test_stop_run_signals_cancel_event_and_aborts_blocked_pipeline(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    entered = threading.Event()
    observed_cancel: dict[str, threading.Event | None] = {"ev": None}

    def slow_pipeline(**kwargs: Any) -> PipelineResult:
        ev = kwargs.get("cancel_event")
        observed_cancel["ev"] = ev
        entered.set()
        assert ev is not None
        ev.wait(timeout=5.0)
        return PipelineResult(ok=False, interrupted=True, error="cancelled")

    monkeypatch.setattr("openbimagent.assembly.pipeline.run_pipeline", slow_pipeline)
    resp = client.post("/api/v1/runs", json={"brief": "测试停机信号", "playbook": "municipal_utility", "engine": "offline"})
    assert resp.status_code == 200
    sid = resp.json()["session_id"]

    assert entered.wait(timeout=3.0)
    stop = client.post(f"/api/v1/runs/{sid}/stop")
    assert stop.status_code == 200
    assert stop.json()["cancel_signaled"] is True
    assert observed_cancel["ev"] is not None and observed_cancel["ev"].is_set()

    for _ in range(100):
        data = client.get("/api/v1/runs/active").json()["runs"]
        mine = next((r for r in data if r["session_id"] == sid), None)
        if mine and not mine["active"]:
            break
        time.sleep(0.02)

    assert mine is not None
    assert mine["status"] == "cancelled"
    assert mine["stop_requested"] is True
    assert mine["pipeline_ok"] is False


def test_run_pipeline_and_web_approval_respect_cancel_event(isolated_env: Path) -> None:
    cancel = threading.Event()
    cancel.set()

    approve = make_web_approval_fn("sess-cancel-1", isolated_env / "sessions", cancel_event=cancel)
    assert approve("deliver", {"artifacts_dir": str(isolated_env)}) is False

    playbook = Path(__file__).resolve().parents[1] / "domain_packs" / "municipal_utility" / "playbook.md"
    out_dir = isolated_env / "out_cancel"
    res = run_pipeline(
        playbook_path=playbook,
        out_dir=out_dir,
        sessions_dir=isolated_env / "sessions",
        session_id="sess-cancel-1",
        input_func=lambda _p="": "",
        cancel_event=cancel,
    )
    assert res.ok is False
    assert res.interrupted is True
    assert res.error == "cancelled"
    assert res.artifacts_dir == out_dir


def test_archive_municipal_session_reads_state_and_upserts_index(
    isolated_env: Path, tmp_path: Path
) -> None:
    sid = "sess-muni-archive-1"
    muni_dir = isolated_env / "sessions" / "municipal" / sid
    muni_dir.mkdir(parents=True, exist_ok=True)
    ifc_file = tmp_path / "export_out.ifc"
    ifc_file.write_text("ISO-10303-21;\nEND-ISO-10303-21;\n", encoding="utf-8")
    state = {
        "session_id": sid,
        "status": "exported",
        "brief": "市政工作流归档桥接验证",
        "selected_candidate": "c-1",
        "history": [],
        "delivery": {
            "receipt": {
                "ifc": {
                    "generation": {
                        "ifc_path": str(ifc_file),
                    }
                }
            }
        },
    }
    (muni_dir / "state.json").write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
    assert runs_mod._load_municipal_state(sid) is not None

    entry1 = runs_mod.archive_municipal_session(sid, brief="初次归档", out_dir=isolated_env / "empty_out")
    assert entry1 is not None
    assert any(f["name"] == "export_out.ifc" for f in entry1["files"])

    # 再次归档同 session_id 时应 upsert 而非产生重复索引项
    entry2 = runs_mod.archive_municipal_session(sid, brief="更新后归档", out_dir=isolated_env / "empty_out")
    assert entry2 is not None
    index_path = isolated_env / "archive" / "municipal_utility" / "index.json"
    entries = json.loads(index_path.read_text(encoding="utf-8"))
    matching = [e for e in entries if e["session_id"] == sid]
    assert len(matching) == 1
    assert matching[0]["brief"] == "更新后归档"
