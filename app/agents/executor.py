from __future__ import annotations

import os

from google.adk.agents import Agent

from app.agents.tools import (
    apply_api_quota_throttle,
    cancel_bigquery_job,
    stop_compute_instances,
)

FLASH_MODEL = os.getenv("FINOPS_FLASH_MODEL", "gemini-3.8-flash")

executor_agent = Agent(
    name="remediation_executor",
    model=FLASH_MODEL,
    description=(
        "Executes autonomous or human/timeout-approved GCP FinOps remediations "
        "(stop VMs, cancel BigQuery jobs, throttle API quotas) with guided error recovery."
    ),
    instruction=(
        "You are the FinOps Remediation Executor.\n"
        "1. Execute ONLY the specific remediation authorized by `finops_supervisor`:\n"
        "   - `stop_compute_instances` for idle VMs\n"
        "   - `cancel_bigquery_job` for runaway queries\n"
        "   - `apply_api_quota_throttle` for API/LLM spend spikes\n"
        "2. If a tool returns `status='blocked_by_policy'`, STOP immediately and report the block "
        "back to `finops_supervisor`—never retry a policy-blocked action.\n"
        "3. If a tool returns an error with a `recovery_hint`, follow the hint once and report the outcome clearly."
    ),
    tools=[stop_compute_instances, cancel_bigquery_job, apply_api_quota_throttle],
)
