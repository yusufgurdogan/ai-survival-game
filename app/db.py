"""SQLite persistence: one row per game run, one row per event."""

from __future__ import annotations

import json
import sqlite3
import threading
from pathlib import Path
from typing import Any

_DB_LOCK = threading.Lock()
_DB_PATH = Path(__file__).resolve().parent.parent / "data" / "runs.db"


def _conn() -> sqlite3.Connection:
    _DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    c = sqlite3.connect(_DB_PATH, check_same_thread=False)
    c.row_factory = sqlite3.Row
    return c


def init() -> None:
    with _DB_LOCK, _conn() as c:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                started_ms INTEGER NOT NULL,
                ended_ms INTEGER,
                config_json TEXT NOT NULL,
                result_json TEXT
            );
            CREATE TABLE IF NOT EXISTS events (
                run_id TEXT NOT NULL,
                seq INTEGER NOT NULL,
                ts_ms INTEGER NOT NULL,
                type TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (run_id, seq)
            );
            CREATE INDEX IF NOT EXISTS idx_runs_started ON runs(started_ms DESC);
            """
        )


def insert_run(run_id: str, started_ms: int, config: dict[str, Any]) -> None:
    with _DB_LOCK, _conn() as c:
        c.execute(
            "INSERT INTO runs(run_id, started_ms, config_json) VALUES (?, ?, ?)",
            (run_id, started_ms, json.dumps(config)),
        )


def finalize_run(run_id: str, ended_ms: int, result: dict[str, Any]) -> None:
    with _DB_LOCK, _conn() as c:
        c.execute(
            "UPDATE runs SET ended_ms = ?, result_json = ? WHERE run_id = ?",
            (ended_ms, json.dumps(result), run_id),
        )


def insert_event(run_id: str, seq: int, ts_ms: int, type_: str, payload: dict[str, Any]) -> None:
    with _DB_LOCK, _conn() as c:
        c.execute(
            "INSERT INTO events(run_id, seq, ts_ms, type, payload_json) VALUES (?, ?, ?, ?, ?)",
            (run_id, seq, ts_ms, type_, json.dumps(payload, ensure_ascii=False)),
        )


def list_runs(limit: int = 50) -> list[dict[str, Any]]:
    with _DB_LOCK, _conn() as c:
        rows = c.execute(
            "SELECT run_id, started_ms, ended_ms, config_json, result_json FROM runs ORDER BY started_ms DESC LIMIT ?",
            (limit,),
        ).fetchall()
    out = []
    for r in rows:
        out.append(
            {
                "run_id": r["run_id"],
                "started_ms": r["started_ms"],
                "ended_ms": r["ended_ms"],
                "config": json.loads(r["config_json"]),
                "result": json.loads(r["result_json"]) if r["result_json"] else None,
            }
        )
    return out


def get_run(run_id: str) -> dict[str, Any] | None:
    with _DB_LOCK, _conn() as c:
        row = c.execute(
            "SELECT run_id, started_ms, ended_ms, config_json, result_json FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if not row:
            return None
        events = c.execute(
            "SELECT seq, ts_ms, type, payload_json FROM events WHERE run_id = ? ORDER BY seq ASC",
            (run_id,),
        ).fetchall()
    return {
        "run_id": row["run_id"],
        "started_ms": row["started_ms"],
        "ended_ms": row["ended_ms"],
        "config": json.loads(row["config_json"]),
        "result": json.loads(row["result_json"]) if row["result_json"] else None,
        "events": [
            {
                "seq": e["seq"],
                "ts_ms": e["ts_ms"],
                "type": e["type"],
                "payload": json.loads(e["payload_json"]),
            }
            for e in events
        ],
    }
