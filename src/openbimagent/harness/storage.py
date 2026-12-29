"""多态持久化存储协议（Repository / Checkpointer）与双后端实现（File JSON / SQLite）。

遵循里氏替换原则（LSP）与依赖倒置原则（DIP）：
- 业务模块面向 KeyValueRepository / EventLogRepository 编程，不绑定具体文件系统或数据库；
- 提供 FileJsonKeyValueRepository（默认单机人类可读）与 SqliteKeyValueRepository（高并发/事务安全），
  两者通过同一契约测试套件，可按配置无缝替换。
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Protocol, runtime_checkable
from uuid import uuid4


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


@runtime_checkable
class KeyValueRepository(Protocol):
    """按键读写的文档存储协议（支持工作台状态、检查点、配置快照）。"""

    def get(self, key: str) -> dict[str, Any] | None: ...

    def put(self, key: str, value: dict[str, Any]) -> dict[str, Any]: ...

    def delete(self, key: str) -> bool: ...

    def list_keys(self) -> list[str]: ...


@runtime_checkable
class EventLogRepository(Protocol):
    """追加式不可变事件日志协议（支持审计账本、Intent-Receipt、经验真值日志）。"""

    def append(self, stream_key: str, event: dict[str, Any]) -> None: ...

    def read_all(self, stream_key: str) -> list[dict[str, Any]]: ...


class FileJsonKeyValueRepository:
    """原子临时文件替换的 JSON 目录仓储（零外部依赖、人类可直接审阅）。"""

    def __init__(self, root: Path, *, filename: str = "state.json") -> None:
        self.root = Path(root)
        self.filename = filename
        self._lock = threading.RLock()

    def _entry_path(self, key: str) -> Path:
        safe = "".join(c for c in str(key) if c.isalnum() or c in "-_")
        if not safe:
            raise ValueError(f"非法存储键: {key!r}")
        return self.root / safe / self.filename

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock:
            path = self._entry_path(key)
            if not path.is_file():
                return None
            return json.loads(path.read_text(encoding="utf-8"))

    def put(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            path = self._entry_path(key)
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{uuid4().hex}.tmp")
            tmp.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
            tmp.replace(path)
            return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))

    def delete(self, key: str) -> bool:
        with self._lock:
            path = self._entry_path(key)
            if not path.is_file():
                return False
            path.unlink()
            return True

    def list_keys(self) -> list[str]:
        with self._lock:
            if not self.root.is_dir():
                return []
            return sorted(p.name for p in self.root.iterdir() if p.is_dir() and (p / self.filename).is_file())


class SqliteKeyValueRepository:
    """基于 SQLite WAL 的事务型文档仓储（与 FileJsonKeyValueRepository 完全多态可替换）。"""

    def __init__(self, db_path: Path, *, table: str = "kv_documents") -> None:
        self.db_path = Path(db_path)
        self.table = "".join(c for c in table if c.isalnum() or c == "_") or "kv_documents"
        self._lock = threading.RLock()
        self._ensure_schema()

    def _connect(self) -> sqlite3.Connection:
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=30.0)
        conn.execute("PRAGMA journal_mode=WAL")
        return conn

    def _ensure_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.execute(
                f"CREATE TABLE IF NOT EXISTS {self.table} ("
                "key TEXT PRIMARY KEY, payload TEXT NOT NULL, updated_at TEXT NOT NULL)"
            )

    def get(self, key: str) -> dict[str, Any] | None:
        with self._lock, self._connect() as conn:
            row = conn.execute(f"SELECT payload FROM {self.table} WHERE key = ?", (str(key),)).fetchone()
            return json.loads(row[0]) if row else None

    def put(self, key: str, value: dict[str, Any]) -> dict[str, Any]:
        serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)
        with self._lock, self._connect() as conn:
            conn.execute(
                f"INSERT INTO {self.table}(key, payload, updated_at) VALUES (?, ?, ?) "
                f"ON CONFLICT(key) DO UPDATE SET payload = excluded.payload, updated_at = excluded.updated_at",
                (str(key), serialized, _utc_now()),
            )
        return json.loads(serialized)

    def delete(self, key: str) -> bool:
        with self._lock, self._connect() as conn:
            cur = conn.execute(f"DELETE FROM {self.table} WHERE key = ?", (str(key),))
            return cur.rowcount > 0

    def list_keys(self) -> list[str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(f"SELECT key FROM {self.table} ORDER BY key ASC").fetchall()
            return [str(r[0]) for r in rows]


class FileJsonlEventLogRepository:
    """只增不改的 JSONL 事件日志仓储实现。"""

    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._lock = threading.RLock()

    def _stream_path(self, stream_key: str) -> Path:
        safe = "".join(c for c in str(stream_key) if c.isalnum() or c in "-_")
        if not safe:
            raise ValueError(f"非法事件流键: {stream_key!r}")
        return self.root / f"{safe}.jsonl"

    def append(self, stream_key: str, event: dict[str, Any]) -> None:
        with self._lock:
            path = self._stream_path(stream_key)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(event, ensure_ascii=False, allow_nan=False) + "\n")

    def read_all(self, stream_key: str) -> list[dict[str, Any]]:
        with self._lock:
            path = self._stream_path(stream_key)
            if not path.is_file():
                return []
            out: list[dict[str, Any]] = []
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    item = json.loads(line)
                    if isinstance(item, dict):
                        out.append(item)
                except json.JSONDecodeError:
                    continue
            return out


__all__ = [
    "EventLogRepository",
    "FileJsonKeyValueRepository",
    "FileJsonlEventLogRepository",
    "KeyValueRepository",
    "SqliteKeyValueRepository",
]
