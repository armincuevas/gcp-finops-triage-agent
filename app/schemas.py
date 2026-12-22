from __future__ import annotations

import base64
import json
from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class BudgetAmountType(str, Enum):
    SPECIFIED_AMOUNT = "SPECIFIED_AMOUNT"
    LAST_MONTH_COST = "LAST_MONTH_COST"
    LAST_PERIODS_COST = "LAST_PERIODS_COST"


class GCPBudgetNotificationData(BaseModel):
    """Decoded JSON payload from a GCP Cloud Billing Budget Pub/Sub message."""

    budgetDisplayName: str = Field(..., description="Human-readable Cloud Billing budget name.")
    costAmount: float = Field(..., ge=0.0, description="Current spend amount in the billing interval.")
    costIntervalStart: str = Field(..., description="ISO 8601 UTC start timestamp of the billing interval.")
    budgetAmount: float = Field(..., gt=0.0, description="Configured budget ceiling.")
    budgetAmountType: BudgetAmountType = Field(
        default=BudgetAmountType.SPECIFIED_AMOUNT,
        description="Whether budgetAmount is a fixed amount or derived from prior spend.",
    )
    alertThresholdExceeded: float | None = Field(
        default=None,
        description="Decimal percent of budget crossed (e.g., 0.9 for 90%). None for routine status pings.",
    )
    forecastThresholdExceeded: float | None = Field(
        default=None,
        description="Optional decimal percent of forecasted spend crossed (e.g., 1.2 for 120%).",
    )
    currencyCode: str = Field(default="USD", description="ISO 4217 currency code.")


class GCPPubSubMessage(BaseModel):
    """Standard GCP Pub/Sub push envelope."""

    messageId: str = Field(..., description="Unique Pub/Sub message identifier for deduplication.")
    publishTime: str = Field(..., description="ISO 8601 UTC timestamp when Pub/Sub published the message.")
    attributes: dict[str, str] = Field(
        ..., description="Pub/Sub message attributes (billingAccountId, budgetId, schemaVersion)."
    )
    data: str = Field(..., description="Base64-encoded UTF-8 JSON string of GCPBudgetNotificationData.")

    def decode_budget_data(self) -> GCPBudgetNotificationData:
        raw = base64.b64decode(self.data).decode("utf-8")
        return GCPBudgetNotificationData.model_validate(json.loads(raw))


class OutageRisk(str, Enum):
    NONE = "NONE"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"


class ApprovalStatus(str, Enum):
    NOT_REQUIRED = "NOT_REQUIRED"
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    AUTO_APPROVED = "AUTO_APPROVED"
    REJECTED = "REJECTED"


class EvaluationResult(BaseModel):
    """Two-rubric post-action score produced by the Follow-Up Evaluator."""

    incident_id: str = Field(..., description="Unique FinOps incident identifier.")
    impact_score: int = Field(..., ge=0, le=100, description="100 = zero service/project impact.")
    effectiveness_usd_saved: float = Field(..., ge=0.0, description="Estimated USD saved or prevented.")
    effectiveness_pct_mitigated: float = Field(..., ge=0.0, le=100.0, description="Percent of spike mitigated.")
    learned_rule: str | None = Field(
        default=None, description="Self-correction rule to persist in shared memory."
    )
    rationale: str = Field(..., description="Concise explanation of the evaluation scores.")


# ---------------------------------------------------------------------------
# Strict Pydantic Tool Response Schemas (Tool & Interface Design)
# ---------------------------------------------------------------------------


class ToolErrorResponse(BaseModel):
    """Structured error or policy-block response with guided recovery instructions."""

    status: Literal["error", "blocked_by_policy"] = Field(
        ..., description="Error classification: 'error' for operational faults or 'blocked_by_policy' for HITL blocks."
    )
    error_code: str = Field(..., description="Machine-readable error code.")
    message: str = Field(..., description="Human-readable explanation of what failed or was blocked.")
    recovery_hint: str = Field(..., description="Actionable instruction telling the agent how to recover.")


