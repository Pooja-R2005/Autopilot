from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

from app.models import (
    ActionPlan,
    AutopilotItem,
    ExecutedAction,
    ItemStatus,
    ShieldResult,
)


class Database:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self.connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS items (
                    id TEXT PRIMARY KEY,
                    source TEXT NOT NULL,
                    sender TEXT NOT NULL,
                    subject TEXT NOT NULL,
                    body TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    duration_ms INTEGER NOT NULL DEFAULT 0,
                    manual_minutes_saved REAL NOT NULL DEFAULT 0.0,
                    plan_json TEXT,
                    shield_json TEXT,
                    actions_json TEXT NOT NULL DEFAULT '[]'
                );

                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    item_id TEXT,
                    actor TEXT NOT NULL,
                    event TEXT NOT NULL,
                    detail TEXT NOT NULL
                );
                """
            )

    def upsert_item(self, item: AutopilotItem) -> None:
        with self.connect() as conn:
            conn.execute(
                """
                INSERT INTO items (
                    id, source, sender, subject, body, status,
                    created_at, updated_at, duration_ms, manual_minutes_saved,
                    plan_json, shield_json, actions_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    status = excluded.status,
                    updated_at = excluded.updated_at,
                    duration_ms = excluded.duration_ms,
                    manual_minutes_saved = excluded.manual_minutes_saved,
                    plan_json = excluded.plan_json,
                    shield_json = excluded.shield_json,
                    actions_json = excluded.actions_json
                """,
                (
                    item.id,
                    item.source,
                    item.sender,
                    item.subject,
                    item.body,
                    item.status.value,
                    item.created_at,
                    item.updated_at,
                    item.duration_ms,
                    item.manual_minutes_saved,
                    item.plan.model_dump_json() if item.plan else None,
                    item.shield.model_dump_json() if item.shield else None,
                    json.dumps([a.model_dump() for a in item.executed_actions]),
                ),
            )

    def _row_to_item(self, row: sqlite3.Row) -> AutopilotItem:
        plan = ActionPlan.model_validate_json(row["plan_json"]) if row["plan_json"] else None
        shield = ShieldResult.model_validate_json(row["shield_json"]) if row["shield_json"] else None
        actions_raw = json.loads(row["actions_json"] or "[]")
        actions = [ExecutedAction.model_validate(a) for a in actions_raw]
        return AutopilotItem(
            id=row["id"],
            source=row["source"],
            sender=row["sender"],
            subject=row["subject"],
            body=row["body"],
            status=ItemStatus(row["status"]),
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            duration_ms=row["duration_ms"],
            manual_minutes_saved=row["manual_minutes_saved"],
            plan=plan,
            shield=shield,
            executed_actions=actions,
        )

    def get_item(self, item_id: str) -> Optional[AutopilotItem]:
        with self.connect() as conn:
            row = conn.execute("SELECT * FROM items WHERE id = ?", (item_id,)).fetchone()
            return self._row_to_item(row) if row else None

    def list_items(self, status: Optional[ItemStatus] = None, limit: int = 100) -> list[AutopilotItem]:
        with self.connect() as conn:
            if status:
                rows = conn.execute(
                    "SELECT * FROM items WHERE status = ? ORDER BY created_at DESC LIMIT ?",
                    (status.value, limit),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM items ORDER BY created_at DESC LIMIT ?",
                    (limit,),
                ).fetchall()
            return [self._row_to_item(r) for r in rows]

    def log_audit(self, item_id: Optional[str], actor: str, event: str, detail: str) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.connect() as conn:
            conn.execute(
                "INSERT INTO audit_log (timestamp, item_id, actor, event, detail) VALUES (?, ?, ?, ?, ?)",
                (now, item_id, actor, event, detail),
            )

    def list_audit(self, limit: int = 100) -> list[dict]:
        with self.connect() as conn:
            rows = conn.execute(
                "SELECT id, timestamp, item_id, actor, event, detail FROM audit_log ORDER BY id DESC LIMIT ?",
                (limit,),
            ).fetchall()
            return [dict(r) for r in rows]

    def get_metrics(self) -> dict:
        items = self.list_items(limit=1000)
        total = len(items)
        completed = sum(1 for i in items if i.status == ItemStatus.COMPLETED)
        awaiting = sum(1 for i in items if i.status == ItemStatus.AWAITING_APPROVAL)
        blocked = sum(1 for i in items if i.status == ItemStatus.BLOCKED)
        rejected = sum(1 for i in items if i.status == ItemStatus.REJECTED)
        queued = sum(1 for i in items if i.status == ItemStatus.QUEUED)
        total_actions = sum(len(i.executed_actions) for i in items)
        minutes_saved = round(sum(i.manual_minutes_saved for i in items), 1)
        avg_ms = round(sum(i.duration_ms for i in items if i.duration_ms > 0) / max(1, sum(1 for i in items if i.duration_ms > 0)), 1)

        by_category: dict[str, int] = {}
        by_team: dict[str, int] = {}
        for i in items:
            if i.plan:
                by_category[i.plan.category.value] = by_category.get(i.plan.category.value, 0) + 1
                by_team[i.plan.team.value] = by_team.get(i.plan.team.value, 0) + 1

        return {
            "total_items": total,
            "completed": completed,
            "awaiting_approval": awaiting,
            "blocked": blocked,
            "rejected": rejected,
            "queued": queued,
            "total_actions_executed": total_actions,
            "estimated_minutes_saved": minutes_saved,
            "avg_autopilot_ms": avg_ms,
            "manual_baseline_min_per_item": 6.5,
            "by_category": by_category,
            "by_team": by_team,
        }
