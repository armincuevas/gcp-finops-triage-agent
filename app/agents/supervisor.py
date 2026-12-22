from __future__ import annotations

from google.adk.agents import Agent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from app.agents.tools import (
    apply_api_quota_throttle,
    cancel_bigquery_job,
    check_approval_status,
    check_shared_memory_rules,
    get_post_action_telemetry,
    inspect_project_cost_breakdown,
    record_evaluation_and_learn,
    request_human_approval,
    stop_compute_instances,
)
from app.observability import traced_operation
from app.agents.tools import memory

investigator_agent = Agent(
    name="root_cause_investigator",
    model="gemini-3.8-flash",
    description="Investigates GCP project cost breakdowns, active VMs, BigQuery jobs, quotas, approved events, and prior learned rules.",
    instruction=(
        "You are a Cloud FinOps Root-Cause Investigator. "
        "Always call `inspect_project_cost_breakdown` and `check_shared_memory_rules` for the target project. "
        "Report concisely: (1) environment (dev/staging/prod), (2) primary cost driver (idle VMs, runaway BigQuery, API quota spike), "
        "(3) any approved business events (like a flash sale or ETL), and (4) any matching learned rules from shared memory."
    ),
    tools=[inspect_project_cost_breakdown, check_shared_memory_rules],
)

gatekeeper_agent = Agent(
    name="policy_hitl_gatekeeper",
    model="gemini-3.8-flash",
    description="Evaluates outage risk of proposed remediations and creates HITL approval tickets with auto-approve deadlines.",
    instruction=(
        "You are the FinOps Policy & Outage-Risk Gatekeeper. Apply this strict rule:\n"
        "- Outage Risk NONE (Autonomous): stopping idle dev/sandbox VMs (CPU < 5%), cancelling ad-hoc dev BigQuery jobs, or ignoring noise pings.\n"
        "- Outage Risk MEDIUM (Approval Required, 15m timeout): throttling quotas or scaling down active staging/dev clusters.\n"
        "- Outage Risk HIGH (Approval Required, 30m timeout): throttling API/Compute quotas in prod (cap throttle at <= 40% to avoid outage).\n"
        "- Outage Risk CRITICAL (Approval Required, 30m timeout): stopping prod VMs. Prefer a safer fallback (<= 30% throttle or alert-only) if an approved event like a Flash Sale is active.\n"
        "For any MEDIUM/HIGH/CRITICAL action, call `request_human_approval` with the exact proposed action and timeout, then stop and report PENDING_APPROVAL."
    ),
    tools=[request_human_approval, check_approval_status],
)

executor_agent = Agent(
    name="remediation_executor",
    model="gemini-3.8-flash",
    description="Executes autonomous or approved GCP FinOps remediations (stop VMs, cancel BigQuery jobs, throttle API quotas).",
    instruction=(
        "You are the FinOps Remediation Executor. Execute ONLY the specific remediation instructed by the Supervisor. "
        "If a tool returns `blocked_by_policy` or an error with a `recovery_hint`, follow the hint immediately—do not retry blocked actions."
    ),
    tools=[stop_compute_instances, cancel_bigquery_job, apply_api_quota_throttle],
)

evaluator_agent = Agent(
    name="followup_evaluator",
    model="gemini-3.8-flash",
    description="Scores completed remediations on IMPACT (zero outage) and EFFECTIVENESS ($$ saved) and writes self-correction rules to shared memory.",
    instruction=(
        "You are the Post-Action FinOps Evaluator. Call `get_post_action_telemetry` for the project, then score two rubrics:\n"
        "1. IMPACT (0-100): 100 if `outage_detected` is False and error_rate_pct < 1.0. Drop sharply (<= 30) if any outage or latency spike occurred.\n"
        "2. EFFECTIVENESS: Use `projected_24h_usd_saved` (or immediate_usd_prevented from BigQuery cancellation).\n"
        "Then call `record_evaluation_and_learn`. Always write a concise `learned_rule` when an outage occurred, an approved event was present, or a playbook yielded high savings with 100 impact."
    ),
    tools=[get_post_action_telemetry, record_evaluation_and_learn],
)

finops_supervisor = Agent(
    name="finops_supervisor",
    model="gemini-3.8-flash",
    description="Lead FinOps Coordinator that triages GCP billing alerts, enforces outage-risk HITL rules, and orchestrates closed-loop learning.",
    instruction=(
        "### FINOPS CONSTITUTION\n"
        "1. NOISE FILTER: If `alertThresholdExceeded` AND `forecastThresholdExceeded` are both null/None, classify as a routine GCP Pub/Sub status ping—take NO remediation action and summarize as NO-OP.\n"
        "2. INVESTIGATE FIRST: Delegate to `root_cause_investigator` to check live spend drivers, approved events, and shared memory rules.\n"
        "3. POLICY & HITL: Delegate to `policy_hitl_gatekeeper` to classify outage risk.\n"
        "   - If risk is NONE -> delegate immediately to `remediation_executor`, then delegate to `followup_evaluator` to score IMPACT & EFFECTIVENESS.\n"
        "   - If risk is MEDIUM/HIGH/CRITICAL -> `policy_hitl_gatekeeper` queues a HITL approval ticket with an auto-approve deadline. STOP here and return a clear summary for the UI.\n"
        "4. RESUMING APPROVED INCIDENTS: When explicitly told an incident is APPROVED or AUTO_APPROVED, delegate directly to `remediation_executor` and then `followup_evaluator`.\n"
        "Never leak raw billing IDs or emails in your final summary."
    ),
    sub_agents=[investigator_agent, gatekeeper_agent, executor_agent, evaluator_agent],
)

_session_service = InMemorySessionService()
_runner = Runner(
    agent=finops_supervisor,
    app_name="gcp_finops_triage",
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


async def resume_approved_incident(incident_id: str, project_id: str, proposed_action: str, approval_status: str) -> str:
    """Entrypoint triggered when a human approves or the auto-approve deadline expires."""
    with traced_operation("supervisor.resume_approved_incident", {"incident_id": incident_id, "status": approval_status}):
        prompt = (
            f"Incident {incident_id} on project {project_id} is now {approval_status}.\n"
            f"Execute the approved action: {proposed_action}\n"
            f"Then delegate to `followup_evaluator` to score IMPACT and EFFECTIVENESS and update shared memory."
        )
        return await _run_supervisor_prompt(session_id=incident_id, prompt=prompt)
