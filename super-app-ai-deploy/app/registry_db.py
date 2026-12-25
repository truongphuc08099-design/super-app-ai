import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Optional


class RegistryDB:
    """Super App metadata database (data/superapp.db).

    Stores ONLY Super App metadata:
    - Registered sub-apps (slug, display name, icon, APK metadata, mode)
    - ICM Architect build runs & checkpoint logs
    - Super App global settings (AI API config, etc.)

    NEVER stores sub-app business data; every sub-app owns apps/<slug>/03_database/app.db.
    """

    def __init__(self, db_path: Path):
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._init_schema()

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_schema(self) -> None:
        with self._lock, self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS apps (
                    slug TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    description TEXT DEFAULT '',
                    icon TEXT DEFAULT '🧩',
                    color TEXT DEFAULT '#6366f1',
                    version TEXT DEFAULT '1.0.0',
                    source_mode TEXT DEFAULT 'antigravity',
                    has_mobile INTEGER DEFAULT 1,
                    apk_ready INTEGER DEFAULT 0,
                    apk_size_bytes INTEGER DEFAULT 0,
                    apk_built_at TEXT DEFAULT '',
                    status TEXT DEFAULT 'ready',
                    last_error TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS icm_runs (
                    id TEXT PRIMARY KEY,
                    slug TEXT NOT NULL,
                    app_name TEXT DEFAULT '',
                    prompt TEXT NOT NULL,
                    action TEXT DEFAULT 'create',
                    engine TEXT DEFAULT 'api_icm',
                    status TEXT NOT NULL,
                    current_step TEXT DEFAULT '01_spec',
                    steps_json TEXT DEFAULT '[]',
                    error_message TEXT DEFAULT '',
                    created_at TEXT NOT NULL,
                    finished_at TEXT DEFAULT ''
                );

                CREATE TABLE IF NOT EXISTS settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );
                """
            )
            conn.commit()

    @staticmethod
    def _now_iso() -> str:
        return time.strftime("%Y-%m-%dT%H:%M:%S")

    # ---- Settings ----
    def get_setting(self, key: str, default: str = "") -> str:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
            return row["value"] if row else default

    def set_settings(self, items: dict[str, str]) -> None:
        with self._lock, self._connect() as conn:
            for k, v in items.items():
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                    (k, v),
                )
            conn.commit()

    def get_all_settings(self) -> dict[str, str]:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT key, value FROM settings").fetchall()
            return {r["key"]: r["value"] for r in rows}

    # ---- Sub-Apps Registry ----
    def upsert_app(
        self,
        *,
        slug: str,
        name: str,
        description: str = "",
        icon: str = "🧩",
        color: str = "#6366f1",
        version: str = "1.0.0",
        source_mode: str = "antigravity",
        has_mobile: bool = True,
        apk_ready: bool = False,
        apk_size_bytes: int = 0,
        apk_built_at: str = "",
        status: str = "ready",
        last_error: str = "",
    ) -> dict[str, Any]:
        now = self._now_iso()
        with self._lock, self._connect() as conn:
            existing = conn.execute("SELECT created_at FROM apps WHERE slug = ?", (slug,)).fetchone()
            created_at = existing["created_at"] if existing else now
            conn.execute(
                """
                INSERT INTO apps (
                    slug, name, description, icon, color, version, source_mode,
                    has_mobile, apk_ready, apk_size_bytes, apk_built_at,
                    status, last_error, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    name = excluded.name,
                    description = excluded.description,
                    icon = excluded.icon,
                    color = excluded.color,
                    version = excluded.version,
                    source_mode = excluded.source_mode,
                    has_mobile = excluded.has_mobile,
                    apk_ready = excluded.apk_ready,
                    apk_size_bytes = excluded.apk_size_bytes,
                    apk_built_at = excluded.apk_built_at,
                    status = excluded.status,
                    last_error = excluded.last_error,
                    updated_at = excluded.updated_at
                """,
                (
                    slug,
                    name,
                    description,
                    icon,
                    color,
                    version,
                    source_mode,
                    1 if has_mobile else 0,
                    1 if apk_ready else 0,
                    int(apk_size_bytes),
                    apk_built_at,
                    status,
                    last_error,
                    created_at,
                    now,
                ),
            )
            conn.commit()
        return self.get_app(slug) or {}

    def list_apps(self) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM apps ORDER BY updated_at DESC, name ASC"
            ).fetchall()
            return [self._row_to_app(r) for r in rows]

    def get_app(self, slug: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM apps WHERE slug = ?", (slug,)).fetchone()
            return self._row_to_app(row) if row else None

    def delete_app(self, slug: str) -> None:
        with self._lock, self._connect() as conn:
            conn.execute("DELETE FROM apps WHERE slug = ?", (slug,))
            conn.commit()

    def prune_missing_slugs(self, valid_slugs: set[str]) -> None:
        with self._lock, self._connect() as conn:
            rows = conn.execute("SELECT slug FROM apps").fetchall()
            for r in rows:
                if r["slug"] not in valid_slugs:
                    conn.execute("DELETE FROM apps WHERE slug = ?", (r["slug"],))
            conn.commit()

    @staticmethod
    def _row_to_app(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        d["has_mobile"] = bool(d.get("has_mobile"))
        d["apk_ready"] = bool(d.get("apk_ready"))
        return d

    # ---- ICM Runs ----
    def create_run(
        self,
        *,
        run_id: str,
        slug: str,
        app_name: str,
        prompt: str,
        action: str = "create",
        engine: str = "api_icm",
        steps: list[dict[str, Any]],
    ) -> dict[str, Any]:
        now = self._now_iso()
        with self._lock, self._connect() as conn:
            conn.execute(
                """
                INSERT INTO icm_runs (
                    id, slug, app_name, prompt, action, engine,
                    status, current_step, steps_json, error_message, created_at, finished_at
                ) VALUES (?, ?, ?, ?, ?, ?, 'running', '01_spec', ?, '', ?, '')
                """,
                (run_id, slug, app_name, prompt, action, engine, json.dumps(steps, ensure_ascii=False), now),
            )
            conn.commit()
        return self.get_run(run_id) or {}

    def update_run(
        self,
        run_id: str,
        *,
        status: Optional[str] = None,
        current_step: Optional[str] = None,
        steps: Optional[list[dict[str, Any]]] = None,
        error_message: Optional[str] = None,
        finished: bool = False,
    ) -> Optional[dict[str, Any]]:
        updates: list[str] = []
        params: list[Any] = []
        if status is not None:
            updates.append("status = ?")
            params.append(status)
        if current_step is not None:
            updates.append("current_step = ?")
            params.append(current_step)
        if steps is not None:
            updates.append("steps_json = ?")
            params.append(json.dumps(steps, ensure_ascii=False))
        if error_message is not None:
            updates.append("error_message = ?")
            params.append(error_message)
        if finished:
            updates.append("finished_at = ?")
            params.append(self._now_iso())
        if not updates:
            return self.get_run(run_id)
        params.append(run_id)
        with self._lock, self._connect() as conn:
            conn.execute(f"UPDATE icm_runs SET {', '.join(updates)} WHERE id = ?", params)
            conn.commit()
        return self.get_run(run_id)

    def get_run(self, run_id: str) -> Optional[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            row = conn.execute("SELECT * FROM icm_runs WHERE id = ?", (run_id,)).fetchone()
            return self._row_to_run(row) if row else None

    def list_runs(self, limit: int = 20) -> list[dict[str, Any]]:
        with self._lock, self._connect() as conn:
            rows = conn.execute(
                "SELECT * FROM icm_runs ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [self._row_to_run(r) for r in rows]

    @staticmethod
    def _row_to_run(row: sqlite3.Row) -> dict[str, Any]:
        d = dict(row)
        try:
            d["steps"] = json.loads(d.pop("steps_json", "[]"))
        except Exception:
            d["steps"] = []
        return d
