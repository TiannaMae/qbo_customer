"""SQLite persistence layer.

Tables:
  - master_templates: uploaded master COA templates
  - sync_history: summary record of each sync run
  - snapshots: full COA + balances captured before any write

Note: OAuth tokens are managed by the QBO Authorization Hub, not this app.
"""
import sqlite3
import json
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator
from datetime import datetime
import uuid

DB_PATH = Path(__file__).resolve().parent.parent / "coa_sync.db"


SCHEMA = """
CREATE TABLE IF NOT EXISTS master_templates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    accounts_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    is_active INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS snapshots (
    id TEXT PRIMARY KEY,
    realm_id TEXT NOT NULL,
    label TEXT,
    accounts_json TEXT NOT NULL,
    account_count INTEGER NOT NULL,
    mode TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sync_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    realm_id TEXT NOT NULL,
    template_id INTEGER,
    snapshot_id TEXT,
    mode TEXT,
    summary_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_snapshots_realm ON snapshots(realm_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_history_realm ON sync_history(realm_id, created_at DESC);
"""


@contextmanager
def db() -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with db() as conn:
        conn.executescript(SCHEMA)


# --- Templates -------------------------------------------------------------

def save_template(name: str, accounts: list[dict]) -> int:
    with db() as conn:
        conn.execute("UPDATE master_templates SET is_active = 0")
        cur = conn.execute(
            "INSERT INTO master_templates (name, accounts_json, is_active) VALUES (?, ?, 1)",
            (name, json.dumps(accounts)),
        )
        return cur.lastrowid


def get_active_template() -> dict | None:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM master_templates WHERE is_active = 1 ORDER BY id DESC LIMIT 1"
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "name": row["name"],
            "accounts": json.loads(row["accounts_json"]),
            "created_at": row["created_at"],
        }


def list_templates() -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            "SELECT id, name, created_at, is_active FROM master_templates ORDER BY id DESC"
        ).fetchall()
        return [dict(r) for r in rows]


# --- Snapshots -------------------------------------------------------------

def create_snapshot(realm_id: str, accounts: list[dict], label: str | None = None, mode: str | None = None) -> str:
    snapshot_id = str(uuid.uuid4())
    label = label or f"Snapshot {datetime.utcnow().isoformat(timespec='seconds')}"
    with db() as conn:
        conn.execute(
            """INSERT INTO snapshots (id, realm_id, label, accounts_json, account_count, mode)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (snapshot_id, realm_id, label, json.dumps(accounts), len(accounts), mode),
        )
    return snapshot_id


def list_snapshots(realm_id: str, limit: int = 50) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """SELECT id, label, account_count, mode, created_at
               FROM snapshots WHERE realm_id = ? ORDER BY created_at DESC LIMIT ?""",
            (realm_id, limit),
        ).fetchall()
        return [dict(r) for r in rows]


def get_snapshot(realm_id: str, snapshot_id: str) -> dict | None:
    with db() as conn:
        row = conn.execute(
            "SELECT * FROM snapshots WHERE id = ? AND realm_id = ?",
            (snapshot_id, realm_id),
        ).fetchone()
        if not row:
            return None
        return {
            "id": row["id"],
            "label": row["label"],
            "account_count": row["account_count"],
            "mode": row["mode"],
            "created_at": row["created_at"],
            "accounts": json.loads(row["accounts_json"]),
        }


# --- Sync history ---------------------------------------------------------

def save_sync_run(realm_id: str, mode: str, snapshot_id: str | None, summary: dict, template_id: int | None = None) -> int:
    with db() as conn:
        cur = conn.execute(
            """INSERT INTO sync_history (realm_id, template_id, snapshot_id, mode, summary_json)
               VALUES (?, ?, ?, ?, ?)""",
            (realm_id, template_id, snapshot_id, mode, json.dumps(summary)),
        )
        return cur.lastrowid


def list_sync_history(realm_id: str, limit: int = 30) -> list[dict]:
    with db() as conn:
        rows = conn.execute(
            """SELECT id, mode, snapshot_id, summary_json, created_at
               FROM sync_history WHERE realm_id = ? ORDER BY created_at DESC LIMIT ?""",
            (realm_id, limit),
        ).fetchall()
        return [{
            "id": r["id"], "mode": r["mode"], "snapshot_id": r["snapshot_id"],
            "summary": json.loads(r["summary_json"]), "created_at": r["created_at"],
        } for r in rows]
