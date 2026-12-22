from __future__ import annotations

import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates
from pydantic import BaseModel

from app.agents.supervisor import resume_approved_incident, run_finops_triage
from app.agents.tools import memory
from app.mock_gcp import mock_gcp
from app.observability import log, log_intent, log_outcome, traced_operation
from app.schemas import GCPPubSubMessage
from app.simulator_agent import PRESET_SCENARIOS, build_preset_alert, generate_ai_alert

TEMPLATES_DIR = Path(__file__).parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

POLL_INTERVAL_SECONDS = int(os.getenv("APPROVAL_POLL_SECONDS", "10"))

# Tracks incidents currently being processed by background agent tasks for live UI polling
active_incidents: set[str] = set()


class DecisionRequest(BaseModel):
    decision: Literal["APPROVE", "REJECT", "FORCE_TIMEOUT"]


class ChaosAlertRequest(BaseModel):
    prompt: str | None = None


async def _run_triage_task(incident_id: str, project_id: str, decoded_alert: dict[str, Any]) -> str:
    """Executes FinOps Supervisor triage and tracks active state for live UI updates."""
    active_incidents.add(incident_id)
    try:
        memory.add_trace_event(
            incident_id,
            "finops_supervisor",
            "thought",
            "Alert received from Pub/Sub",
            (
                f"Starting triage for {project_id} "
                f"(spend=${decoded_alert['costAmount']:.2f} vs budget=${decoded_alert['budgetAmount']:.2f})."
            ),
        )
        return await run_finops_triage(
            incident_id=incident_id,
            project_id=project_id,
            decoded_alert=decoded_alert,
        )
    except Exception as exc:  # noqa: BLE001
        log.error(f"Triage error for {incident_id}: {exc}")
        memory.add_trace_event(incident_id, "finops_supervisor", "final", "Triage Error", str(exc))
        raise
    finally:
        active_incidents.discard(incident_id)


async def _resume_incident_task(
    incident_id: str, project_id: str, proposed_action: str, approval_status: str
) -> str:
    """Resumes an approved/auto-approved incident and tracks active state for live UI updates."""
    active_incidents.add(incident_id)
    try:
        memory.add_trace_event(
            incident_id,
            "policy_hitl_gatekeeper",
            "transfer",
            f"Approval granted ({approval_status})",
            f"Handing off to Executor for: {proposed_action}",
        )
        return await resume_approved_incident(
            incident_id=incident_id,
            project_id=project_id,
            proposed_action=proposed_action,
            approval_status=approval_status,
        )
    except Exception as exc:  # noqa: BLE001
        log.error(f"Resume error for {incident_id}: {exc}")
        memory.add_trace_event(incident_id, "remediation_executor", "final", "Execution Error", str(exc))
        raise
    finally:
        active_incidents.discard(incident_id)


async def _process_expired_approvals() -> None:
    """Finds PENDING incidents past their deadline, marks AUTO_APPROVED, and resumes execution."""
    expired = memory.get_expired_pending_approvals()
    for inc in expired:
        incident_id = inc["incident_id"]
        if incident_id in active_incidents:
            continue
        project_id = inc["project_id"]
        proposed_action = inc["proposed_action"]

        log_intent(
            "deadline_worker",
            incident_id,
            "auto_approve_expired_hitl",
            {"project_id": project_id, "deadline_utc": inc["approval_deadline_utc"]},
        )
        memory.set_approval_status(incident_id, "AUTO_APPROVED")
        summary = await _resume_incident_task(
            incident_id=incident_id,
            project_id=project_id,
            proposed_action=proposed_action,
            approval_status="AUTO_APPROVED",
        )
        log_outcome(
            "deadline_worker",
            incident_id,
            "auto_approve_expired_hitl",
            "AUTO_APPROVED",
            {"summary_preview": summary[:240]},
        )


async def _auto_approve_loop() -> None:
    """Background worker that enforces HITL auto-approve deadlines."""
    while True:
        try:
            await _process_expired_approvals()
        except Exception as exc:  # noqa: BLE001
            log.error(f"Auto-approve worker error: {exc}")
        await asyncio.sleep(POLL_INTERVAL_SECONDS)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    worker_task = asyncio.create_task(_auto_approve_loop())
    log.info("Started FinOps HITL auto-approve background worker.")
    try:
        yield
    finally:
        worker_task.cancel()
        try:
            await worker_task
        except asyncio.CancelledError:
            pass


app = FastAPI(title="Armand's FinOps Triage", lifespan=lifespan)


