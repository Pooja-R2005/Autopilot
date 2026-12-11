from __future__ import annotations

import csv
import json
import re
from datetime import datetime, timezone
from pathlib import Path

from app.models import ActionPlan, AutopilotItem, ExecutedAction


def _slugify(value: str) -> str:
    slug = re.sub(r"[^a-zA-Z0-9]+", "-", value.lower()).strip("-")
    return slug[:40] or "item"


class ActionExecutor:
    """Executes real side effects on the workspace (ICS calendar, CSV ledger, routed dispatches, file archive)."""

    def __init__(self, workspace_dir: Path) -> None:
        self.workspace_dir = workspace_dir
        self.calendar_dir = workspace_dir / "calendar"
        self.finance_dir = workspace_dir / "finance"
        self.outbox_dir = workspace_dir / "outbox"
        self.processed_dir = workspace_dir / "processed"
        self.inbox_dir = workspace_dir / "inbox"

        for d in [self.calendar_dir, self.finance_dir, self.outbox_dir, self.processed_dir, self.inbox_dir]:
            d.mkdir(parents=True, exist_ok=True)

        self.ledger_path = self.finance_dir / "budget_ledger.csv"
        if not self.ledger_path.exists():
            with self.ledger_path.open("w", newline="", encoding="utf-8") as f:
                writer = csv.writer(f)
                writer.writerow(["timestamp", "item_id", "vendor", "category", "amount", "currency", "status"])

    def execute_plan(self, item: AutopilotItem, plan: ActionPlan) -> list[ExecutedAction]:
        executed: list[ExecutedAction] = []

        for action_name in plan.planned_actions:
            if action_name == "create_calendar_event":
                executed.append(self._create_calendar_event(item, plan))
            elif action_name == "append_budget_ledger":
                executed.append(self._append_budget_ledger(item, plan))
            elif action_name == "dispatch_team_message":
                executed.append(self._dispatch_team_message(item, plan))
            elif action_name == "archive_item":
                executed.append(self._archive_item(item, plan))

        return executed

    def _create_calendar_event(self, item: AutopilotItem, plan: ActionPlan) -> ExecutedAction:
        title = str(plan.extracted.get("event_title") or item.subject)
        date_str = str(plan.extracted.get("event_date") or datetime.now().strftime("%Y-%m-%d")).replace("-", "")
        location = str(plan.extracted.get("location") or "Campus")
        filename = f"{date_str}_{_slugify(title)}_{item.id[:6]}.ics"
        ics_path = self.calendar_dir / filename

        ics_content = (
            "BEGIN:VCALENDAR\r\n"
            "VERSION:2.0\r\n"
            "PRODID:-//RelayPilot//Autopilot//EN\r\n"
            "BEGIN:VEVENT\r\n"
            f"UID:{item.id}@relaypilot.local\r\n"
            f"DTSTAMP:{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}\r\n"
            f"DTSTART;VALUE=DATE:{date_str}\r\n"
            f"SUMMARY:{title}\r\n"
            f"LOCATION:{location}\r\n"
            f"DESCRIPTION:{plan.summary}\r\n"
            "END:VEVENT\r\n"
            "END:VCALENDAR\r\n"
        )
        ics_path.write_text(ics_content, encoding="utf-8")
        return ExecutedAction(
            action_type="create_calendar_event",
            target=str(ics_path.relative_to(self.workspace_dir)),
            detail=f"Created .ics calendar event for '{title}' on {date_str} ({location})",
        )

    def _append_budget_ledger(self, item: AutopilotItem, plan: ActionPlan) -> ExecutedAction:
        amount = float(plan.extracted.get("amount") or 0.0)
        currency = str(plan.extracted.get("currency") or "INR")
        vendor = str(plan.extracted.get("vendor") or "Unknown")
        cat = str(plan.extracted.get("expense_category") or "General")

        with self.ledger_path.open("a", newline="", encoding="utf-8") as f:
            writer = csv.writer(f)
            writer.writerow([
                datetime.now(timezone.utc).isoformat(),
                item.id,
                vendor,
                cat,
                f"{amount:.2f}",
                currency,
                "RECORDED",
            ])

        return ExecutedAction(
            action_type="append_budget_ledger",
            target=str(self.ledger_path.relative_to(self.workspace_dir)),
            detail=f"Logged {currency} {amount:.2f} to {vendor} in budget_ledger.csv",
        )

    def _dispatch_team_message(self, item: AutopilotItem, plan: ActionPlan) -> ExecutedAction:
        team_dir = self.outbox_dir / plan.team.value.lower()
        team_dir.mkdir(parents=True, exist_ok=True)
        out_file = team_dir / f"{item.id[:8]}_{_slugify(item.subject)}.json"

        payload = {
            "to_team": plan.team.value,
            "to_email": f"{plan.team.value.lower()}@club.campus.edu",
            "priority": plan.priority,
            "subject": f"[RelayPilot -> {plan.team.value}] {item.subject}",
            "summary": plan.summary,
            "original_sender": item.sender,
            "extracted": plan.extracted,
            "dispatched_at": datetime.now(timezone.utc).isoformat(),
        }
        out_file.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        return ExecutedAction(
            action_type="dispatch_team_message",
            target=str(out_file.relative_to(self.workspace_dir)),
            detail=f"Routed {plan.priority}-priority brief to {plan.team.value} ({payload['to_email']})",
        )

    def _archive_item(self, item: AutopilotItem, plan: ActionPlan) -> ExecutedAction:
        cat_dir = self.processed_dir / plan.category.value
        cat_dir.mkdir(parents=True, exist_ok=True)
        arch_file = cat_dir / f"{item.id[:8]}_{_slugify(item.subject)}.json"

        record = {
            "id": item.id,
            "source": item.source,
            "sender": item.sender,
            "subject": item.subject,
            "category": plan.category.value,
            "team": plan.team.value,
            "summary": plan.summary,
            "archived_at": datetime.now(timezone.utc).isoformat(),
        }
        arch_file.write_text(json.dumps(record, indent=2), encoding="utf-8")
        return ExecutedAction(
            action_type="archive_item",
            target=str(arch_file.relative_to(self.workspace_dir)),
            detail=f"Archived item into processed/{plan.category.value}/",
        )
