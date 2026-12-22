# GCP FinOps Billing Alert Triage Agent

An enterprise-grade, Supervisor-led **Google Cloud FinOps Agent** built with **ADK-Python**, **FastAPI**, **SQLite Shared Memory**, and **Cloud Run**. It ingests spec-compliant **GCP Cloud Billing Budget Pub/Sub notifications**, investigates root causes, enforces an **outage-risk Human-in-the-Loop (HITL) policy with auto-approve deadlines**, executes safe remediations, and **self-corrects** via a 2-rubric Follow-Up Evaluator (**Impact** + **Effectiveness**).

> **Security & Data Notice:** This repository uses **100% synthetic data** (`synthetic-dev-sandbox`, `synthetic-staging-ai`, `synthetic-prod-checkout`, `synthetic-prod-etl`, and synthetic billing ID `000000-SYNTHETIC-000000`). No real GCP credentials, billing accounts, project IDs, or internal URLs are included.

---

## Architecture Overview

```text
GCP Cloud Billing Pub/Sub Envelope (or Alert Simulator Agent)
                        │
                        ▼
           ┌─────────────────────────┐
           │   FastAPI Webhook & UI  │ ◄──► Background HITL Auto-Approve Worker
           └────────────┬────────────┘
                        │  (Idempotency / Deduplication Check)
                        ▼
         ┌──────────────────────────────┐
         │   1. FinOps Supervisor       │  (Noise Filter + Dynamic Routing)
         └──────┬───────┬───────┬───────┘
                │       │       │
      ┌─────────┘       │       └─────────┐
      ▼                 ▼                 ▼
┌────────────┐   ┌─────────────┐   ┌──────────────┐
│2. Root-Cause│  │3. Policy &  │   │4. Remediation│
│Investigator │  │HITL Gatekpr │   │   Executor   │
└─────┬──────┘   └──────┬──────┘   └──────┬───────┘
      │                 │                 │
      │         (Outage Risk? Pause       │ (Post-Action Telemetry)
      │          for Human Approval       ▼
      │          w/ Timeout Timer) ┌──────────────┐
      │                            │5. Follow-Up  │
      │                            │  Evaluator   │ (IMPACT + \$ SAVED)
      │                            └──────┬───────┘
      ▼                                   ▼
   ┌──────────────────────────────────────────┐
   │      SQLite Shared Memory & Traces       │
   │ (incidents, learned_rules, trace_events) │
   └──────────────────────────────────────────┘
```

### Multi-Agent Roster

| Agent | Role | Key Tools |
|---|---|---|
| **Alert Simulator Agent** (`app/simulator_agent.py`) | Generates authentic base64-encoded GCP Pub/Sub Budget envelopes for testing. | `emit_gcp_budget_pubsub_envelope` |
| **1. FinOps Supervisor** (`app/agents/supervisor.py`) | Filters routine Pub/Sub noise pings, reads shared memory, and routes dynamically. | Delegates to 4 specialist sub-agents |
| **2. Root-Cause Investigator** | Inspects burn rate, VMs, BigQuery jobs, API quotas, approved events, and prior learned rules. | `inspect_project_cost_breakdown`, `check_shared_memory_rules` |
| **3. Policy & HITL Gatekeeper** | Classifies outage risk and creates HITL approval tickets with auto-approve deadlines. | `request_human_approval`, `check_approval_status` |
| **4. Remediation Executor** | Executes approved or autonomous actions with code-enforced guardrails and error recovery. | `stop_compute_instances`, `cancel_bigquery_job`, `apply_api_quota_throttle` |
| **5. Follow-Up Evaluator** | Scores post-action **Impact (0–100)** and **Effectiveness (`$` Saved)** and writes learned rules. | `get_post_action_telemetry`, `record_evaluation_and_learn` |

---

## Policy Guardrails & Outage-Risk Matrix

| Action | Outage Risk | Approval Required? | Auto-Approve Deadline |
|---|---|---|---|
| Routine Pub/Sub status ping (`alertThresholdExceeded = None`) | None | No (NO-OP) | N/A |
| Stop idle `dev`/`sandbox` VMs (`CPU < 5%`) | None | No (Autonomous) | N/A |
| Cancel runaway ad-hoc BigQuery job in `dev` | None | No (Autonomous) | N/A |
| Throttle API quotas or scale down `staging` | Medium | **Yes (HITL)** | 15 minutes |
| Throttle API quotas in `prod` (capped `<= 40%`) | High | **Yes (HITL)** | 30 minutes |
| Stop/terminate customer-facing `prod` VMs | Critical | **Yes (HITL)** | 30 minutes (safer fallback preferred) |

> **Code-Level Enforcement:** Even if an LLM attempts to bypass policy, `_require_approval_if_risky()` in `app/agents/tools.py` verifies `approval_status IN ('APPROVED', 'AUTO_APPROVED')` in SQLite before mutating any `staging` or `prod` resource.

---

## Rubric Alignment Map

| Rubric Area | Implementation Highlights | Key Files |
|---|---|---|
| **1. Tool & Interface Design** | Strict Pydantic models for GCP Pub/Sub envelopes, descriptive tool docstr
