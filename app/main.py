from __future__ import annotations

import csv
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.db import Database
from app.executor import ActionExecutor
from app.models import ApprovalDecision, IncomingItemCreate, ItemStatus
from app.runner import AutopilotRunner
from app.samples import SAMPLE_BATCH

BASE_DIR = Path(__file__).resolve().parent.parent
WORKSPACE_DIR = BASE_DIR / "workspace"
DB_PATH = WORKSPACE_DIR / "relaypilot.db"
STATIC_DIR = Path(__file__).resolve().parent / "static"

db = Database(DB_PATH)
executor = ActionExecutor(WORKSPACE_DIR)
runner = AutopilotRunner(db, executor)


@asynccontextmanager
async def lifespan(_: FastAPI):
    runner.start(interval_seconds=3.0)
    try:
        yield
    finally:
        await runner.stop()


app = FastAPI(
    title="RelayPilot — Vlinder Track 1: Autopilot",
    description="End-to-end autonomous club & student operations autopilot.",
    version="1.0.0",
    lifespan=lifespan,
)

app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/")
def serve_dashboard():
    return FileResponse(str(STATIC_DIR / "index.html"))


@app.get("/api/health")
def health():
    return {
        "status": "ok",
        "runner_active": runner.is_running,
        "cycles_completed": runner.cycles_completed,
        "last_cycle_at": runner.last_cycle_at,
    }


@app.post("/api/items")
def submit_item(payload: IncomingItemCreate, run_immediately: bool = True):
    item = runner.enqueue_item(payload)
    if run_immediately:
        item = runner.process_item(item)
    return item


@app.post("/api/demo/seed")
def seed_demo_batch():
    created = []
    for sample in SAMPLE_BATCH:
        item = runner.enqueue_item(sample)
        item = runner.process_item(item)
        created.append(item)
    return {"seeded": len(created), "items": created}


@app.post("/api/runner/cycle")
def trigger_cycle():
    return runner.run_cycle()


@app.get("/api/items")
def list_items(status: ItemStatus | None = None, limit: int = 100):
    return db.list_items(status=status, limit=limit)


@app.post("/api/items/{item_id}/decide")
def decide_item(item_id: str, decision: ApprovalDecision):
    updated = runner.resolve_approval(item_id, decision)
    if not updated:
        raise HTTPException(status_code=404, detail="Item not found or not awaiting approval")
    return updated


@app.get("/api/metrics")
def get_metrics():
    metrics = db.get_metrics()
    metrics["runner_active"] = runner.is_running
    metrics["cycles_completed"] = runner.cycles_completed
    metrics["last_cycle_at"] = runner.last_cycle_at
    return metrics


@app.get("/api/audit")
def get_audit(limit: int = 80):
    return db.list_audit(limit=limit)


@app.get("/api/artifacts")
def list_artifacts():
    calendar_files = sorted(p.name for p in executor.calendar_dir.glob("*.ics"))
    outbox_files = sorted(str(p.relative_to(executor.outbox_dir)) for p in executor.outbox_dir.rglob("*.json"))
    processed_files = sorted(str(p.relative_to(executor.processed_dir)) for p in executor.processed_dir.rglob("*.json"))

    ledger_rows = []
    if executor.ledger_path.exists():
        with executor.ledger_path.open("r", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            ledger_rows = list(reader)

    return {
        "calendar_events": calendar_files,
        "outbox_dispatches": outbox_files,
        "processed_archive": processed_files,
        "budget_ledger": ledger_rows,
    }
