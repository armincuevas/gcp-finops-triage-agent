from __future__ import annotations

import os
from typing import Any

from google.adk.agents import Agent
from google.adk.agents.context_cache_config import ContextCacheConfig
from google.adk.apps.app import App
from google.adk.runners import Runner
from google.adk.sessions import DatabaseSessionService
from google.genai import types

from app.agents.evaluator import evaluator_agent
from app.agents.executor import executor_agent
from app.agents.gatekeeper import gatekeeper_agent
from app.agents.investigator import investigator_agent
from app.agents.tools import memory
from app.observability import traced_operation

PRO_MODEL = os.getenv("FINOPS_PRO_MODEL", "gemini-3.8-flash")
SESSION_DB_URL = os.getenv(
    "ADK_SESSION_DB_URL",
    "sqlite+aiosqlite:///./finops_sessions.db",
)

_AGENT_LABELS: dict[str, str] = {
    "finops_supervisor": "Supervisor",
    "root_cause_investigator": "Investigator",
    "policy_hitl_gatekeeper": "Gatekeeper",
    "remediation_executor": "Executor",
    "followup_evaluator": "Evaluator",
}


def _format_tool_call(name: str, args: dict[str, Any]) -> tuple[str, str]:
    """Converts raw tool arguments into a clean, human-readable sentence."""
    pid = args.get("project_id", "project")
    if name == "inspect_project_cost_breakdown":
        return (
            "Auditing live spend & workloads",
            f"Inspecting active VMs, BigQuery jobs, API quotas, and approved events for {pid}.",
        )
    if name == "check_shared_memory_rules":
        return (
            "Consulting Shared Memory",
            f"Checking past lessons and learned FinOps guardrails for {pid}.",
        )
    if name == "request_human_approval":
        risk = args.get("outage_risk", "HIGH")
        mins = args.get("timeout_minutes", 15)
        action = args.get("proposed_action", "remediation")
        return (
            f"Opening {risk}-risk approval gate",
            f"Queued '{action}' for human review with a {mins}-minute auto-approve deadline.",
        )
    if name == "check_approval_status":
        return (
            "Checking approval status",
            f"Verifying operator decision for incident {args.get('incident_id', '')}.",
        )
    if name == "stop_compute_instances":
        vms = ", ".join(args.get("instance_names", [])) or "target VMs"
        return (
            "Stopping idle Compute VMs",
            f"Halting {vms} in {pid} to stop unnecessary hourly burn.",
        )
    if name == "cancel_bigquery_job":
        job = args.get("job_id", "query")
        return (
            "Cancelling runaway BigQuery job",
            f"Terminating BigQuery job {job} in {pid} to prevent further scan charges.",
        )
    if name == "apply_api_quota_throttle":
        svc = args.get("service_name", "API")
        pct = args.get("reduction_pct", 0)
        return (
            f"Throttling {svc} by {pct}%",
            f"Reducing RPM quota on {svc} in {pid} by {pct}% to cap runaway spend.",
        )
    if name == "get_post_action_telemetry":
        return (
            "Collecting post-action telemetry",
            f"Measuring service health (errors, latency, outages) and 24h savings for {pid}.",
        )
    if name == "record_evaluation_and_learn":
        impact = args.get("impact_score", "—")
        saved = args.get("usd_saved", 0)
        return (
            "Recording 2-rubric evaluation",
            f"Saving Impact {impact}/100, Effectiveness ${float(saved):.2f} saved, and updating Shared Memory.",
        )
    return (f"Running {name.replace('_', ' ')}", f"Executing action on {pid}.")


