from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

from app.memory import SharedFinOpsMemory
from app.mock_gcp import mock_gcp
from app.observability import log_intent, log_outcome, traced_operation
from app.schemas import (
    ApprovalStatus,
    ApprovalStatusResponse,
    ApprovalTicketResponse,
    CancelBigQueryJobResponse,
    CostBreakdownResponse,
    EvaluationRecordedResponse,
    LearnedRuleEntry,
    MemoryRulesResponse,
    OutageRisk,
    PostActionTelemetryResponse,
    QuotaThrottleResponse,
    StopInstancesResponse,
    ToolErrorResponse,
)

memory = SharedFinOpsMemory()


def check_shared_memory_rules(project_id: str) -> dict[str, Any]:
    """Retrieves past learned self-correction rules for a project and global FinOps policies.

    Args:
        project_id: Synthetic GCP project ID to query (e.g., 'synthetic-prod-checkout').

    Returns:
        JSON-serialized `MemoryRulesResponse` containing matching project-scoped and global rules.
    """
    with traced_operation("tool.check_shared_memory_rules", {"project_id": project_id}):
        raw_rules = memory.get_learned_rules(scope_key=project_id)
        validated = MemoryRulesResponse(
            project_id=project_id,
            learned_rules=[LearnedRuleEntry.model_validate(r) for r in raw_rules],
        )
        return validated.model_dump(mode="json")


