from __future__ import annotations

import base64
import json
import uuid
from datetime import datetime, timezone
from typing import Any

from google.adk.agents import Agent

from app.schemas import BudgetAmountType, GCPBudgetNotificationData, GCPPubSubMessage


def emit_gcp_budget_pubsub_envelope(
    project_id: str,
    budget_display_name: str,
    cost_amount: float,
    budget_amount: float,
    alert_threshold_exceeded: float | None = None,
    forecast_threshold_exceeded: float | None = None,
    billing_account_id: str = "000000-SYNTHETIC-000000",
    budget_id: str | None = None,
    message_id: str | None = None,
) -> dict[str, Any]:
    """Constructs a spec-compliant GCP Cloud Billing Budget Pub/Sub push message.

    Args:
        project_id: Synthetic GCP project ID associated with the budget alert.
        budget_display_name: Human-readable budget name (conventionally includes project_id).
        cost_amount: Current spend in USD for the billing interval.
        budget_amount: Configured budget ceiling in USD.
        alert_threshold_exceeded: Decimal threshold exceeded (e.g., 0.9 for 90%, 1.0 for 100%).
            Pass None to simulate a routine GCP status ping with no threshold crossed.
        forecast_threshold_exceeded: Optional forecasted threshold exceeded (e.g., 1.2 for 120%).
        billing_account_id: Synthetic billing account ID (never use real IDs).
        budget_id: Optional budget UUID; auto-generated if omitted.
        message_id: Optional Pub/Sub messageId; reuse an existing ID to simulate duplicate delivery.

    Returns:
        A dictionary matching the exact GCP Pub/Sub push envelope schema.
    """
    now = datetime.now(timezone.utc)
    month_start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat()

    payload = GCPBudgetNotificationData(
        budgetDisplayName=budget_display_name,
        costAmount=cost_amount,
        costIntervalStart=month_start,
        budgetAmount=budget_amount,
        budgetAmountType=BudgetAmountType.SPECIFIED_AMOUNT,
        alertThresholdExceeded=alert_threshold_exceeded,
        forecastThresholdExceeded=forecast_threshold_exceeded,
        currencyCode="USD",
    )

    encoded_data = base64.b64encode(payload.model_dump_json().encode("utf-8")).decode("utf-8")

    envelope = GCPPubSubMessage(
        messageId=message_id or f"synth-msg-{uuid.uuid4().hex[:12]}",
        publishTime=now.isoformat(),
        attributes={
            "billingAccountId": billing_account_id,
            "budgetId": budget_id or f"budget-{project_id}",
            "schemaVersion": "1.0",
            "projectId": project_id,  # Synthetic routing helper
        },
        data=encoded_data,
    )
    return envelope.model_dump()


PRESET_SCENARIOS: dict[str, dict[str, Any]] = {
    "dev_idle_gpus": {
        "project_id": "synthetic-dev-sandbox",
        "budget_display_name": "synthetic-dev-sandbox-monthly-budget",
        "cost_amount": 920.0,
        "budget_amount": 1000.0,
        "alert_threshold_exceeded": 0.9,
        "forecast_threshold_exceeded": 1.35,
    },
    "dev_runaway_bq": {
        "project_id": "synthetic-dev-sandbox",
        "budget_display_name": "synthetic-dev-sandbox-analytics-budget",
        "cost_amount": 1150.0,
        "budget_amount": 1000.0,
        "alert_threshold_exceeded": 1.0,
        "forecast_threshold_exceeded": 1.8,
    },
    "staging_llm_loop": {
        "project_id": "synthetic-staging-ai",
        "budget_display_name": "synthetic-staging-ai-vertex-budget",
        "cost_amount": 2450.0,
        "budget_amount": 2500.0,
        "alert_threshold_exceeded": 0.9,
        "forecast_threshold_exceeded": 1.6,
    },
    "prod_traffic_surge": {
        "project_id": "synthetic-prod-checkout",
        "budget_display_name": "synthetic-prod-checkout-core-budget",
        "cost_amount": 10800.0,
        "budget_amount": 10000.0,
        "alert_threshold_exceeded": 1.0,
        "forecast_threshold_exceeded": 1.25,
    },
    "noise_status_ping": {
        "project_id": "synthetic-prod-etl",
        "budget_display_name": "synthetic-prod-etl-monthly-budget",
        "cost_amount": 420.0,
        "budget_amount": 2000.0,
        "alert_threshold_exceeded": None,
        "forecast_threshold_exceeded": None,
    },
}


def build_preset_alert(scenario_key: str) -> dict[str, Any]:
    """Deterministically builds a GCP Pub/Sub envelope for a named preset scenario."""
    if scenario_key not in PRESET_SCENARIOS:
        raise ValueError(f"Unknown scenario '{scenario_key}'. Choose from: {list(PRESET_SCENARIOS)}")
    return emit_gcp_budget_pubsub_envelope(**PRESET_SCENARIOS[scenario_key])


alert_simulator_agent = Agent(
    name="gcp_alert_simulator_agent",
    model="gemini-3.8-flash",
    description="Generates authentic, synthetic GCP Cloud Billing Budget Pub/Sub alert envelopes for FinOps testing.",
    instruction=(
        "You are a GCP Cloud Billing Alert Simulator. When asked to simulate a billing alert "
        "(such as a runaway dev GPU, staging API spike, prod surge, or routine status ping), "
        "always call `emit_gcp_budget_pubsub_envelope` with realistic synthetic values. "
        "Only target these synthetic projects: synthetic-dev-sandbox, synthetic-staging-ai, "
        "synthetic-prod-checkout, synthetic-prod-etl. Never invent real GCP credentials or real billing IDs. "
        "Return the exact JSON envelope produced by the tool."
    ),
    tools=[emit_gcp_budget_pubsub_envelope],
)


if __name__ == "__main__":
    # Quick local smoke test: python -m app.simulator_agent
    sample = build_preset_alert("dev_idle_gpus")
    envelope = GCPPubSubMessage.model_validate(sample)
    print("=== Raw GCP Pub/Sub Envelope ===")
    print(json.dumps(sample, indent=2))
    print("\n=== Decoded Budget Payload ===")
    print(envelope.decode_budget_data().model_dump_json(indent=2))