class LearnedRuleEntry(BaseModel):
    """Single self-correction rule stored in Shared SQLite Memory."""

    rule_id: int = Field(..., description="Auto-incremented rule identifier.")
    scope_key: str = Field(..., description="Target project_id or 'global'.")
    rule_text: str = Field(..., description="Actionable policy or playbook lesson learned from prior incidents.")
    source_incident_id: str = Field(..., description="Incident ID that produced this rule.")
    confidence: float = Field(default=0.8, ge=0.0, le=1.0, description="Confidence weight of the rule.")
    created_at_utc: str = Field(..., description="ISO 8601 UTC timestamp when the rule was saved.")


class MemoryRulesResponse(BaseModel):
    """Validated output schema for `check_shared_memory_rules`."""

    status: Literal["ok"] = "ok"
    project_id: str = Field(..., description="Synthetic GCP project ID queried.")
    learned_rules: list[LearnedRuleEntry] = Field(
        default_factory=list, description="Matching project-scoped and global learned rules."
    )


class ServiceHealth(BaseModel):
    """Simulated service health metrics for a synthetic GCP project."""

    error_rate_pct: float = Field(..., ge=0.0, description="Current HTTP/RPC error rate percentage.")
    p99_latency_ms: int = Field(..., ge=0, description="Current 99th-percentile latency in milliseconds.")
    outage_detected: bool = Field(..., description="True if remediation or load caused a service outage.")


class VMInfo(BaseModel):
    """Simulated Compute Engine VM instance metadata."""

    name: str = Field(..., description="Instance name.")
    machine_type: str = Field(..., description="Compute machine type (e.g., a2-highgpu-1g).")
    status: str = Field(..., description="Instance lifecycle state (RUNNING or TERMINATED).")
    cpu_utilization_pct: float = Field(..., ge=0.0, le=100.0, description="Observed CPU utilization percentage.")
    hourly_cost_usd: float = Field(..., ge=0.0, description="Hourly compute spend in USD.")
    labels: dict[str, str] = Field(default_factory=dict, description="Resource labels (env, tier).")


class BigQueryJobInfo(BaseModel):
    """Simulated BigQuery job metadata."""

    job_id: str = Field(..., description="BigQuery job identifier.")
    user: str = Field(..., description="Synthetic principal that submitted the query.")
    status: str = Field(..., description="Job state (RUNNING or CANCELLED).")
    tb_scanned: float = Field(..., ge=0.0, description="Estimated terabytes scanned by the query.")
    estimated_cost_usd: float = Field(..., ge=0.0, description="Estimated total query cost in USD.")
    query_preview: str = Field(..., description="Truncated SQL query preview.")


class QuotaInfo(BaseModel):
    """Simulated API RPM quota configuration."""

    limit_rpm: int = Field(..., ge=0, description="Configured requests-per-minute quota limit.")
    current_rpm: int = Field(..., ge=0, description="Current live requests-per-minute consumption.")


class CostBreakdownResponse(BaseModel):
    """Validated output schema for `inspect_project_cost_breakdown`."""

    status: Literal["ok"] = "ok"
    project_id: str = Field(..., description="Synthetic GCP project ID inspected.")
    env: str = Field(..., description="Environment tier ('dev', 'staging', or 'prod').")
    owner: str = Field(..., description="Owning engineering team.")
    approved_events: list[str] = Field(
        default_factory=list, description="Active business-approved spend events (e.g., Flash Sale, ETL)."
    )
    hourly_burn_usd: float = Field(..., ge=0.0, description="Current hourly spend rate in USD.")
    baseline_hourly_usd: float = Field(..., ge=0.0, description="Expected normal hourly spend in USD.")
    health: ServiceHealth = Field(..., description="Current service health telemetry.")
    vms: list[VMInfo] = Field(default_factory=list, description="Compute Engine instances in the project.")
    bigquery_jobs: list[BigQueryJobInfo] = Field(
        default_factory=list, description="Active or recent BigQuery jobs in the project."
    )
    quotas: dict[str, QuotaInfo] = Field(
        default_factory=dict, description="Configurable API quotas keyed by service name."
    )


