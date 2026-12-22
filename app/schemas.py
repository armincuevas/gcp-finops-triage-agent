import base64
import json
from datetime import datetime
from enum import Enum
from typing import Any, Literal
from pydantic import BaseModel, Field


class BudgetAmountType(str, Enum):
    SPECIFIED_AMOUNT = "SPECIFIED_AMOUNT"
    LAST_MONTH_COST = "LAST_MONTH_COST"
    LAST_PERIODS_COST = "LAST_PERIODS_COST"


class GCPBudgetNotificationData(BaseModel):
    """Decoded JSON payload from a GCP Cloud Billing Budget Pub/Sub message."""
    budgetDisplayName: str
    costAmount: float
    costIntervalStart: str
    budgetAmount: float
    budgetAmountType: BudgetAmountType = BudgetAmountType.SPECIFIED_AMOUNT
    alertThresholdExceeded: float | None = Field(
        default=None, description="Decimal percent, e.g., 0.9 for 90%"
    )
    forecastThresholdExceeded: float | None = None
    currencyCode: str = "USD"


class GCPPubSubMessage(BaseModel):
    """Standard GCP Pub/Sub push envelope."""
    messageId: str
    publishTime: str
    attributes: dict[str, str]  # billingAccountId, budgetId, schemaVersion
    data: str  # base64-encoded UTF-8 JSON string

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
    incident_id: str
    impact_score: int = Field(ge=0, le=100, description="100 = zero service/project impact")
    effectiveness_usd_saved: float = Field(ge=0.0, description="Estimated $$ saved or prevented")
    effectiveness_pct_mitigated: float = Field(ge=0.0, le=100.0)
    learned_rule: str | None = Field(
        default=None, description="Self-correction rule to persist in shared memory"
    )
    rationale: str
