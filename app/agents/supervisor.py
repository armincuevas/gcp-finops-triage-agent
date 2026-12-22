from __future__ import annotations

import os

from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.evaluator import evaluator_agent
from app.agents.executor import executor_agent
from app.agents.gatekeeper import gatekeeper_agent
from app.agents.investigator import investigator_agent
from app.agents.tools import memory
from app.observability import traced_operation

from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App


PRO_MODEL = os.getenv("FINOPS_PRO_MODEL", "gemini-3.8-flash")

finops_supervisor = Agent(
    name="finops_supervisor",
    model=PRO_MODEL,
    description=(
        "Lead FinOps Coordinator that triages GCP billing alerts, enforces outage-risk "
        "HITL rules, and orchestrates closed-loop evaluation and learning."
    ),
    instruction=(
        "### FINOPS CONSTITUTION\n"
        "1. NOISE FILTER: If `alertThresholdExceeded` AND `forecastThresholdExceeded` are both null/None, "
        "classify as a routine GCP Pub/Sub status ping—take NO remediation action and summarize as NO-OP.\n"
        "2. INVESTIGATE FIRST: Delegate to `root_cause_investigator` to inspect live spend drivers, "
        "approved events, and shared memory rules.\n"
        "3. POLICY & HITL: Delegate to `policy_hitl_gatekeeper` to classify outage risk.\n"
        "   - If risk is NONE -> delegate immediately to `remediation_executor`, then delegate to "
        "`followup_evaluator` to score IMPACT & EFFECTIVENESS and write a learned rule.\n"
        "   - If risk is MEDIUM/HIGH/CRITICAL -> `policy_hitl_gatekeeper` queues a HITL approval ticket "
        "with an auto-approve deadline. STOP here and return a clear summary for the UI.\n"
        "4. RESUMING APPROVED INCIDENTS: When explicitly told an incident is APPROVED or AUTO_APPROVED, "
        "delegate directly to `remediation_executor`, and once execution finishes, ALWAYS delegate to "
        "`followup_evaluator` to score IMPACT & EFFECTIVENESS and update shared memory.\n"
        "Never leak raw billing account IDs or email addresses in your final summary."
    ),
    sub_agents=[
        investigator_agent,
        gatekeeper_agent,
        executor_agent,
        evaluator_agent,
    ],
)

finops_app = App(
    name="gcp_finops_triage",
    root_agent=finops_supervisor,
    context_cache_config=ContextCacheConfig(
        min_tokens=4096,
        ttl_seconds=1800,
        cache_intervals=10,
    ),
)

_session_service = InMemorySessionService()
_runner = Runner(
    app=finops_app,
    session_service=_session_service,
)


async def _run_supervisor_prompt(session_id: str, prompt: str) -> str:
    session = await _session_service.get_session(
        app_name="gcp_finops_triage", user_id="finops_system", session_id=session_id
    )
    if session is None:
        await _session_service.create_session(
            app_name="gcp_finops_triage", user_id="finops_system", session_id=session_id
        )

    content = types.Content(role="user", parts=[types.Part.from_text(text=prompt)])
    final_text = ""

    async for event in _runner.run_async(
        user_id="finops_system", session_id=session_id, new_message=content
    ):
        agent_name = getattr(event, "author", None) or "finops_supervisor"

        if event.content and event.content.parts:
            for part in event.content.parts:
                if getattr(part, "function_call", None):
                    fn = part.function_call
                    if fn.name == "transfer_to_agent":
                        target = (fn.args or {}).get("agent_name", "sub-agent")
                        memory.add_trace_event(
                            session_id,
                            agent_name,
                            "transfer",
                            f"Delegated to {target}",
                            f"Handed control from {agent_name} to {target}.",
                        )
                    else:
                        memory.add_trace_event(
                            session_id,
                            agent_name,
                            "tool_call",
                            f"Called tool: {fn.name}",
                            str(fn.args or {}),
                        )
                elif getattr(part, "function_response", None):
                    resp = part.function_response
                    memory.add_trace_event(
                        session_id,
                        agent_name,
                        "tool_result",
                        f"Tool finished: {resp.name}",
                        str(resp.response or "")[:400],
                    )
                elif getattr(part, "text", None) and part.text.strip():
                    text = part.text.strip()
                    step_type = "final" if event.is_final_response() else "thought"
                    memory.add_trace_event(
                        session_id,
                        agent_name,
                        step_type,
                        "Decision & Summary" if step_type == "final" else "Reasoning",
                        text,
                    )
                    if event.is_final_response():
                        final_text = text

    return final_text


async def run_finops_triage(incident_id: str, project_id: str, decoded_alert: dict) -> str:
    """Entrypoint for a newly received GCP Cloud Billing Pub/Sub alert."""
    with traced_operation("supervisor.run_finops_triage", {"incident_id": incident_id, "project_id": project_id}):
        prompt = (
            f"Triage incoming GCP Billing Alert.\n"
            f"- incident_id: {incident_id}\n"
            f"- project_id: {project_id}\n"
            f"- decoded_payload: {decoded_alert}\n"
            f"Follow the FinOps Constitution strictly."
        )
        return await _run_supervisor_prompt(session_id=incident_id, prompt=prompt)


async def resume_approved_incident(
    incident_id: str, project_id: str, proposed_action: str, approval_status: str
) -> str:
    """Entrypoint triggered when a human approves or the auto-approve deadline expires."""
    with traced_operation("supervisor.resume_approved_incident", {"incident_id": incident_id, "status": approval_status}):
        prompt = (
            f"Incident {incident_id} on project {project_id} is now {approval_status}.\n"
            f"1. Delegate to `remediation_executor` to execute: {proposed_action}\n"
            f"2. Immediately after execution, delegate to `followup_evaluator` to score IMPACT "
            f"and EFFECTIVENESS and persist a learned rule in shared memory."
        )
        return await _run_supervisor_prompt(session_id=incident_id, prompt=prompt)
