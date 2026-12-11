async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  if (!res.ok) throw new Error(await res.text());
  return res.json();
}

function escapeHtml(str) {
  return String(str ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;");
}

function renderItemCard(item, showApprovalBtns = false) {
  const plan = item.plan;
  const shield = item.shield;
  const actionsHtml = (item.executed_actions || [])
    .map(a => `<li><code>${escapeHtml(a.action_type)}</code> → <code>${escapeHtml(a.target)}</code> — ${escapeHtml(a.detail)}</li>`)
    .join("");

  const shieldHtml = (shield && shield.reasons && shield.reasons.length)
    ? `<div class="shield-note">🛡️ <strong>Shield:</strong> ${escapeHtml(shield.reasons.join(" | "))}</div>`
    : "";

  const approvalHtml = showApprovalBtns
    ? `<div class="approval-actions">
         <button class="btn btn-approve" onclick="decide('${item.id}', true)">✓ Approve &amp; Execute</button>
         <button class="btn btn-reject" onclick="decide('${item.id}', false)">✕ Reject</button>
       </div>`
    : "";

  const planSummary = plan
    ? `Category: <strong>${escapeHtml(plan.category)}</strong> | Team: <strong>${escapeHtml(plan.team)}</strong> | Mode: <code>${escapeHtml(plan.planner_mode)}</code> | ${item.duration_ms}ms`
    : "Queued";

  return `
    <div class="item-card">
      <div class="item-top">
        <div class="item-title">${escapeHtml(item.subject)}</div>
        <span class="status-tag status-${item.status}">${item.status}</span>
      </div>
      <div class="item-meta">From: ${escapeHtml(item.sender)} (${escapeHtml(item.source)}) • ${planSummary}</div>
      ${plan ? `<div style="font-size:0.84rem;">${escapeHtml(plan.summary)}</div>` : ""}
      ${shieldHtml}
      ${actionsHtml ? `<ul class="actions-list">${actionsHtml}</ul>` : ""}
      ${approvalHtml}
    </div>
  `;
}

async function refreshAll() {
  try {
    const [metrics, items, artifacts, audit] = await Promise.all([
      api("/api/metrics"),
      api("/api/items?limit=50"),
      api("/api/artifacts"),
      api("/api/audit?limit=40"),
    ]);

    document.getElementById("m-total").textContent = metrics.total_items;
    document.getElementById("m-completed").textContent = `${metrics.completed} completed`;
    document.getElementById("m-actions").textContent = metrics.total_actions_executed;
    document.getElementById("m-saved").textContent = `${metrics.estimated_minutes_saved} min`;
    document.getElementById("m-speed").textContent = `Avg ${metrics.avg_autopilot_ms} ms / item (vs ${metrics.manual_baseline_min_per_item} min manual)`;
    document.getElementById("m-safety").textContent = `${metrics.awaiting_approval} / ${metrics.blocked}`;

    const runnerPill = document.getElementById("runner-pill");
    runnerPill.textContent = metrics.runner_active
      ? `● Runner: Active (cycle #${metrics.cycles_completed})`
      : "○ Runner: Paused";

    const awaiting = items.filter(i => i.status === "AWAITING_APPROVAL");
    const appSection = document.getElementById("approval-section");
    if (awaiting.length > 0) {
      appSection.classList.remove("hidden");
      document.getElementById("approval-list").innerHTML = awaiting.map(i => renderItemCard(i, true)).join("");
    } else {
      appSection.classList.add("hidden");
    }

    const itemsList = document.getElementById("items-list");
    itemsList.innerHTML = items.length
      ? items.map(i => renderItemCard(i, false)).join("")
      : `<div class="hint">No items yet. Click <strong>Seed Demo Batch</strong> or submit an item above!</div>`;

    document.getElementById("artifacts-view").innerHTML = `
      <div class="artifact-box">
        <h3>📅 Calendar Events (.ics)</h3>
        <ul>${artifacts.calendar_events.map(f => `<li><code>workspace/calendar/${escapeHtml(f)}</code></li>`).join("") || "<li>None yet</li>"}</ul>
      </div>
      <div class="artifact-box">
        <h3>💸 Budget Ledger (CSV)</h3>
        <ul>${artifacts.budget_ledger.map(r => `<li>${escapeHtml(r.vendor)} — <strong>${escapeHtml(r.currency)} ${escapeHtml(r.amount)}</strong> (${escapeHtml(r.status)})</li>`).join("") || "<li>None yet</li>"}</ul>
      </div>
      <div class="artifact-box">
        <h3>📤 Team Outbox Dispatches</h3>
        <ul>${artifacts.outbox_dispatches.map(f => `<li><code>workspace/outbox/${escapeHtml(f)}</code></li>`).join("") || "<li>None yet</li>"}</ul>
      </div>
      <div class="artifact-box">
        <h3>🗂️ Processed Archive</h3>
        <ul>${artifacts.processed_archive.map(f => `<li><code>workspace/processed/${escapeHtml(f)}</code></li>`).join("") || "<li>None yet</li>"}</ul>
      </div>
    `;

    document.getElementById("audit-body").innerHTML = audit.map(a => `
      <tr>
        <td>${escapeHtml(a.timestamp.slice(11, 19))}</td>
        <td><code>${escapeHtml(a.item_id || "-")}</code></td>
        <td>${escapeHtml(a.actor)}</td>
        <td><strong>${escapeHtml(a.event)}</strong></td>
        <td>${escapeHtml(a.detail)}</td>
      </tr>
    `).join("");
  } catch (err) {
    console.error("Refresh failed:", err);
  }
}

async function decide(itemId, approved) {
  await api(`/api/items/${itemId}/decide`, {
    method: "POST",
    body: JSON.stringify({ approved, reviewer: "admin-dashboard" }),
  });
  await refreshAll();
}

document.getElementById("btn-seed").addEventListener("click", async () => {
  await api("/api/demo/seed", { method: "POST" });
  await refreshAll();
});

document.getElementById("btn-cycle").addEventListener("click", async () => {
  await api("/api/runner/cycle", { method: "POST" });
  await refreshAll();
});

document.getElementById("submit-form").addEventListener("submit", async (e) => {
  e.preventDefault();
  await api("/api/items", {
    method: "POST",
    body: JSON.stringify({
      source: document.getElementById("f-source").value,
      sender: document.getElementById("f-sender").value,
      subject: document.getElementById("f-subject").value,
      body: document.getElementById("f-body").value,
    }),
  });
  document.getElementById("f-subject").value = "";
  document.getElementById("f-body").value = "";
  await refreshAll();
});

document.querySelectorAll(".tab").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab").forEach(t => t.classList.remove("active"));
    document.querySelectorAll(".tab-content").forEach(c => c.classList.remove("active"));
    btn.classList.add("active");
    document.getElementById(`tab-${btn.dataset.tab}`).classList.add("active");
  });
});

refreshAll();
setInterval(refreshAll, 3000);
