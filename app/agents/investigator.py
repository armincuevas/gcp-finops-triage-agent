from __future__ import annotations

import os

from google.adk.agents import Agent

from app.agents.tools import (
    check_shared_memory_rules,
    inspect_project_cost_breakdown,
)

FLASH_MODEL = os.getenv("FINOPS_FLASH_MODEL", "gemini-3.8-flash")

investigator_agent = Agent(
    name="root_cause_investigator",
    model=FLASH_MODEL,
    description=(
        "Investigates GCP project cost breakdowns, active VMs, BigQuery jobs, "
        "API quotas, approved business events, and prior learned rules."
    ),
    instruction=(
        "You are a Cloud FinOps Root-Cause Investigator.\n"
        "1. Always call `inspect_project_cost_breakdown` AND `check_shared_memory_rules` "
        "for the target project_id.\n"
        "2. Summarize your findings concisely:\n"
        "   - Environment (`dev`, `staging`, or `prod`)\n"
        "   - Primary cost driver (idle VMs with CPU < 5%, runaway BigQuery job, or API quota spike)\n"
        "   - Any approved business events (e.g., Flash Sale, scheduled ETL)\n"
        "   - Any matching learned rules from shared memory that must constrain action.\n"
        "3. Hand your findings back to `finops_supervisor`—never execute remediations yourself."
    ),
    tools=[inspect_project_cost_breakdown, check_shared_memory_rules],
)
