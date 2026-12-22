from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.memory import SharedFinOpsMemory
from app.mock_gcp import mock_gcp
from app.observability import log_intent, log_outcome, traced_operation

memory = SharedFinOpsMemory()


def check_shared_memory_rules(project_id: str) -> dict[str, Any]:
    """Retrieves past learned self-correction rules for a project and global FinOps policies.

    Args:
        project_id: Synthetic GCP project ID (e.g., 'synthetic-prod-checkout').

    Returns:
        Dictionary containing matching learned rules from shared SQLite memory.
    """
    with traced_operation("tool.check_shared_memory_rules", {"project_id": project_id}):
        rules = memory.get_learned_rules(scope_key=project_id)
        return {"status": "ok", "project_id": project_id, "learned_rules": rules}


def inspect_project_cost_breakdown(project_id: str, incident_id: str) -> dict[str, Any]:
    """Inspects a project's live burn rate, running VMs, BigQuery jobs, quotas, and approved events.

    Args:
        project_id: Target synthetic GCP project ID.
        incident_id: Current FinOps incident identifier for tracing.
    """
    with traced_operation("tool.inspect_project_cost_breakdown", {"project_id": project_id}):
        log_intent("investigator", incident_id, "inspect_project_cost_breakdown", {"project_id": project_id})
        res = mock_gcp.inspect_project_cost_breakdown(project_id)
        log_outcome("investigator", incident_id, "inspect_project_cost_breakdown", res["status"], {"env": res.get("env")})
        return res


def request_human_approval(
    incident_id: str,
    project_id: str,
    root_cause: str,
    proposed_action: str,
    outage_risk: str,
    timeout_minutes: int = 15,
) -> dict[str, Any]:
    """Creates a HITL approval ticket with an auto-approve deadline for outage-risk actions.

    Args:
        incident_id: Current FinOps incident identifier.
        project_id: Synthetic GCP project ID.
        root_cause: Concise explanation of why spend spiked.
        proposed_action: Exact remediation command/action awaiting human approval.
        outage_risk: One of MEDIUM, HIGH, or CRITICAL.
        timeout_minutes: Minutes until auto-approval triggers (15 for staging/dev-cluster, 30 for prod).
    """
    with traced_operation("tool.request_human_approval", {"incident_id": incident_id, "outage_risk": outage_risk}):
        deadline = (datetime.now(timezone.utc) + timedelta(minutes=timeout_minutes)).isoformat()
        log_intent("gatekeeper", incident_id, "request_human_approval", {"proposed_action": proposed_action, "timeout_minutes": timeout_minutes})

        existing = memory.get_incident(incident_id)
        if not existing:
            return {
                "status": "error",
                "error_code": "INCIDENT_NOT_FOUND",
                "message": f"Incident '{incident_id}' is not registered in shared memory.",
                "recovery_hint": "Ensure the webhook registered the incident before requesting approval.",
            }

        memory.upsert_incident(
            incident_id=incident_id,
            pubsub_message_id=existing["pubsub_message_id"],
            project_id=project_id,
            budget_name=existing["budget_name"],
            cost_amount=existing["cost_amount"],
            budget_amount=existing["budget_amount"],
            threshold=existing["threshold"],
            root_cause=root_cause,
            proposed_action=proposed_action,
            outage_risk=outage_risk,
            approval_status="PENDING",
            approval_deadline_utc=deadline,
        )
        res = {
            "status": "PENDING_APPROVAL",
            "incident_id": incident_id,
            "outage_risk": outage_risk,
            "approval_deadline_utc": deadline,
            "message": f"Queued for human approval in UI. Auto-approves in {timeout_minutes} minutes if untouched.",
        }
        log_outcome("gatekeeper", incident_id, "request_human_approval", "PENDING", res)
        return res


def check_approval_status(incident_id: str) -> dict[str, Any]:
    """Checks whether a pending HITL incident has been APPROVED, AUTO_APPROVED, or REJECTED."""
    incident = memory.get_incident(incident_id)
    if not incident:
        return {"status": "error", "message": f"Incident '{incident_id}' not found."}
    return {
        "status": "ok",
        "incident_id": incident_id,
        "approval_status": incident["approval_status"],
        "approval_deadline_utc": incident["approval_deadline_utc"],
    }


def _require_approval_if_risky(incident_id: str, project_id: str, action_desc: str) -> dict[str, Any] | None:
    """Hard guardrail: blocks outage-risk actions unless APPROVED or AUTO_APPROVED in SQLite."""
    project = mock_gcp.inspect_project_cost_breakdown(project_id)
    if project.get("env") in ("staging", "prod"):
        incident = memory.get_incident(incident_id)
        status = incident["approval_status"] if incident else "MISSING"
        if status not in ("APPROVED", "AUTO_APPROVED"):
            return {
                "status": "blocked_by_policy",
                "error_code": "APPROVAL_REQUIRED",
                "message": f"Blocked '{action_desc}' on {project['env']} project '{project_id}' (approval_status={status}).",
                "recovery_hint": "Call `request_human_approval` via the Gatekeeper and pause execution until approved or deadline expires.",
            }
    return None


