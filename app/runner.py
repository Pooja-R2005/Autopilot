from __future__ import annotations

import asyncio
import json
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path

from app.db import Database
from app.executor import ActionExecutor
from app.models import ApprovalDecision, AutopilotItem, IncomingItemCreate, ItemStatus
from app.planner import plan_item
from app.shield import inspect_item

MANUAL_MINUTES_BASELINE = 6.5


class AutopilotRunner:
    def __init__(self, db: Database, executor: ActionExecutor) -> None:
        self.db = db
        self.executor = executor
        self._task: asyncio.Task | None = None
        self._stop_event = asyncio.Event()
        self.is_running = False
        self.last_cycle_at: str | None = None
        self.cycles_completed: int = 0

    def enqueue_item(self, payload: IncomingItemCreate) -> AutopilotItem:
        now = datetime.now(timezone.utc).isoformat()
        item = AutopilotItem(
            id=uuid.uuid4().hex[:12],
            source=payload.source,
            sender=payload.sender,
            subject=payload.subject,
            body=payload.body,
            status=ItemStatus.QUEUED,
            created_at=now,
            updated_at=now,
        )
        self.db.upsert_item(item)
        self.db.log_audit(item.id, "ingestor", "QUEUED", f"Queued item '{item.subject}' from {item.source}")
        return item

    def ingest_inbox_files(self) -> int:
        count = 0
        inbox_dir = self.executor.inbox_dir
        for path in sorted(inbox_dir.iterdir()):
            if not path.is_file() or path.suffix.lower() not in {".txt", ".json"}:
                continue
            try:
                raw = path.read_text(encoding="utf-8")
                if path.suffix.lower() == ".json":
                    data = json.loads(raw)
                    payload = IncomingItemCreate(
                        source="inbox_file",
                        sender=data.get("sender", "file-drop@campus.edu"),
                        subject=data.get("subject", path.stem),
                        body=data.get("body", raw),
                    )
                else:
                    lines = raw.splitlines()
                    subject = lines[0].strip() if lines else path.stem
                    body = "\n".join(lines[1:]).strip() if len(lines) > 1 else raw
                    payload = IncomingItemCreate(
                        source="inbox_file",
                        sender="file-drop@campus.edu",
                        subject=subject,
                        body=body,
                    )
                self.enqueue_item(payload)
                path.unlink()
                count += 1
            except Exception as exc:
                self.db.log_audit(None, "inbox_watcher", "ERROR", f"Failed reading {path.name}: {exc}")
        return count

    def process_item(self, item: AutopilotItem) -> AutopilotItem:
        start = time.perf_counter()
        item.status = ItemStatus.PROCESSING
        item.updated_at = datetime.now(timezone.utc).isoformat()
        self.db.upsert_item(item)

        plan = plan_item(item.sender, item.subject, item.body)
        item.plan = plan
        self.db.log_audit(
            item.id,
            f"planner:{plan.planner_mode}",
            "PLANNED",
            f"Category={plan.category.value}, Team={plan.team.value}, Actions={plan.planned_actions}",
        )

        shield = inspect_item(item.subject, item.body, plan)
        item.shield = shield

        if shield.blocked:
            item.status = ItemStatus.BLOCKED
            item.duration_ms = max(1, int((time.perf_counter() - start) * 1000))
            item.manual_minutes_saved = MANUAL_MINUTES_BASELINE
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self.db.upsert_item(item)
            self.db.log_audit(item.id, "shield", "BLOCKED", "; ".join(shield.reasons))
            return item

        if shield.requires_approval:
            item.status = ItemStatus.AWAITING_APPROVAL
            item.duration_ms = max(1, int((time.perf_counter() - start) * 1000))
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self.db.upsert_item(item)
            self.db.log_audit(item.id, "shield", "AWAITING_APPROVAL", "; ".join(shield.reasons))
            return item

        actions = self.executor.execute_plan(item, plan)
        item.executed_actions.extend(actions)
        item.status = ItemStatus.COMPLETED
        item.duration_ms = max(1, int((time.perf_counter() - start) * 1000))
        item.manual_minutes_saved = MANUAL_MINUTES_BASELINE
        item.updated_at = datetime.now(timezone.utc).isoformat()
        self.db.upsert_item(item)
        self.db.log_audit(
            item.id,
            "executor",
            "COMPLETED",
            f"Executed {len(actions)} real actions in {item.duration_ms}ms",
        )
        return item

    def resolve_approval(self, item_id: str, decision: ApprovalDecision) -> AutopilotItem | None:
        item = self.db.get_item(item_id)
        if not item or item.status != ItemStatus.AWAITING_APPROVAL or not item.plan:
            return None

        start = time.perf_counter()
        if decision.approved:
            actions = self.executor.execute_plan(item, item.plan)
            item.executed_actions.extend(actions)
            item.status = ItemStatus.COMPLETED
            item.manual_minutes_saved = MANUAL_MINUTES_BASELINE
            item.duration_ms += max(1, int((time.perf_counter() - start) * 1000))
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self.db.upsert_item(item)
            self.db.log_audit(
                item.id,
                decision.reviewer,
                "APPROVED_AND_EXECUTED",
                f"Approved ({decision.note or 'no note'}); executed {len(actions)} actions.",
            )
        else:
            item.status = ItemStatus.REJECTED
            item.updated_at = datetime.now(timezone.utc).isoformat()
            self.db.upsert_item(item)
            self.db.log_audit(
                item.id,
                decision.reviewer,
                "REJECTED",
                f"Rejected by {decision.reviewer}: {decision.note or 'no note'}",
            )
        return item

    def run_cycle(self) -> dict:
        ingested = self.ingest_inbox_files()
        queued = self.db.list_items(status=ItemStatus.QUEUED, limit=50)
        processed = 0
        for item in reversed(queued):
            self.process_item(item)
            processed += 1
        self.cycles_completed += 1
        self.last_cycle_at = datetime.now(timezone.utc).isoformat()
        return {"ingested_files": ingested, "processed_items": processed, "cycle": self.cycles_completed}

    async def _loop(self, interval_seconds: float = 3.0) -> None:
        self.is_running = True
        try:
            while not self._stop_event.is_set():
                self.run_cycle()
                try:
                    await asyncio.wait_for(self._stop_event.wait(), timeout=interval_seconds)
                except asyncio.TimeoutError:
                    continue
        finally:
            self.is_running = False

    def start(self, interval_seconds: float = 3.0) -> None:
        if self._task is None or self._task.done():
            self._stop_event.clear()
            self._task = asyncio.create_task(self._loop(interval_seconds))

    async def stop(self) -> None:
        self._stop_event.set()
        if self._task:
            await self._task
