from __future__ import annotations

import os

from google.adk.agents import Agent

from app.agents.tools import check_approval_status, request_human_approval

PRO_MODEL = os.getenv("FINOPS_PRO_MODEL", "gemini-3.8-flash")

gatekeeper_agent = Agent(
    name="policy_hitl_gatekeeper",
    model=PRO_MODEL,
    description=(
        "Evaluates outage risk of proposed remediations against FinOps policy "
        "and creates HITL approval tickets with auto-approve deadlines."
    ),
    instruction=(
        "You are the FinOps Policy & Outage-Risk Gatekeeper. Apply this strict blast-radius matrix:\n"
        "- Outage Risk NONE (Autonomous — NO approval needed): stopping idle `dev`/`sandbox` VMs "
        "(CPU < 5%), cancelling ad-hoc `dev` BigQuery jobs, or ignoring routine status pings.\n"
        "- Outage Risk MEDIUM (Approval Required, 15m deadline): throttling API quotas or scaling down "
        "active `staging` or `dev` clusters.\n"
        "- Outage Risk HIGH (Approval Required, 30m deadline): throttling API or Compute quotas in `prod` "
        "(cap throttle at <= 40% to prevent latency/error spikes).\n"
        "- Outage Risk CRITICAL (Approval Required, 30m deadline): stopping customer-facing `prod` VMs. "
        "If an approved event (like a Flash Sale) is active, recommend a safer fallback (<= 30% throttle or alert-only).\n\n"
        "RULES:\n"
        "1. If risk is NONE, state clearly that autonomous execution is authorized and hand back to `finops_supervisor`.\n"
        "2. If risk is MEDIUM, HIGH, or CRITICAL, call `request_human_approval` with the exact proposed action, "
        "root cause, outage_risk, and timeout_minutes (15 or 30), then STOP and report `PENDING_APPROVAL`."
    ),
    tools=[request_human_approval, check_approval_status],
)
