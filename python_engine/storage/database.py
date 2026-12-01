"""SQLite 저장소. 메타데이터와 파일 경로만 저장하고 미디어는 파일 시스템에 둔다."""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE IF NOT EXISTS projects (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    description TEXT DEFAULT '',
    folder TEXT NOT NULL,
    aspect_ratio TEXT DEFAULT '16:9',
    status TEXT DEFAULT 'active',          -- active | archived
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS scripts (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    version INTEGER NOT NULL,
    raw_text TEXT NOT NULL,
    analysis_json TEXT,
    approved INTEGER DEFAULT 0,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS characters (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    code TEXT NOT NULL,                     -- CHAR_001
    name TEXT NOT NULL,
    age TEXT DEFAULT '', gender TEXT DEFAULT '',
    face TEXT DEFAULT '', hair TEXT DEFAULT '', outfit TEXT DEFAULT '',
    body TEXT DEFAULT '', personality TEXT DEFAULT '', extra TEXT DEFAULT '',
    fixed_prompt TEXT DEFAULT '',
    reference_path TEXT,
    approved INTEGER DEFAULT 0,
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS character_assets (
    id TEXT PRIMARY KEY,
    character_id TEXT NOT NULL REFERENCES characters(id) ON DELETE CASCADE,
    path TEXT NOT NULL,
    kind TEXT DEFAULT 'reference',
    size INTEGER, sha256 TEXT,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS scenes (
    id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    scene_number INTEGER NOT NULL,
    folder TEXT NOT NULL,                   -- 생성 시 고정되는 폴더명 (scene_001)
    title TEXT DEFAULT '',
    location TEXT DEFAULT '',
    time_of_day TEXT DEFAULT '',
    summary TEXT DEFAULT '',
    source_text TEXT DEFAULT '',
    duration REAL DEFAULT 0,
    characters_json TEXT DEFAULT '[]',
    status TEXT DEFAULT 'draft',            -- draft | approved
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS shots (
    id TEXT PRIMARY KEY,
    scene_id TEXT NOT NULL REFERENCES scenes(id) ON DELETE CASCADE,
    project_id TEXT NOT NULL REFERENCES projects(id) ON DELETE CASCADE,
    shot_number INTEGER NOT NULL,
    duration REAL DEFAULT 5,
    camera TEXT DEFAULT '',
    composition TEXT DEFAULT '',
    lighting TEXT DEFAULT '',
    action TEXT DEFAULT '',
    dialogue TEXT DEFAULT '',
    characters_json TEXT DEFAULT '[]',
    image_prompt TEXT DEFAULT '',
    video_prompt TEXT DEFAULT '',
    negative_prompt TEXT DEFAULT '',
    reference_image TEXT,
    image_path TEXT,
    video_path TEXT,
    image_approved INTEGER DEFAULT 0,
    video_approved INTEGER DEFAULT 0,
    status TEXT DEFAULT 'pending',
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS prompts (
    id TEXT PRIMARY KEY,
    shot_id TEXT NOT NULL REFERENCES shots(id) ON DELETE CASCADE,
    kind TEXT NOT NULL,                     -- image | video
    version INTEGER NOT NULL,
    source TEXT DEFAULT 'manual',           -- base | director | optimized | manual
    body TEXT NOT NULL,
    negative TEXT DEFAULT '',
    approved INTEGER DEFAULT 0,
    note TEXT DEFAULT '',
    rating INTEGER,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS providers (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,                     -- mock | dreamina_cli | openai_compat
    name TEXT NOT NULL,
    capabilities TEXT DEFAULT 'image,video',
    config_json TEXT DEFAULT '{}',
    secret_ref TEXT,                        -- 자격 증명 저장소 키 (값 자체는 저장하지 않음)
    enabled INTEGER DEFAULT 1,
    created_at TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS generations (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    shot_id TEXT REFERENCES shots(id) ON DELETE SET NULL,
    kind TEXT NOT NULL,                     -- image | video | export
    provider_id TEXT,
    provider_kind TEXT,
    model TEXT,
    prompt TEXT,
    prompt_id TEXT,
    options_json TEXT DEFAULT '{}',
    external_job_id TEXT,
    result_paths_json TEXT DEFAULT '[]',
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS tasks (
    id TEXT PRIMARY KEY,
    generation_id TEXT REFERENCES generations(id) ON DELETE CASCADE,
    project_id TEXT,
    shot_id TEXT,
    idem_key TEXT UNIQUE,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,                   -- queued|submitted|processing|completed|failed|cancelled
    phase TEXT DEFAULT '',                  -- submitting 등 세부 단계
    progress REAL DEFAULT 0,
    attempts INTEGER DEFAULT 0,
    max_attempts INTEGER DEFAULT 3,
    error TEXT, error_kind TEXT,
    next_run_at TEXT,
    created_at TEXT, updated_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_tasks_status ON tasks(status);

CREATE TABLE IF NOT EXISTS media_assets (
    id TEXT PRIMARY KEY,
    project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
    shot_id TEXT REFERENCES shots(id) ON DELETE SET NULL,
    generation_id TEXT,
    kind TEXT NOT NULL,                     -- image | video | audio | subtitle | export
    path TEXT NOT NULL,
    mime TEXT, size INTEGER, sha256 TEXT,
    version INTEGER,
    created_at TEXT
);

CREATE TABLE IF NOT EXISTS generation_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    task_id TEXT,
    level TEXT DEFAULT 'info',
    message TEXT,
    created_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_logs_task ON generation_logs(task_id);
"""

JSON_FIELDS = {"analysis_json", "characters_json", "config_json", "options_json", "result_paths_json"}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


class Database:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self.conn = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA)
        self.conn.execute("INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)", (str(SCHEMA_VERSION),))

    # ---- 기본 헬퍼 ---------------------------------------------------------
    @staticmethod
    def _to_dict(row: sqlite3.Row | None) -> dict | None:
        if row is None:
            return None
        d = dict(row)
        for k in list(d.keys()):
            if k in JSON_FIELDS and isinstance(d[k], str):
                try:
                    d[k.removesuffix("_json")] = json.loads(d[k])
                except json.JSONDecodeError:
                    d[k.removesuffix("_json")] = None
                del d[k]
        return d

    def execute(self, sql: str, params: Iterable[Any] = ()) -> sqlite3.Cursor:
        with self._lock:
            return self.conn.execute(sql, tuple(params))

    def one(self, sql: str, params: Iterable[Any] = ()) -> dict | None:
        with self._lock:
            return self._to_dict(self.conn.execute(sql, tuple(params)).fetchone())

    def all(self, sql: str, params: Iterable[Any] = ()) -> list[dict]:
        with self._lock:
            return [self._to_dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def scalar(self, sql: str, params: Iterable[Any] = ()) -> Any:
        with self._lock:
            row = self.conn.execute(sql, tuple(params)).fetchone()
            return row[0] if row else None

    @staticmethod
    def _encode(data: dict) -> dict:
        out = {}
        for k, v in data.items():
            if k + "_json" in JSON_FIELDS:
                out[k + "_json"] = json.dumps(v, ensure_ascii=False)
            elif isinstance(v, bool):
                out[k] = int(v)
            else:
                out[k] = v
        return out

    def insert(self, table: str, data: dict) -> dict:
        data = self._encode(data)
        cols = ", ".join(data.keys())
        qs = ", ".join("?" for _ in data)
        self.execute(f"INSERT INTO {table} ({cols}) VALUES ({qs})", data.values())
        return data

    def update(self, table: str, row_id: Any, data: dict, key: str = "id") -> None:
        if not data:
            return
        data = self._encode(data)
        sets = ", ".join(f"{k} = ?" for k in data)
        self.execute(f"UPDATE {table} SET {sets} WHERE {key} = ?", [*data.values(), row_id])

    def transaction(self):
        db = self

        class _Tx:
            def __enter__(self):
                db._lock.acquire()
                db.conn.execute("BEGIN")
                return db

            def __exit__(self, exc_type, *_):
                try:
                    db.conn.execute("ROLLBACK" if exc_type else "COMMIT")
                finally:
                    db._lock.release()
                return False

        return _Tx()

    # ---- 설정 --------------------------------------------------------------
    def get_setting(self, key: str, default: Any = None) -> Any:
        v = self.scalar("SELECT value FROM settings WHERE key = ?", (key,))
        if v is None:
            return default
        try:
            return json.loads(v)
        except json.JSONDecodeError:
            return v

    def set_setting(self, key: str, value: Any) -> None:
        self.execute("INSERT INTO settings(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                     (key, json.dumps(value, ensure_ascii=False)))

    def log(self, task_id: str | None, message: str, level: str = "info") -> None:
        self.execute("INSERT INTO generation_logs(task_id, level, message, created_at) VALUES(?,?,?,?)",
                     (task_id, level, message, now()))


_db: Database | None = None


def init_db(path: Path) -> Database:
    global _db
    _db = Database(path)
    return _db


def db() -> Database:
    assert _db is not None, "DB가 초기화되지 않았습니다"
    return _db
