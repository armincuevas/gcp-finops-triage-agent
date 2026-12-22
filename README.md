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
| **1. Tool & Interface Design** | Strict Pydantic models for GCP Pub/Sub envelopes, descriptive tool docstrings, code-enforced policy guardrails, and structured `recovery_hint` error recovery. | `app/schemas.py`, `app/agents/tools.py`, `app/mock_gcp.py` |
| **2. Context & Memory** | Explicit FinOps Constitution, persistent SQLite shared memory (`incidents`, `learned_rules`, `trace_events`), Pub/Sub deduplication, and rule consolidation. | `app/memory.py`, `app/agents/supervisor.py` |
| **3. Orchestration & Logic** | Dynamic Supervisor/Coordinator routing, outage-risk HITL pause/resume, background auto-approve deadline worker, and closed-loop 2-rubric self-correction. | `app/agents/supervisor.py`, `app/main.py` |
| **4. Observability & Tracing** | Structured JSON logs, explicit `AGENT_INTENT` vs. `AGENT_OUTCOME` events, OpenTelemetry distributed spans, regex PII/Billing-ID redaction, and a Live Agent Flow UI. | `app/observability.py`, `app/templates/index.html` |
| **5. Infrastructure & CI/CD** | 6-case Golden Dataset automated evaluation suite, non-root `Dockerfile`, and Terraform IaC for Cloud Run v2, OIDC-authenticated Pub/Sub push, and Secret Manager. | `eval/golden_dataset.json`, `eval/run_eval.py`, `Dockerfile`, `infra/main.tf` |

---

## Quick Start (Local)

### 1. Install Dependencies
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .
```

### 2. Run the Live Web UI & API
```bash
export GOOGLE_API_KEY="your-gemini-api-key"
uvicorn app.main:app --reload --port 8080
```
Open **`http://127.0.0.1:8080`** to:
- Trigger any of the 5 synthetic GCP Pub/Sub alert presets (`dev_idle_gpus`, `dev_runaway_bq`, `staging_llm_loop`, `prod_traffic_surge`, `noise_status_ping`).
- Watch the **Live Agent Execution Flow Diagram** and **Human-Readable Agent Logic** update dynamically per incident.
- Test **Approve**, **Reject**, and **Fast-Forward Timeout** on pending HITL actions.
- Inspect **Impact (0–100)**, **`$` Saved**, and **Shared Memory: Learned Rules**.

### 3. Run the Golden Dataset Evaluation Suite
```bash
python eval/run_eval.py
```
Validates 6 end-to-end cases against an isolated SQLite DB: autonomous `dev` remediation, `staging` HITL + timeout auto-approval, `prod` outage protection, noise ping filtering, and Pub/Sub duplicate message deduplication.

---

## Cloud Run Deployment (Terraform + Secret Manager)

```bash
export PROJECT_ID="<YOUR_GCP_PROJECT_ID>"
export IMAGE="us-central1-docker.pkg.dev/${PROJECT_ID}/finops/agent:latest"

# 1. Build and push container image
gcloud builds submit --project="\$PROJECT_ID" --tag "\$IMAGE" .

# 2. Create APIs & Secret Manager container via Terraform
cd infra
terraform init
terraform apply -target=google_secret_manager_secret.gemini_api_key \
  -var="project_id=$PROJECT_ID" \
  -var="container_image=$IMAGE"

# 3. Upload Gemini API key out-of-band (never stored in Terraform state or Git)
printf "%s" "$GOOGLE_API_KEY" | gcloud secrets versions add finops-gemini-api-key \
  --project="$PROJECT_ID" --data-file=-

# 4. Deploy Cloud Run v2 + OIDC-authenticated Pub/Sub Push Subscription
terraform apply \
  -var="project_id=$PROJECT_ID" \
  -var="container_image=$IMAGE"
```

---

## Repository Structure

```text
gcp-finops-triage-agent/
├── app/
│   ├── main.py                  # FastAPI webhook, UI routes & auto-approve deadline worker
│   ├── schemas.py               # Strict Pydantic models for GCP Pub/Sub Budget envelopes
│   ├── memory.py                # Shared SQLite memory (incidents, learned_rules, trace_events)
│   ├── observability.py         # Structured JSON logging, Intent vs Outcome, PII redaction, OTel
│   ├── simulator_agent.py       # ADK Alert Simulator Agent + deterministic presets
│   ├── mock_gcp.py              # Stateful synthetic GCP environment (zero real credentials)
│   ├── agents/
│   │   ├── supervisor.py        # FinOps Supervisor + 4 specialist ADK sub-agents
│   │   └── tools.py             # Hardened FinOps tools with code-level HITL guardrails
│   └── templates/
│       └── index.html           # Live Agent Flow Diagram, HITL Queue & Memory Dashboard
├── eval/
│   ├── golden_dataset.json      # 6-case synthetic evaluation dataset
│   └── run_eval.py              # Automated evaluation runner
├── infra/
│   ├── main.tf                  # Cloud Run v2, Pub/Sub push sub, Secret Manager, IAM
│   └── variables.tf
├── Dockerfile
├── pyproject.toml
├── .gitignore
└── README.md
```
