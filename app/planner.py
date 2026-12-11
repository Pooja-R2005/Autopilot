from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta
from typing import Any

import httpx

from app.models import ActionPlan, ItemCategory, TargetTeam


def _extract_amount(text: str) -> float:
    m = re.search(r"(?:rs\.?|inr|₹|\$|usd)\s*([0-9][0-9,]*(?:\.[0-9]{1,2})?)", text, flags=re.IGNORECASE)
    if not m:
        m = re.search(r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)\s*(?:rs\.?|inr|rupees|usd)", text, flags=re.IGNORECASE)
    if m:
        return float(m.group(1).replace(",", ""))
    return 0.0


def _extract_vendor(text: str, sender: str) -> str:
    m = re.search(r"(?:vendor|from|paid to|at|merchant)\s*[:\-]?\s*([A-Z][A-Za-z0-9 &\.\-]{2,35})", text)
    if m:
        return m.group(1).strip()
    domain = sender.split("@")[-1].split(".")[0] if "@" in sender else "CampusVendor"
    return domain.capitalize()


def _extract_event_details(subject: str, body: str) -> dict[str, Any]:
    text = f"{subject}\n{body}"
    date_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", text)
    if date_match:
        event_date = date_match.group(1)
    else:
        event_date = (datetime.now() + timedelta(days=3)).strftime("%Y-%m-%d")

    time_match = re.search(r"\b(\d{1,2}:\d{2}\s*(?:AM|PM|am|pm)?)\b", text)
    event_time = time_match.group(1).upper() if time_match else "10:00 AM"

    loc_match = re.search(r"(?:venue|location|room|hall|at)\s*[:\-]?\s*([A-Za-z0-9 \-,]{3,40})", text, flags=re.IGNORECASE)
    location = loc_match.group(1).strip() if loc_match else "Main Auditorium"

    return {
        "event_title": subject.strip(),
        "event_date": event_date,
        "event_time": event_time,
        "location": location,
    }


def _local_plan(sender: str, subject: str, body: str) -> ActionPlan:
    text = f"{subject}\n{body}".lower()

    if any(k in text for k in ["unsubscribe", "lottery", "crypto giveaway", "click here to claim", "seo services"]):
        return ActionPlan(
            category=ItemCategory.SPAM,
            team=TargetTeam.GENERAL,
            priority="low",
            summary=f"Spam/irrelevant message from {sender}",
            confidence=0.95,
            planner_mode="local",
            extracted={},
            planned_actions=["archive_item"],
            reasoning="Matched known spam/promotional indicators; archiving without routing.",
        )

    if any(k in text for k in ["invoice", "receipt", "reimburse", "expense", "bill", "payment", "budget", "₹", "rs."]):
        amount = _extract_amount(f"{subject}\n{body}")
        vendor = _extract_vendor(f"{subject}\n{body}", sender)
        return ActionPlan(
            category=ItemCategory.EXPENSE,
            team=TargetTeam.FINANCE,
            priority="high" if amount > 2000 else "normal",
            summary=f"Expense/reimbursement of {amount:.2f} for {vendor}",
            confidence=0.93,
            planner_mode="local",
            extracted={
                "amount": amount,
                "currency": "INR",
                "vendor": vendor,
                "expense_category": "Club Operations",
            },
            planned_actions=["append_budget_ledger", "dispatch_team_message", "archive_item"],
            reasoning="Detected financial/receipt keywords; extracted amount & vendor for Finance ledger and notification.",
        )

    if any(k in text for k in ["workshop", "hackathon", "seminar", "meeting", "schedule", "event", "auditorium", "deadline"]):
        details = _extract_event_details(subject, body)
        team = TargetTeam.LOGISTICS if any(k in text for k in ["room", "hall", "projector", "catering", "venue"]) else TargetTeam.PR
        return ActionPlan(
            category=ItemCategory.EVENT,
            team=team,
            priority="normal",
            summary=f"Event '{details['event_title']}' on {details['event_date']} at {details['location']}",
            confidence=0.92,
            planner_mode="local",
            extracted=details,
            planned_actions=["create_calendar_event", "dispatch_team_message", "archive_item"],
            reasoning="Detected event/scheduling details; creating .ics calendar invite and routing to team.",
        )

    if any(k in text for k in ["bug", "server", "deploy", "website", "portal", "github", "api", "fix", "login"]):
        return ActionPlan(
            category=ItemCategory.TASK,
            team=TargetTeam.TECH,
            priority="high" if "urgent" in text or "down" in text else "normal",
            summary=f"Technical task: {subject}",
            confidence=0.90,
            planner_mode="local",
            extracted={"task_title": subject, "urgency": "high" if "urgent" in text or "down" in text else "normal"},
            planned_actions=["dispatch_team_message", "archive_item"],
            reasoning="Detected technical/infrastructure keywords; routing actionable ticket to Tech team.",
        )

    return ActionPlan(
        category=ItemCategory.INQUIRY,
        team=TargetTeam.PR if any(k in text for k in ["sponsor", "collab", "media", "poster"]) else TargetTeam.GENERAL,
        priority="normal",
        summary=f"General inquiry from {sender}: {subject}",
        confidence=0.85,
        planner_mode="local",
        extracted={"topic": subject},
        planned_actions=["dispatch_team_message", "archive_item"],
        reasoning="Classified as general/PR inquiry; routing summary to the appropriate lead.",
    )


def _try_gemini_plan(sender: str, subject: str, body: str) -> ActionPlan | None:
    api_key = os.getenv("GEMINI_API_KEY", "").strip()
    if not api_key:
        return None

    prompt = (
        "You are RelayPilot, an autonomous operations router. Classify this incoming message and return ONLY valid JSON "
        "matching keys: category (event|expense|task|inquiry|spam), team (Finance|Tech|PR|Logistics|General), "
        "priority (low|normal|high), summary (string), confidence (0-1 float), extracted (object), "
        "planned_actions (array from: create_calendar_event, append_budget_ledger, dispatch_team_message, archive_item), "
        "reasoning (string).\n\n"
        f"Sender: {sender}\nSubject: {subject}\nBody: {body}"
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{"parts": [{"text": prompt}]}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.1},
    }
    try:
        with httpx.Client(timeout=12.0) as client:
            resp = client.post(url, json=payload)
            resp.raise_for_status()
            data = resp.json()
            raw_text = data["candidates"][0]["content"]["parts"][0]["text"]
            parsed = json.loads(raw_text)
            parsed["planner_mode"] = "gemini"
            return ActionPlan.model_validate(parsed)
    except Exception:
        return None


def plan_item(sender: str, subject: str, body: str) -> ActionPlan:
    """Plan classification, routing, and concrete actions using Gemini (if configured) or local engine."""
    gemini_plan = _try_gemini_plan(sender, subject, body)
    if gemini_plan is not None:
        return gemini_plan
    return _local_plan(sender, subject, body)