def inspect_project_cost_breakdown(project_id: str, incident_id: str) -> dict[str, Any]:
    """Inspects a project's live burn rate, running VMs, BigQuery jobs, quotas, and approved events.

    Args:
        project_id: Target synthetic GCP project ID to inspect.
        incident_id: Current FinOps incident identifier used for audit logging and tracing.

    Returns:
        JSON-serialized `CostBreakdownResponse` on success, or `ToolErrorResponse` with a recovery hint.
    """
    with traced_operation("tool.inspect_project_cost_breakdown", {"project_id": project_id}):
        log_intent("investigator", incident_id, "inspect_project_cost_breakdown", {"project_id": project_id})
        raw = mock_gcp.inspect_project_cost_breakdown(project_id)
        if raw.get("status") != "ok":
            err = ToolErrorResponse.model_validate(raw)
            log_outcome("investigator", incident_id, "inspect_project_cost_breakdown", err.status, err.model_dump(mode="json"))
            return err.model_dump(mode="json")

        validated = CostBreakdownResponse.model_validate(raw)
        log_outcome("investigator", incident_id, "inspect_project_cost_breakdown", "ok", {"env": validated.env})
        return validated.model_dump(mode="json")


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
        incident_id: Current FinOps incident identifier registered in Shared Memory.
        project_id: Synthetic GCP project ID affected by the proposed remediation.
        root_cause: Concise explanation of why spend spiked.
        proposed_action: Exact remediation command or action awaiting human operator approval.
        outage_risk: Blast-radius risk classification; must be one of 'MEDIUM', 'HIGH', or 'CRITICAL'.
        timeout_minutes: Minutes until auto-approval triggers if untouched (15 for staging, 30 for prod).

    Returns:
        JSON-serialized `ApprovalTicketResponse` with the deadline timestamp, or `ToolErrorResponse` on error.
    """
    with traced_operation("tool.request_human_approval", {"incident_id": incident_id, "outage_risk": outage_risk}):
        log_intent(
            "gatekeeper",
            incident_id,
            "request_human_approval",
            {"proposed_action": proposed_action, "timeout_minutes": timeout_minutes},
        )

        try:
            validated_risk = OutageRisk(outage_risk.upper())
        except ValueError:
            err = ToolErrorResponse(
                status="error",
                error_code="INVALID_OUTAGE_RISK",
                message=f"Invalid outage_risk '{outage_risk}'.",
                recovery_hint="Retry with one of: NONE, MEDIUM, HIGH, CRITICAL.",
            )
            log_outcome("gatekeeper", incident_id, "request_human_approval", err.status, err.model_dump(mode="json"))
            return err.model_dump(mode="json")

        existing = memory.get_incident(incident_id)
        if not existing:
            err = ToolErrorResponse(
                status="error",
                error_code="INCIDENT_NOT_FOUND",
                message=f"Incident '{incident_id}' is not registered in shared memory.",
                recovery_hint="Ensure the webhook registered the incident before requesting approval.",
            )
            log_outcome("gatekeeper", incident_id, "request_human_approval", err.status, err.model_dump(mode="json"))
            return err.model_dump(mode="json")

        deadline = (datetime.now(timezone.utc) + timedelta(minutes=timeout_minutes)).isoformat()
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
            outage_risk=validated_risk.value,
            approval_status=ApprovalStatus.PENDING.value,
            approval_deadline_utc=deadline,
        )

        validated = ApprovalTicketResponse(
            incident_id=incident_id,
            outage_risk=validated_risk,
            approval_deadline_utc=deadline,
            message=f"Queued for human approval in UI. Auto-approves in {timeout_minutes} minutes if untouched.",
        )
        payload = validated.model_dump(mode="json")
        log_outcome("gatekeeper", incident_id, "request_human_approval", "PENDING", payload)
        return payload


def check_approval_status(incident_id: str) -> dict[str, Any]:
    """Checks whether a pending HITL incident has been APPROVED, AUTO_APPROVED, or REJECTED.

    Args:
        incident_id: FinOps incident identifier to look up in Shared Memory.

    Returns:
        JSON-serialized `ApprovalStatusResponse` on success, or `ToolErrorResponse` if not found.
    """
    with traced_operation("tool.check_approval_status", {"incident_id": incident_id}):
        incident = memory.get_incident(incident_id)
        if not incident:
            err = ToolErrorResponse(
                status="error",
                error_code="INCIDENT_NOT_FOUND",
                message=f"Incident '{incident_id}' not found in shared memory.",
                recovery_hint="Verify the incident_id from the incoming alert prompt and retry.",
            )
            return err.model_dump(mode="json")

        validated = ApprovalStatusResponse(
            incident_id=incident_id,
            approval_status=ApprovalStatus(incident["approval_status"]),
            approval_deadline_utc=incident["approval_deadline_utc"],
        )
        return validated.model_dump(mode="json")


def _require_approval_if_risky(incident_id: str, project_id: str, action_desc: str) -> ToolErrorResponse | None:
    """Hard guardrail: blocks outage-risk actions unless APPROVED or AUTO_APPROVED in SQLite."""
    project = mock_gcp.inspect_project_cost_breakdown(project_id)
    if project.get("env") in ("staging", "prod"):
        incident = memory.get_incident(incident_id)
        status = incident["approval_status"] if incident else "MISSING"
        if status not in (ApprovalStatus.APPROVED.value, ApprovalStatus.AUTO_APPROVED.value):
            return ToolErrorResponse(
                status="blocked_by_policy",
                error_code="APPROVAL_REQUIRED",
                message=f"Blocked '{action_desc}' on {project['env']} project '{project_id}' (approval_status={status}).",
                recovery_hint=(
                    "Call `request_human_approval` via the Gatekeeper and pause execution "
                    "until approved or the auto-approve deadline expires."
                ),
            )
    return None


def stop_compute_instances(incident_id: str, project_id: str, instance_names: list[str]) -> dict[str, Any]:
    """Stops Compute Engine VMs to halt compute spend. Autonomous in dev; requires HITL in staging/prod.

    Args:
        incident_id: Current FinOps incident identifier for policy verification and tracing.
        project_id: Synthetic GCP project ID hosting the target VMs.
        instance_names: Exact list of Compute Engine instance names to stop.

    Returns:
        JSON-serialized `StopInstancesResponse` on success, or `ToolErrorResponse` if blocked or invalid.
    """
    with traced_operation("tool.stop_compute_instances", {"incident_id": incident_id, "project_id": project_id}):
        log_intent("executor", incident_id, "stop_compute_instances", {"project_id": project_id, "instances": instance_names})
        blocked = _require_approval_if_risky(incident_id, project_id, f"stop VMs {instance_names}")
        if blocked:
            payload = blocked.model_dump(mode="json")
            log_outcome("executor", incident_id, "stop_compute_instances", blocked.status, payload)
            return payload

        raw = mock_gcp.stop_compute_instances(project_id, instance_names)
        if raw.get("status") != "ok":
            err = ToolErrorResponse.model_validate(raw)
            payload = err.model_dump(mode="json")
            log_outcome("executor", incident_id, "stop_compute_instances", err.status, payload)
            return payload

        validated = StopInstancesResponse.model_validate(raw)
        payload = validated.model_dump(mode="json")
        memory.record_execution_and_evaluation(incident_id, execution_result=json.dumps(payload))
        log_outcome("executor", incident_id, "stop_compute_instances", "ok", payload)
        return payload


def cancel_bigquery_job(incident_id: str, project_id: str, job_id: str) -> dict[str, Any]:
    """Cancels a runaway BigQuery job to prevent query scan spend. Autonomous in dev; requires HITL in staging/prod.

    Args:
        incident_id: Current FinOps incident identifier for policy verification and tracing.
        project_id: Synthetic GCP project ID running the BigQuery job.
        job_id: Exact BigQuery job ID to cancel (e.g., 'bqjob_dev_runaway_991').

    Returns:
        JSON-serialized `CancelBigQueryJobResponse` on success, or `ToolErrorResponse` if blocked or invalid.
    """
    with traced_operation("tool.cancel_bigquery_job", {"incident_id": incident_id, "job_id": job_id}):
        log_intent("executor", incident_id, "cancel_bigquery_job", {"project_id": project_id, "job_id": job_id})
        blocked = _require_approval_if_risky(incident_id, project_id, f"cancel BigQuery job {job_id}")
        if blocked:
            payload = blocked.model_dump(mode="json")
            log_outcome("executor", incident_id, "cancel_bigquery_job", blocked.status, payload)
            return payload

        raw = mock_gcp.cancel_bigquery_job(project_id, job_id)
        if raw.get("status") != "ok":
            err = ToolErrorResponse.model_validate(raw)
            payload = err.model_dump(mode="json")
            log_outcome("executor", incident_id, "cancel_bigquery_job", err.status, payload)
            return payload

        validated = CancelBigQueryJobResponse.model_validate(raw)
        payload = validated.model_dump(mode="json")
        memory.record_execution_and_evaluation(incident_id, execution_result=json.dumps(payload))
        log_outcome("executor", incident_id, "cancel_bigquery_job", "ok", payload)
        return payload


def apply_api_quota_throttle(
    incident_id: str, project_id: str, service_name: str, reduction_pct: int
) -> dict[str, Any]:
    """Reduces a GCP API service's RPM quota by reduction_pct (10-90%). Requires HITL approval in staging/prod.

    Args:
        incident_id: Current FinOps incident identifier for policy verification and tracing.
        project_id: Synthetic GCP project ID whose API quota will be throttled.
        service_name: Target API service name (e.g., 'aiplatform.googleapis.com').
        reduction_pct: Percentage reduction to apply to the RPM limit (must be between 10 and 90).

    Returns:
        JSON-serialized `QuotaThrottleResponse` on success, or `ToolErrorResponse` if blocked or invalid.
    """
    with traced_operation("tool.apply_api_quota_throttle", {"incident_id": incident_id, "service": service_name}):
        log_intent("executor", incident_id, "apply_api_quota_throttle", {"project_id": project_id, "reduction_pct": reduction_pct})
        blocked = _require_approval_if_risky(incident_id, project_id, f"throttle {service_name} by {reduction_pct}%")
        if blocked:
            payload = blocked.model_dump(mode="json")
            log_outcome("executor", incident_id, "apply_api_quota_throttle", blocked.status, payload)
            return payload

        raw = mock_gcp.apply_api_quota_throttle(project_id, service_name, reduction_pct)
        if raw.get("status") != "ok":
            err = ToolErrorResponse.model_validate(raw)
            payload = err.model_dump(mode="json")
            log_outcome("executor", incident_id, "apply_api_quota_throttle", err.status, payload)
            return payload

        validated = QuotaThrottleResponse.model_validate(raw)
        payload = validated.model_dump(mode="json")
        memory.record_execution_and_evaluation(incident_id, execution_result=json.dumps(payload))
        log_outcome("executor", incident_id, "apply_api_quota_throttle", "ok", payload)
        return payload


def get_post_action_telemetry(incident_id: str, project_id: str) -> dict[str, Any]:
    """Fetches post-remediation health (outage, error rate, p99 latency) and 24h projected savings.

    Args:
        incident_id: FinOps incident identifier being evaluated.
        project_id: Synthetic GCP project ID to query for post-action telemetry.

    Returns:
        JSON-serialized `PostActionTelemetryResponse` on success, or `ToolErrorResponse` if not found.
    """
    with traced_operation("tool.get_post_action_telemetry", {"incident_id": incident_id, "project_id": project_id}):
        raw = mock_gcp.get_post_action_telemetry(project_id)
        if raw.get("status") != "ok":
            return ToolErrorResponse.model_validate(raw).model_dump(mode="json")
        return PostActionTelemetryResponse.model_validate(raw).model_dump(mode="json")


def record_evaluation_and_learn(
    incident_id: str,
    project_id: str,
    impact_score: int,
    usd_saved: float,
    learned_rule: str | None = None,
) -> dict[str, Any]:
    """Persists the 2-rubric evaluation score (IMPACT + EFFECTIVENESS) and optional self-correction rule.

    Args:
        incident_id: FinOps incident identifier being evaluated.
        project_id: Scope key for storing the learned rule (target project_id or 'global').
        impact_score: Integer score from 0 to 100 where 100 means zero outage or latency degradation.
        usd_saved: Non-negative estimated USD saved or runaway spend prevented.
        learned_rule: Optional concise rule to guide future triage (e.g., 'Never throttle prod > 40%').

    Returns:
        JSON-serialized `EvaluationRecordedResponse` confirming persistence, or `ToolErrorResponse` on validation error.
    """
    with traced_operation("tool.record_evaluation_and_learn", {"incident_id": incident_id, "impact_score": impact_score}):
        log_intent("evaluator", incident_id, "record_evaluation_and_learn", {"impact_score": impact_score, "usd_saved": usd_saved})
        if not 0 <= impact_score <= 100 or usd_saved < 0:
            err = ToolErrorResponse(
                status="error",
                error_code="INVALID_EVALUATION_SCORE",
                message=f"Invalid score values: impact_score={impact_score}, usd_saved={usd_saved}.",
                recovery_hint="Ensure impact_score is between 0 and 100 and usd_saved is >= 0.0.",
            )
            payload = err.model_dump(mode="json")
            log_outcome("evaluator", incident_id, "record_evaluation_and_learn", err.status, payload)
            return payload

        memory.record_execution_and_evaluation(
            incident_id=incident_id, impact_score=impact_score, usd_saved=usd_saved
        )
        if learned_rule:
            memory.add_learned_rule(scope_key=project_id, rule_text=learned_rule, source_incident_id=incident_id)
            memory.consolidate_rules()

        validated = EvaluationRecordedResponse(
            incident_id=incident_id,
            impact_score=impact_score,
            usd_saved=usd_saved,
            rule_saved=bool(learned_rule),
        )
        payload = validated.model_dump(mode="json")
        log_outcome("evaluator", incident_id, "record_evaluation_and_learn", "ok", payload)
        return payload
