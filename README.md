# RelayPilot — Vlinder AI Agent Hackathon (Track 1: Autopilot)

**RelayPilot** is an end-to-end **Autonomous Club & Student Operations Autopilot**. Instead of just replying in a chat box, it continuously watches incoming messages, receipts, event requests, and dropped files, plans the right actions, enforces safety guardrails, executes real-world side effects, and proves time saved.

---

## 1. The Problem
In college clubs and student teams, every incoming email, receipt, or form submission requires manual app-switching:
1. Reading and figuring out which team owns it (`Finance`, `Tech`, `PR`, `Logistics`).
2. Manually adding events to a calendar.
3. Copying expense amounts into a budget spreadsheet.
4. Messaging the right team lead.

This takes ~6.5 minutes per item and is prone to missed deadlines or unlogged expenses.

## 2. Architecture
```
[Email / Form / File Drop (workspace/inbox)]
                    │
                    ▼
        [Background Autopilot Runner]
                    │
                    ▼
   [AI Planner (Gemini API or Local NLP)]
                    │
                    ▼
   [Safety Shield & Approval Gate]
     ├── Blocked (Prompt Injection) ──► Audit Log
     ├── High-Risk (>₹2000 / Broadcast) ──► Human Approval Queue
     └── Safe ──► [Real Action Executor]
                    ├── .ics Calendar Event (workspace/calendar/)
                    ├── budget_ledger.csv   (workspace/finance/)
                    ├── Team Outbox JSON    (workspace/outbox/<team>/)
                    └── Processed Archive   (workspace/processed/<cat>/)
```

## 3. Safety & Control
- **Prompt Injection Shield (`app/shield.py`)**: Detects and blocks malicious instruction overrides (`ignore previous instructions`, `bypass approval`, `transfer all funds`, `<script>`).
- **Human-in-the-Loop Gate**: Expenses above `2000` or mass campus broadcasts pause in `AWAITING_APPROVAL` until an admin clicks **Approve & Execute** or **Reject** in the dashboard.
- **Full Audit Trail**: Every plan, shield decision, approval, and executed action is persisted in SQLite (`relaypilot.db`).

## 4. Quick Start

```powershell
# 1. Activate virtual environment
.\.venv\Scripts\Activate.ps1

# 2. (Optional) Enable Gemini LLM planning; works out-of-the-box without it
$env:GEMINI_API_KEY="your-key-here"

# 3. Run the server + background runner
uvicorn app.main:app --reload

# 4. Open the dashboard
# http://127.0.0.1:8000
```

## 5. Running Tests
```powershell
pytest -v
```