async def _ingest_pubsub_message(
    envelope: GCPPubSubMessage, run_in_background: bool = False
) -> dict[str, Any]:
    """Shared ingestion path for real GCP Pub/Sub pushes, presets, and AI chaos alerts."""
    with traced_operation("webhook.ingest_pubsub", {"message_id": envelope.messageId}):
        if memory.is_duplicate_message(envelope.messageId):
            log.info(f"Duplicate Pub/Sub message ignored: {envelope.messageId}")
            return {"status": "duplicate_ignored", "messageId": envelope.messageId}

        decoded = envelope.decode_budget_data()
        project_id = envelope.attributes.get("projectId") or decoded.budgetDisplayName.split("-monthly")[0]
        incident_id = f"inc-{uuid.uuid4().hex[:8]}"

        memory.upsert_incident(
            incident_id=incident_id,
            pubsub_message_id=envelope.messageId,
            project_id=project_id,
            budget_name=decoded.budgetDisplayName,
            cost_amount=decoded.costAmount,
            budget_amount=decoded.budgetAmount,
            threshold=decoded.alertThresholdExceeded,
            approval_status="NOT_REQUIRED",
        )

        decoded_dict = decoded.model_dump()
        if run_in_background:
            active_incidents.add(incident_id)
            asyncio.create_task(_run_triage_task(incident_id, project_id, decoded_dict))
            return {
                "status": "running",
                "incident_id": incident_id,
                "project_id": project_id,
            }

        summary = await _run_triage_task(incident_id, project_id, decoded_dict)
        return {
            "status": "triaged",
            "incident_id": incident_id,
            "project_id": project_id,
            "summary": summary,
        }


@app.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={"scenarios": list(PRESET_SCENARIOS.keys())},
    )


@app.get("/healthz")
async def healthz() -> dict[str, str]:
    return {"status": "ok", "time_utc": datetime.now(timezone.utc).isoformat()}


@app.get("/api/state")
async def get_state() -> dict[str, Any]:
    return {
        "incidents": memory.list_incidents(limit=30),
        "learned_rules": memory.get_learned_rules(),
        "scenarios": list(PRESET_SCENARIOS.keys()),
        "active_incidents": list(active_incidents),
    }


@app.get("/api/incidents/{incident_id}/trace")
async def get_incident_trace(incident_id: str) -> dict[str, Any]:
    incident = memory.get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    return {
        "incident": incident,
        "events": memory.get_trace_events(incident_id),
        "is_running": incident_id in active_incidents,
    }


@app.post("/pubsub/push")
async def pubsub_push(request: Request) -> dict[str, Any]:
    """Handles standard GCP Pub/Sub push payloads ({'message': {...}}) or raw envelopes."""
    body = await request.json()
    raw_msg = body.get("message", body)
    envelope = GCPPubSubMessage.model_validate(raw_msg)
    return await _ingest_pubsub_message(envelope, run_in_background=False)


@app.post("/api/simulate/{scenario_key}")
async def simulate_alert(scenario_key: str, background: bool = False) -> dict[str, Any]:
    if scenario_key not in PRESET_SCENARIOS:
        raise HTTPException(status_code=400, detail=f"Unknown scenario: {scenario_key}")
    raw_envelope = build_preset_alert(scenario_key)
    envelope = GCPPubSubMessage.model_validate(raw_envelope)
    return await _ingest_pubsub_message(envelope, run_in_background=background)


@app.post("/api/simulate-ai")
async def simulate_ai_alert(
    req: ChaosAlertRequest | None = None, background: bool = False
) -> dict[str, Any]:
    """Invokes the AI Simulator Agent to generate a novel GCP Pub/Sub alert and triage it."""
    user_prompt = req.prompt if req else None
    raw_envelope = await generate_ai_alert(user_prompt=user_prompt)
    envelope = GCPPubSubMessage.model_validate(raw_envelope)
    return await _ingest_pubsub_message(envelope, run_in_background=background)


@app.post("/api/incidents/{incident_id}/decision")
async def handle_decision(
    incident_id: str, req: DecisionRequest, background: bool = False
) -> dict[str, Any]:
    incident = memory.get_incident(incident_id)
    if not incident:
        raise HTTPException(status_code=404, detail="Incident not found")
    if incident["approval_status"] != "PENDING":
        raise HTTPException(
            status_code=400,
            detail=f"Incident is already '{incident['approval_status']}', not PENDING.",
        )

    if req.decision == "REJECT":
        memory.set_approval_status(incident_id, "REJECTED")
        memory.add_trace_event(
            incident_id,
            "policy_hitl_gatekeeper",
            "final",
            "Human Rejected Action",
            f"Operator rejected '{incident['proposed_action']}'. Saving guardrail to shared memory.",
        )
        memory.add_learned_rule(
            scope_key=incident["project_id"],
            rule_text=(
                f"Human rejected '{incident['proposed_action']}' on {incident['project_id']}; "
                "prefer safer action next time."
            ),
            source_incident_id=incident_id,
        )
        return {"status": "REJECTED", "incident_id": incident_id}

    new_status = "APPROVED" if req.decision == "APPROVE" else "AUTO_APPROVED"
    memory.set_approval_status(incident_id, new_status)

    if background:
        active_incidents.add(incident_id)
        asyncio.create_task(
            _resume_incident_task(
                incident_id=incident_id,
                project_id=incident["project_id"],
                proposed_action=incident["proposed_action"],
                approval_status=new_status,
            )
        )
        return {"status": new_status, "incident_id": incident_id, "running": True}

    summary = await _resume_incident_task(
        incident_id=incident_id,
        project_id=incident["project_id"],
        proposed_action=incident["proposed_action"],
        approval_status=new_status,
    )
    return {"status": new_status, "incident_id": incident_id, "summary": summary}


@app.post("/api/reset")
async def reset_mock_environment() -> dict[str, str]:
    mock_gcp.reset()
    return {"status": "reset_complete"}