class ApprovalTicketResponse(BaseModel):
    """Validated output schema for `request_human_approval`."""

    status: Literal["PENDING_APPROVAL"] = "PENDING_APPROVAL"
    incident_id: str = Field(..., description="Incident ID queued for human review.")
    outage_risk: OutageRisk = Field(..., description="Classified blast-radius outage risk.")
    approval_deadline_utc: str = Field(..., description="ISO 8601 UTC deadline when auto-approval triggers.")
    message: str = Field(..., description="Human-readable confirmation of the queued HITL ticket.")


class ApprovalStatusResponse(BaseModel):
    """Validated output schema for `check_approval_status`."""

    status: Literal["ok"] = "ok"
    incident_id: str = Field(..., description="Incident ID checked.")
    approval_status: ApprovalStatus = Field(..., description="Current HITL approval state.")
    approval_deadline_utc: str | None = Field(
        default=None, description="ISO 8601 UTC auto-approve deadline if applicable."
    )


class StopInstancesResponse(BaseModel):
    """Validated output schema for `stop_compute_instances`."""

    status: Literal["ok"] = "ok"
    dry_run: bool = Field(..., description="Whether the stop operation was simulated without mutating state.")
    project_id: str = Field(..., description="Synthetic GCP project ID.")
    stopped_instances: list[str] = Field(..., description="Names of Compute Engine VMs stopped.")
    hourly_usd_saved: float = Field(..., ge=0.0, description="Hourly spend eliminated in USD.")


class CancelBigQueryJobResponse(BaseModel):
    """Validated output schema for `cancel_bigquery_job`."""

    status: Literal["ok"] = "ok"
    project_id: str = Field(..., description="Synthetic GCP project ID.")
    cancelled_job_id: str = Field(..., description="ID of the cancelled BigQuery job.")
    immediate_usd_prevented: float = Field(..., ge=0.0, description="Estimated remaining query spend prevented in USD.")


class QuotaThrottleResponse(BaseModel):
    """Validated output schema for `apply_api_quota_throttle`."""

    status: Literal["ok"] = "ok"
    project_id: str = Field(..., description="Synthetic GCP project ID.")
    service_name: str = Field(..., description="GCP API service whose RPM quota was reduced.")
    old_limit_rpm: int = Field(..., ge=0, description="Previous RPM quota limit.")
    new_limit_rpm: int = Field(..., ge=0, description="New throttled RPM quota limit.")
    hourly_usd_saved: float = Field(..., ge=0.0, description="Estimated hourly spend reduction in USD.")


class PostActionTelemetryResponse(BaseModel):
    """Validated output schema for `get_post_action_telemetry`."""

    status: Literal["ok"] = "ok"
    project_id: str = Field(..., description="Synthetic GCP project ID.")
    env: str = Field(..., description="Environment tier ('dev', 'staging', or 'prod').")
    health: ServiceHealth = Field(..., description="Post-remediation service health metrics.")
    hourly_burn_before_usd: float = Field(..., ge=0.0, description="Hourly burn rate prior to remediation.")
    hourly_burn_after_usd: float = Field(..., ge=0.0, description="Hourly burn rate after remediation.")
    projected_24h_usd_saved: float = Field(..., ge=0.0, description="Projected 24-hour USD savings.")


class EvaluationRecordedResponse(BaseModel):
    """Validated output schema for `record_evaluation_and_learn`."""

    status: Literal["ok"] = "ok"
    incident_id: str = Field(..., description="Evaluated FinOps incident ID.")
    impact_score: int = Field(..., ge=0, le=100, description="Recorded Impact score (0-100).")
    usd_saved: float = Field(..., ge=0.0, description="Recorded Effectiveness savings in USD.")
    rule_saved: bool = Field(..., description="True if a new self-correction rule was persisted to Shared Memory.")
