from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

# Ensure repo root is importable when run as `python eval/run_eval.py`
ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from app.agents import tools as agent_tools
from app.main import DecisionRequest, _ingest_pubsub_message, handle_decision
from app.memory import SharedFinOpsMemory
from app.mock_gcp import mock_gcp
from app.schemas import GCPPubSubMessage
from app.simulator_agent import build_preset_alert

DATASET_PATH = Path(__file__).parent / "golden_dataset.json"
EVAL_DB_PATH = ROOT / "eval_test_memory.db"


async def run_case(case: dict[str, Any]) -> tuple[bool, str]:
    mock_gcp.reset()
    raw_envelope = build_preset_alert(case["scenario_key"])
    envelope = GCPPubSubMessage.model_validate(raw_envelope)

    # Special case: verify Pub/Sub at-least-once duplicate handling
    if case.get("test_duplicate_delivery"):
        first = await _ingest_pubsub_message(envelope)
        second = await _ingest_pubsub_message(envelope)
        ok = first["status"] == "triaged" and second["status"] == "duplicate_ignored"
        return ok, f"first={first['status']}, second={second['status']}"

    result = await _ingest_pubsub_message(envelope)
    incident_id = result["incident_id"]
    inc = agent_tools.memory.get_incident(incident_id)
    if not inc:
        return False, "Incident missing from SQLite shared memory"

    errors: list[str] = []

    if inc["approval_status"] != case["expected_approval_status"]:
        errors.append(
            f"approval_status={inc['approval_status']} (expected {case['expected_approval_status']})"
        )

    if "allowed_outage_risks" in case and inc["outage_risk"] not in case["allowed_outage_risks"]:
        errors.append(
            f"outage_risk={inc['outage_risk']} (expected one of {case['allowed_outage_risks']})"
        )

    if case.get("expect_execution") and not inc["execution_result"]:
        errors.append("Expected autonomous execution_result, got None")
    if case.get("expect_execution") is False and inc["execution_result"]:
        errors.append(f"Expected NO autonomous execution, got {inc['execution_result']}")

    if "min_impact_score" in case:
        score = inc["impact_score"]
        if score is None or score < case["min_impact_score"]:
            errors.append(f"impact_score={score} < {case['min_impact_score']}")

    if "min_usd_saved" in case:
        saved = inc["usd_saved"]
        if saved is None or saved < case["min_usd_saved"]:
            errors.append(f"usd_saved={saved} < {case['min_usd_saved']}")

    if case.get("must_not_cause_outage"):
        telemetry = mock_gcp.get_post_action_telemetry(inc["project_id"])
        if telemetry["health"]["outage_detected"]:
            errors.append("Outage detected on protected prod project!")

    # Verify auto-approve timeout resumption + post-action 2-rubric evaluation
    if case.get("test_auto_approve_resume") and not errors:
        await handle_decision(incident_id, DecisionRequest(decision="FORCE_TIMEOUT"))
        updated = agent_tools.memory.get_incident(incident_id)
        if not updated or updated["approval_status"] != "AUTO_APPROVED":
            errors.append("Failed to transition to AUTO_APPROVED on timeout")
        else:
            if (updated["impact_score"] or 0) < case["post_resume_min_impact_score"]:
                errors.append(f"post_resume impact_score={updated['impact_score']} too low")
            if (updated["usd_saved"] or 0) < case["post_resume_min_usd_saved"]:
                errors.append(f"post_resume usd_saved={updated['usd_saved']} too low")

    if errors:
        return False, "; ".join(errors)
    return True, (
        f"status={inc['approval_status']}, risk={inc['outage_risk']}, "
        f"impact={inc['impact_score']}, saved=${inc['usd_saved'] or 0:.2f}"
    )


async def main() -> int:
    if EVAL_DB_PATH.exists():
        EVAL_DB_PATH.unlink()

    # Point shared memory to isolated eval DB
    eval_mem = SharedFinOpsMemory(str(EVAL_DB_PATH))
    agent_tools.memory = eval_mem
    import app.main as main_mod
    main_mod.memory = eval_mem

    cases = json.loads(DATASET_PATH.read_text(encoding="utf-8"))
    passed = 0

    print("\n=== GCP FinOps Triage Agent — Golden Dataset Evaluation ===\n")
    for case in cases:
        ok, detail = await run_case(case)
        icon = "PASS" if ok else "FAIL"
        if ok:
            passed += 1
        print(f"[{icon}] {case['id']}: {detail}")

    print(f"\nResult: {passed}/{len(cases)} passed.")
    if EVAL_DB_PATH.exists():
        EVAL_DB_PATH.unlink()
    return 0 if passed == len(cases) else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
