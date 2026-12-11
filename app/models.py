from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum
from typing import Any, Optional
from pydantic import BaseModel, Field


class ItemCategory(str, Enum):
    EVENT = "event"
    EXPENSE = "expense"
    TASK = "task"
    INQUIRY = "inquiry"
    SPAM = "spam"


class TargetTeam(str, Enum):
    FINANCE = "Finance"
    TECH = "Tech"
    PR = "PR"
    LOGISTICS = "Logistics"
    GENERAL = "General"


class ItemStatus(str, Enum):
    QUEUED = "QUEUED"
    PROCESSING = "PROCESSING"
    AWAITING_APPROVAL = "AWAITING_APPROVAL"
    COMPLETED = "COMPLETED"
    REJECTED = "REJECTED"
    BLOCKED = "BLOCKED"


class IncomingItemCreate(BaseModel):
    source: str = Field(default="manual", description="Origin of the item (email, form, inbox_file, manual)")
    sender: str = Field(default="unknown@campus.edu")
    subject: str
    body: str


class ActionPlan(BaseModel):
    category: ItemCategory
    team: TargetTeam
    priority: str = "normal"  # low, normal, high
    summary: str
    confidence: float = 0.9
    planner_mode: str = "local"  # local | gemini | openai
    extracted: dict[str, Any] = Field(default_factory=dict)
    planned_actions: list[str] = Field(default_factory=list)
    reasoning: str = ""


class ShieldResult(BaseModel):
    safe: bool
    blocked: bool = False
    requires_approval: bool = False
    reasons: list[str] = Field(default_factory=list)


class ExecutedAction(BaseModel):
    action_type: str
    target: str
    detail: str
    timestamp: str = Field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


class AutopilotItem(BaseModel):
    id: str
    source: str
    sender: str
    subject: str
    body: str
    status: ItemStatus
    created_at: str
    updated_at: str
    duration_ms: int = 0
    manual_minutes_saved: float = 0.0
    plan: Optional[ActionPlan] = None
    shield: Optional[ShieldResult] = None
    executed_actions: list[ExecutedAction] = Field(default_factory=list)


class ApprovalDecision(BaseModel):
    approved: bool
    reviewer: str = "human-admin"
    note: str = ""