def _format_tool_result(name: str, resp: Any) -> tuple[str, str]:
    """Converts raw tool response dicts into organic, human-readable outcomes."""
    data = resp if isinstance(resp, dict) else {}
    status = data.get("status", "ok")

    if status in ("error", "blocked_by_policy"):
        msg = data.get("message", "Action could not be completed.")
        hint = data.get("recovery_hint", "")
        return (
            "Blocked by Policy" if status == "blocked_by_policy" else "Action Error",
            f"{msg} {hint}".strip(),
        )

    if name == "inspect_project_cost_breakdown":
        pid = data.get("project_id", "project")
        env = data.get("env", "unknown")
        burn = data.get("hourly_burn_usd", 0)
        base = data.get("baseline_hourly_usd", 0)
        vms = [v for v in data.get("vms", []) if v.get("status") == "RUNNING"]
        bqs = [j for j in data.get("bigquery_jobs", []) if j.get("status") == "RUNNING"]
        events = data.get("approved_events", [])
        parts = [f"{pid} ({env}) is burning ${burn:.2f}/hr vs ${base:.2f}/hr baseline."]
        if vms:
            vm_desc = ", ".join(f"{v['name']} ({v['cpu_utilization_pct']}% CPU)" for v in vms)
            parts.append(f"Running VMs: {vm_desc}.")
        if bqs:
            bq_desc = ", ".join(f"{j['job_id']} ({j['tb_scanned']} TB)" for j in bqs)
            parts.append(f"Active BigQuery jobs: {bq_desc}.")
        if events:
            parts.append(f"Approved events: {', '.join(events)}.")
        return ("Cost & workload audit complete", " ".join(parts))

    if name == "check_shared_memory_rules":
        rules = data.get("learned_rules", [])
        if not rules:
            return (
                "No prior rules found",
                f"Shared Memory has no prior constraints for {data.get('project_id', 'this project')}.",
            )
        latest = rules[0].get("rule_text", "")
        return (
            f"Found {len(rules)} learned rule{'s' if len(rules) != 1 else ''}",
            f'Applying memory guidance: "{latest}"',
        )

    if name == "request_human_approval":
        risk = data.get("outage_risk", "HIGH")
        msg = data.get("message", "Queued for operator approval.")
        return (f"Paused for approval ({risk} risk)", msg)

    if name == "stop_compute_instances":
        vms = ", ".join(data.get("stopped_instances", []))
        saved = data.get("hourly_usd_saved", 0)
        return (
            "Compute VMs stopped",
            f"Stopped {vms}, saving ${saved:.2f}/hr (${saved * 24:.2f} projected over 24h).",
        )

    if name == "cancel_bigquery_job":
        job = data.get("cancelled_job_id", "job")
        saved = data.get("immediate_usd_prevented", 0)
        return (
            "BigQuery job cancelled",
            f"Cancelled {job}, preventing an estimated ${saved:.2f} in scan charges.",
        )

    if name == "apply_api_quota_throttle":
        svc = data.get("service_name", "API")
        old_rpm = data.get("old_limit_rpm", 0)
        new_rpm = data.get("new_limit_rpm", 0)
        saved = data.get("hourly_usd_saved", 0)
        return (
            "API quota throttled",
            f"Reduced {svc} from {old_rpm} to {new_rpm} RPM, saving ${saved:.2f}/hr.",
        )

    if name == "get_post_action_telemetry":
        health = data.get("health", {})
        outage = health.get("outage_detected", False)
        err = health.get("error_rate_pct", 0)
        lat = health.get("p99_latency_ms", 0)
        saved = data.get("projected_24h_usd_saved", 0)
        health_str = "OUTAGE DETECTED" if outage else "Healthy (zero outage)"
        return (
            "Post-action telemetry verified",
            f"Service status: {health_str} ({err}% errors, {lat}ms p99). Projected 24h savings: ${saved:.2f}.",
        )

    if name == "record_evaluation_and_learn":
        impact = data.get("impact_score", "—")
        saved = data.get("usd_saved", 0)
        rule_saved = data.get("rule_saved", False)
        suffix = " New self-correction rule engraved in Shared Memory." if rule_saved else ""
        return (
            "Evaluation & learning saved",
            f"Impact: {impact}/100 • Effectiveness: ${float(saved):.2f} saved.{suffix}",
        )

    return (f"Completed {name.replace('_', ' ')}", "Step finished successfully.")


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

_session_service = DatabaseSessionService(db_url=SESSION_DB_URL)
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
                    args = dict(fn.args or {})
                    if fn.name == "transfer_to_agent":
                        target = args.get("agent_name", "specialist")
                        target_label = _AGENT_LABELS.get(target, target)
                        source_label = _AGENT_LABELS.get(agent_name, agent_name)
                        memory.add_trace_event(
                            session_id,
                            agent_name,
                            "transfer",
                            f"Routed to {target_label}",
                            f"{source_label} handed control to {target_label}.",
                        )
                    else:
                        title, detail = _format_tool_call(fn.name, args)
                        memory.add_trace_event(
                            session_id,
                            agent_name,
                            "tool_call",
                            title,
                            detail,
                        )
                elif getattr(part, "function_response", None):
                    resp = part.function_response
                    if resp.name == "transfer_to_agent":
                        continue
                    title, detail = _format_tool_result(resp.name, resp.response)
                    memory.add_trace_event(
                        session_id,
                        agent_name,
                        "tool_result",
                        title,
                        detail,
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
