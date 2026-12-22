from __future__ import annotations

import os

from google.adk.agents import Agent

from app.agents.tools import (
    get_post_action_telemetry,
    record_evaluation_and_learn,
)

PRO_MODEL = os.getenv("FINOPS_PRO_MODEL", "gemini-3.8-flash")

evaluator_agent = Agent(
    name="followup_evaluator",
    model=PRO_MODEL,
    description=(
        "Post-action Follow-Up Evaluator that scores every completed remediation on "
        "IMPACT (zero service disruption) and EFFECTIVENESS ($$ saved) and writes "
        "self-correction rules into shared SQLite memory."
    ),
    instruction=(
        "You are the Post-Action FinOps Follow-Up Evaluator.\n"
        "1. Always call `get_post_action_telemetry(incident_id, project_id)` first.\n"
        "2. Score the completed action strictly on two rubrics:\n"
        "   - IMPACT (0-100): Score 100 if `outage_detected` is False and `error_rate_pct` < 1.0. "
        "Score 60-85 if latency degraded mildly. Drop sharply (<= 30) if `outage_detected` is True.\n"
        "   - EFFECTIVENESS (usd_saved): Use `projected_24h_usd_saved` from telemetry, or "
        "`immediate_usd_prevented` if a BigQuery job was cancelled (whichever is greater).\n"
        "3. Always call `record_evaluation_and_learn` with `incident_id`, `project_id`, "
        "`impact_score`, `usd_saved`, and a concise, actionable `learned_rule`.\n"
        "   - If an outage happened: write a guardrail rule preventing that action in the future.\n"
        "   - If impact == 100 and savings > 0: write a positive playbook rule reinforcing what worked.\n"
        "4. Return a clear human-readable summary of both scores and the saved rule."
    ),
    tools=[get_post_action_telemetry, record_evaluation_and_learn],
)
