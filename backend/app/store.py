from __future__ import annotations

import json
import os
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class GameStore:
    def __init__(self, database_url: str | None = None) -> None:
        self.database_url = database_url or os.getenv("DATABASE_URL", "sqlite:///./data/games.db")
        self.path = self._sqlite_path(self.database_url)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _sqlite_path(self, database_url: str) -> Path:
        if database_url.startswith("sqlite:///"):
            return Path(database_url.replace("sqlite:///", "", 1))
        return Path(database_url)

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def create_game(self, state: dict[str, Any]) -> dict[str, Any]:
        game_id = str(uuid.uuid4())
        now = utc_now()
        state = {**state, "id": game_id, "created_at": now, "updated_at": now}
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO games (id, state_json, created_at, updated_at) VALUES (?, ?, ?, ?)",
                (game_id, json.dumps(state, ensure_ascii=False), now, now),
            )
        return state

    def get_game(self, game_id: str) -> dict[str, Any] | None:
        with self._connect() as conn:
            row = conn.execute("SELECT state_json FROM games WHERE id = ?", (game_id,)).fetchone()
        if row is None:
            return None
        return json.loads(row["state_json"])

    def save_game(self, state: dict[str, Any]) -> dict[str, Any]:
        state = {**state, "updated_at": utc_now()}
        with self._connect() as conn:
            conn.execute(
                "UPDATE games SET state_json = ?, updated_at = ? WHERE id = ?",
                (json.dumps(state, ensure_ascii=False), state["updated_at"], state["id"]),
            )
        return state