def stop_compute_instances(incident_id: str, project_id: str, instance_names: list[str]) -> dict[str, Any]:
    """Stops Compute Engine VMs. Autonomous for idle dev VMs; requires HITL approval for staging/prod."""
    with traced_operation("tool.stop_compute_instances", {"incident_id": incident_id, "project_id": project_id}):
        log_intent("executor", incident_id, "stop_compute_instances", {"project_id": project_id, "instances": instance_names})
        blocked = _require_approval_if_risky(incident_id, project_id, f"stop VMs {instance_names}")
        if blocked:
            log_outcome("executor", incident_id, "stop_compute_instances", "blocked_by_policy", blocked)
            return blocked

        res = mock_gcp.stop_compute_instances(project_id, instance_names)
        memory.record_execution_and_evaluation(incident_id, execution_result=json.dumps(res))
        log_outcome("executor", incident_id, "stop_compute_instances", res["status"], res)
        return res


def cancel_bigquery_job(incident_id: str, project_id: str, job_id: str) -> dict[str, Any]:
    """Cancels a runaway BigQuery job. Autonomous in dev; requires HITL approval in staging/prod."""
    with traced_operation("tool.cancel_bigquery_job", {"incident_id": incident_id, "job_id": job_id}):
        log_intent("executor", incident_id, "cancel_bigquery_job", {"project_id": project_id, "job_id": job_id})
        blocked = _require_approval_if_risky(incident_id, project_id, f"cancel BigQuery job {job_id}")
        if blocked:
            log_outcome("executor", incident_id, "cancel_bigquery_job", "blocked_by_policy", blocked)
            return blocked

        res = mock_gcp.cancel_bigquery_job(project_id, job_id)
        memory.record_execution_and_evaluation(incident_id, execution_result=json.dumps(res))
        log_outcome("executor", incident_id, "cancel_bigquery_job", res["status"], res)
        return res


def apply_api_quota_throttle(
    incident_id: str, project_id: str, service_name: str, reduction_pct: int
) -> dict[str, Any]:
    """Throttles a GCP API quota by reduction_pct (10-90%). Requires HITL approval in staging/prod."""
    with traced_operation("tool.apply_api_quota_throttle", {"incident_id": incident_id, "service": service_name}):
        log_intent("executor", incident_id, "apply_api_quota_throttle", {"project_id": project_id, "reduction_pct": reduction_pct})
        blocked = _require_approval_if_risky(incident_id, project_id, f"throttle {service_name} by {reduction_pct}%")
        if blocked:
            log_outcome("executor", incident_id, "apply_api_quota_throttle", "blocked_by_policy", blocked)
            return blocked

        res = mock_gcp.apply_api_quota_throttle(project_id, service_name, reduction_pct)
        memory.record_execution_and_evaluation(incident_id, execution_result=json.dumps(res))
        log_outcome("executor", incident_id, "apply_api_quota_throttle", res["status"], res)
        return res


def get_post_action_telemetry(incident_id: str, project_id: str) -> dict[str, Any]:
    """Fetches post-remediation health (outage/latency/errors) and 24h projected savings for evaluation."""
    with traced_operation("tool.get_post_action_telemetry", {"incident_id": incident_id, "project_id": project_id}):
        return mock_gcp.get_post_action_telemetry(project_id)


def record_evaluation_and_learn(
    incident_id: str,
    project_id: str,
    impact_score: int,
    usd_saved: float,
    learned_rule: str | None = None,
) -> dict[str, Any]:
    """Persists the 2-rubric evaluation score (IMPACT + EFFECTIVENESS) and optional self-correction rule.

    Args:
        incident_id: Incident being evaluated.
        project_id: Scope key for storing the learned rule (or 'global').
        impact_score: 0-100 score where 100 = zero outage/latency impact.
        usd_saved: Estimated USD saved or prevented.
        learned_rule: Optional rule to guide future triage (e.g., 'Never throttle prod > 40%').
    """
    with traced_operation("tool.record_evaluation_and_learn", {"incident_id": incident_id, "impact_score": impact_score}):
        log_intent("evaluator", incident_id, "record_evaluation_and_learn", {"impact_score": impact_score, "usd_saved": usd_saved})
        memory.record_execution_and_evaluation(
            incident_id=incident_id, impact_score=impact_score, usd_saved=usd_saved
        )
        if learned_rule:
            memory.add_learned_rule(scope_key=project_id, rule_text=learned_rule, source_incident_id=incident_id)
            memory.consolidate_rules()
        res = {"status": "ok", "incident_id": incident_id, "impact_score": impact_score, "usd_saved": usd_saved, "rule_saved": bool(learned_rule)}
        log_outcome("evaluator", incident_id, "record_evaluation_and_learn", "ok", res)
        return res
