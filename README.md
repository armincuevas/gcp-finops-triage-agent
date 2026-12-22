# Armand's FinOps Triage — Autonomous GCP Billing Alert Agent

> **Beyond "if spend > budget, stop VM."**  
> An enterprise-grade, **Supervisor-led Multi-Agent FinOps Engine** built with **ADK-Python**, **FastAPI**, **SQLite Shared Memory**, **OpenTelemetry**, and **Cloud Run**. It ingests spec-compliant **GCP Cloud Billing Budget Pub/Sub notifications**, investigates live root causes, enforces **blast-radius Human-in-the-Loop (HITL) approval gates with auto-approve deadlines**, executes safe remediations, and **self-corrects** via a 2-rubric Follow-Up Evaluator (**Impact** + **Effectiveness**).

---

### Why This Matters (Enterprise FinOps vs. Simple Automation)

A 30-line Cloud Function can blindly shut down a VM when spend crosses a threshold—and accidentally take down production during a flash sale. Real cloud billing triage requires **judgment, investigation, memory, and blast-radius control**:

* **Handles Real GCP Pub/Sub Quirks:** Automatically filters routine no-threshold status pings (`alertThresholdExceeded = null`) and deduplicates at-least-once Pub/Sub redeliveries via SQLite idempotency keys.
* **Non-Serial Hub-and-Spoke Orchestration:** A **Supervisor Coordinator** dynamically delegates only to the specialists needed for each alert—never running a rigid, wasteful pipeline.
* **Code-Enforced Outage Guardrails:** Prompt instructions alone aren't enough. A hard Python policy gate (`_require_approval_if_risky`) blocks any `staging` or `prod` mutation unless SQLite confirms `APPROVED` or `AUTO_APPROVED`.
* **Deadline-Driven HITL:** High-stakes actions pause for operator review with live countdown timers—and auto-approve if untouched before the deadline so runaway spend never bleeds out overnight.
* **Closed-Loop Self-Correction:** After every action, a **Follow-Up Evaluator** inspects simulated post-action health and billing deltas, scores **Impact (0–100)** and **Effectiveness ($ Saved)**, and engraves reusable lessons into **Shared Memory**.

> **Security & Synthetic Data Notice:** This repository uses **100% synthetic data** (`synthetic-dev-sandbox`, `synthetic-staging-ai`, `synthetic-prod-checkout`, `synthetic-prod-etl`, and synthetic billing ID `000000-SYNTHETIC-000000`). Zero real GCP credentials, billing accounts, project IDs, or internal URLs are included.

---

## Architecture Overview

```text
  GCP Cloud Billing Pub/Sub Push   OR   UI Presets / 🎲 AI Chaos Simulator Agent
                      │                                      │
                      └──────────────────┬───────────────────┘
                                         ▼
                      ┌─────────────────────────────────────┐
                      │   FastAPI Server + Live Streaming   │ ◄──► Background HITL
                      │   Web UI (750ms Real-Time Polling)  │      Deadline Worker
                      └──────────────────┬──────────────────┘
                                         │ (Pub/Sub Deduplication Check)
                                         ▼
                      ┌─────────────────────────────────────┐
                      │      FinOps Supervisor (Hub)        │  ← ADK ContextCacheConfig
                      │  Noise Filter + Dynamic Delegation  │
                      └──┬──────────┬──────────┬─────────┬──┘
                         │          │          │         │
          ┌──────────────┘    ┌─────┘          └─────┐   └──────────────┐
          ▼                   ▼                      ▼                  ▼
  ┌──────────────┐   ┌────────────────┐   ┌──────────────────┐   ┌──────────────┐
  │ Investigator │   │   Gatekeeper   │   │     Executor     │   │  Evaluator   │
  │ Audits burn, │   │ Scores outage  │   │ Stops VMs, kills │   │ Scores Impact│
  │ VMs, BQ &    │   │ risk & opens   │   │ BQ jobs, caps    │   │ & \$ Saved,   │
  │ Memory Rules │   │ HITL deadlines │   │ API RPM quotas   │   │ learns rules │
  └──────┬───────┘   └───────┬────────┘   └────────┬─────────┘   └──────┬───────┘
         │                   │                     │                    │
         └───────────────────┴──────────┬──────────┴────────────────────┘
                                        ▼
                      ┌─────────────────────────────────────┐
                      │       SQLite Shared Memory          │
                      │ incidents • learned_rules • traces  │
                      └─────────────────────────────────────┘
```

### Modular Multi-Agent Roster

| Agent | File | Role & Core Tools |
|---|---|---|
| **Alert Simulator Agent** | `app/simulator_agent.py` | Synthesizes spec-compliant, base64-encoded GCP Pub/Sub Budget envelopes on demand (`emit_gcp_budget_pubsub_envelope`). |
| **FinOps Supervisor (Hub)** | `app/agents/supervisor.py` | Coordinator Hub with `ContextCacheConfig`. Filters noise pings, streams human-readable narratives, and routes dynamically. |
| **Root-Cause Investigator** | `app/agents/investigator.py` | Audits burn rate, VMs, BigQuery jobs, API quotas, approved business events, and prior learned rules (`inspect_project_cost_breakdown`, `check_shared_memory_rules`). |
| **Policy & HITL Gatekeeper** | `app/agents/gatekeeper.py` | Scores blast radius against the outage-risk matrix and opens HITL approval tickets with deadlines (`request_human_approval`, `check_approval_status`). |
| **Remediation Executor** | `app/agents/executor.py` | Executes authorized remediations with code-level policy guardrails and `recovery_hint` error recovery (`stop_compute_instances`, `cancel_bigquery_job`, `apply_api_quota_throttle`). |
| **Follow-Up Evaluator** | `app/agents/evaluator.py` | Inspects post-action health and savings, scores **Impact (0–100)** + **Effectiveness ($ Saved)**, and writes rules to Shared Memory (`get_post_action_telemetry`, `record_evaluation_and_learn`). |

---

## Live UI & The Logic Behind Every Button

The **Armand's FinOps Triage** web dashboard is styled with a sunlit **Mexican Brutalist × Steampunk** aesthetic (Mitla *xicalcoliuhqui* architectural frieze, rotating brass astrolabe gear during active runs, and high-contrast *cantera* stone slabs). It uses `?background=true` async execution with **750ms fast-polling** so every specialist lights up live and streams a **JSON-free decision narrative** as it runs.

### 1. Deterministic Alert Preset Buttons (`Section 01`)

Each preset button calls `POST /api/simulate/{scenario}?background=true`, generates a fresh base64 GCP Pub/Sub envelope via `build_preset_alert()`, and triggers live triage:

| Button | Target Project (`env`) | Synthetic Payload | Agent Path & Expected Outcome |
|---|---|---|---|
| **`▶ dev_idle_gpus`** | `synthetic-dev-sandbox` (`dev`) | `$920 / $1,000` (90% actual, 135% forecast) | **Autonomous:** Investigator finds 2 idle GPU VMs (`< 2%` CPU) → Gatekeeper scores `NONE` risk → Executor stops both VMs → Evaluator scores **100/100 Impact**, logs **$ Saved**, and writes a rule to Shared Memory. |
| **`▶ dev_runaway_bq`** | `synthetic-dev-sandbox` (`dev`) | `$1,150 / $1,000` (100% actual, 180% forecast) | **Autonomous:** Investigator spots an 85 TB ad-hoc `CROSS JOIN` BigQuery job → Gatekeeper scores `NONE` risk → Executor cancels the job → Evaluator scores **100/100 Impact** and logs scan spend prevented. |
| **`▶ staging_llm_loop`** | `synthetic-staging-ai` (`staging`) | `$2,450 / $2,500` (90% actual, 160% forecast) | **Pauses for Manual Approval:** Investigator finds Vertex AI API hammered at `4,850/5,000 RPM` → Gatekeeper scores `MEDIUM` risk and queues a **15:00 HITL timer** → Executor & Evaluator stay on `Standby`. |
| **`▶ prod_traffic_surge`** | `synthetic-prod-checkout` (`prod`) | `$10,800 / $10,000` (100% actual, 125% forecast) | **Pauses for Manual Approval:** Investigator detects an active **Flash Sale** and a customer-facing `prod` VM at 78% CPU → Gatekeeper scores `HIGH`/`CRITICAL` risk and queues a **30:00 HITL timer** without touching `prod`. |
| **`▶ noise_status_ping`** | `synthetic-prod-etl` (`prod`) | `$420 / $2,000` (`alertThresholdExceeded: null`) | **NO-OP:** Supervisor recognizes a routine GCP Pub/Sub status ping with no threshold crossed and closes the alert immediately—all 4 specialists remain on `Standby`. |

> **Why clicking the same preset twice changes behavior:** Both `app/mock_gcp.py` (live VM/job/quota state) and `finops_memory.db` (learned rules) are stateful. On a second click without resetting, the Investigator sees the VMs are already stopped and reads the learned rule saved from Run 1.

### 2. Dynamic AI Chaos Button (`🎲 AI Chaos Alert`)

* **Endpoint:** `POST /api/simulate-ai?background=true`
* **How it works:** Runs `alert_simulator_agent` (`app/simulator_agent.py`) with either your custom text prompt or a random chaos prompt. The backend captures the exact Pub/Sub envelope directly from the `emit_gcp_budget_pubsub_envelope` tool response—guaranteeing 100% valid GCP Pub/Sub JSON—and feeds it into the Supervisor live.

### 3. Human Override Valve Buttons (`Section 03 — Pending Human Approvals`)

Every `PENDING` incident calls `POST /api/incidents/{id}/decision?background=true` with one of three operator actions:

| Button | State Transition | What Happens Next |
|---|---|---|
| **`Approve`** | `PENDING` → `APPROVED` | Immediately unlocks `_require_approval_if_risky()`, streams **Executor → Evaluator** live, and records Impact + `$ Saved` + a learned rule. |
| **`Reject`** | `PENDING` → `REJECTED` | Cancels the proposed action (Executor never runs) and immediately engraves a **human rejection guardrail** into Shared Memory (`Section 05`) so future runs prefer safer actions. |
| **`Fast-Forward Timeout`** | `PENDING` → `AUTO_APPROVED` | Simulates the 15- or 30-minute deadline expiring on the spot (the same path the background `_auto_approve_loop` worker executes automatically when `approval_deadline_utc <= now`), resuming **Executor → Evaluator** live. |

### 4. Sandbox Control (`Reset Sandbox`)

* **Endpoint:** `POST /api/reset`
* **How it works:** Restores `app/mock_gcp.py` back to its baseline state (restarts stopped VMs, restores BigQuery jobs, resets RPM quotas and burn rates) **without wiping SQLite Shared Memory**, so you can repeatedly test how previously learned rules influence new incidents.

---

## Scenarios That Trigger Manual Revision (HITL)

Any alert targeting **`synthetic-staging-ai`** (`staging`) or **`synthetic-prod-checkout`** (`prod`) with an actual or forecasted threshold breach will pause at the **Gatekeeper** for human review.

### Ready-to-Paste Prompts for `🎲 AI Chaos Alert`

Click **`Reset Sandbox`** first, then paste any of these into the AI Chaos input box:

| Test Goal | Paste Into AI Chaos Input Box | Expected Risk & Timer |
|---|---|---|
| **Staging API Throttle (Best First Test)** | `Simulate a 95% budget breach ($2,375 of $2,500) on synthetic-staging-ai with a 180% forecast spike` | **MEDIUM** • `15:00` countdown |
| **Prod Flash-Sale Guardrail** | `Simulate a 115% budget breach ($11,500 of $10,000) on synthetic-prod-checkout with a 140% forecast spike` | **HIGH / CRITICAL** • `30:00` countdown |
| **Forecast-Only Breach (No Actual Threshold)** | `Simulate a forecast-only 160% spike on synthetic-staging-ai ($1,800 of $2,500, actual threshold null)` | **MEDIUM** • `15:00` countdown |

**How to verify the manual gate worked:**
1. In **Section 02 (Coordinator Topology)**, **Supervisor**, **Investigator**, and **Gatekeeper** show **`✓`**, while **Executor** and **Evaluator** remain on **`Standby`**.
2. In **Section 03 (Pending Human Approvals)**, a card appears with the root cause, proposed action, and a live ticking timer.
3. Click **`Approve`**, **`Reject`**, or **`Fast-Forward Timeout`** and watch the topology and Shared Memory update live.

---

## Policy Guardrails & 2-Rubric Self-Correction

### Outage-Risk Policy Matrix

| Action | Outage Risk | Approval Required? | Auto-Approve Deadline |
|---|---|---|---|
| Routine Pub/Sub status ping (`alertThresholdExceeded = None`) | None | No (NO-OP) | N/A |
| Stop idle `dev`/`sandbox` VMs (`CPU < 5%`) | None | No (Autonomous) | N/A |
| Cancel runaway ad-hoc BigQuery job in `dev` | None | No (Autonomous) | N/A |
| Throttle API quotas or scale down `staging` | Medium | **Yes (HITL)** | 15 minutes |
| Throttle API quotas in `prod` (capped `<= 40%`) | High | **Yes (HITL)** | 30 minutes |
| Stop/terminate customer-facing `prod` VMs | Critical | **Yes (HITL)** | 30 minutes (safer fallback preferred) |

### Post-Action Evaluation Rubrics

| Rubric | What It Measures | How It Autotunes Shared Memory |
|---|---|---|
| **1. IMPACT (0–100)** | Zero disruption to any project, service, or flow (`outage_detected`, `error_rate_pct`, `p99_latency_ms`). | Any outage drops the score (`<= 30`) and engraves a strict penalty guardrail preventing that action in future runs. |
| **2. EFFECTIVENESS ($ Saved)** | Projected 24h spend saved or immediate runaway BigQuery scan charges prevented. | High-savings + `100/100` Impact actions are promoted as preferred playbooks in `learned_rules`. |

---

## 95-Point Rubric Alignment Map

| Rubric Area | Max Pts | Implementation Highlights | Key Files |
|---|---|---|---|
| **1. Tool & Interface Design** | 20 | Strict Pydantic GCP Pub/Sub schemas, descriptive tool docstrings, code-enforced HITL guardrails (`_require_approval_if_risky`), and structured `recovery_hint` error recovery. | `app/schemas.py`, `app/agents/tools.py`, `app/mock_gcp.py` |
| **2. Context & Memory** | 20 | Explicit FinOps Constitution, ADK `ContextCacheConfig` (4,096-token floor, 30m TTL), persistent SQLite shared memory (`incidents`, `learned_rules`, `trace_events`), deduplication, and rule consolidation. | `app/memory.py`, `app/agents/supervisor.py` |
| **3. Orchestration & Logic** | 20 | Non-serial Hub-and-Spoke Supervisor + 4 modular specialists, noise filtering, background auto-approve deadline worker, AI Chaos Simulator, and closed-loop 2-rubric self-correction. | `app/agents/*.py`, `app/main.py`, `app/simulator_agent.py` |
| **4. Observability & Tracing** | 20 | Structured JSON logs, explicit `AGENT_INTENT` vs. `AGENT_OUTCOME` events, OpenTelemetry distributed spans, regex PII/Billing-ID/API-key redaction, and real-time Coordinator UI. | `app/observability.py`, `app/templates/index.html` |
| **5. Infrastructure & CI/CD** | 15 | Automated 6/6 Golden Dataset evaluation suite, non-root `Dockerfile`, and Terraform IaC for Cloud Run v2, OIDC-authenticated Pub/Sub push, and Secret Manager. | `eval/golden_dataset.json`, `eval/run_eval.py`, `Dockerfile`, `infra/main.tf` |

---

## Quick Start (Local)

### 1. Install & Run the Live Dashboard
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

export GOOGLE_API_KEY="your-gemini-api-key"
uvicorn app.main:app --reload --port 8080
```
Open **`http://127.0.0.1:8080`** to launch **Armand's FinOps Triage**.

### 2. Run the Automated Golden Dataset Evaluation Suite (6/6 Cases)
```bash
python eval/run_eval.py | grep -E "^\[(PASS|FAIL)\]|^Result:" ; echo "Exit code: ${PIPESTATUS[0]}"
```
Validates autonomous `dev` VM stops, autonomous `dev` BigQuery cancellation, `staging` HITL pause + timeout auto-approval, `prod` outage protection, noise ping filtering, and Pub/Sub duplicate message deduplication against an isolated SQLite database.

---

## Cloud Run Deployment (Terraform + Secret Manager)

```bash
export PROJECT_ID="<YOUR_GCP_PROJECT_ID>"
export IMAGE="us-central1-docker.pkg.dev/${PROJECT_ID}/finops/agent:latest"

# 1. Build and push container image
gcloud builds submit --project="\$PROJECT_ID" --tag "\$IMAGE" .

# 2. Provision APIs & Secret Manager container via Terraform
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
│   ├── main.py                  # FastAPI server, Pub/Sub webhook, live background tasks & HITL worker
│   ├── schemas.py               # Strict Pydantic models for GCP Pub/Sub Budget envelopes
│   ├── memory.py                # Shared SQLite memory (incidents, learned_rules, trace_events)
│   ├── observability.py         # Structured JSON logs, Intent vs Outcome, PII redaction, OTel spans
│   ├── simulator_agent.py       # ADK AI Chaos Simulator Agent + 5 deterministic presets
│   ├── mock_gcp.py              # Stateful synthetic GCP backend (zero real credentials)
│   ├── agents/
│   │   ├── __init__.py          # Modular agent exports
│   │   ├── supervisor.py        # Hub Coordinator + ADK ContextCacheConfig + narrative formatter
│   │   ├── investigator.py      # Root-Cause Investigator specialist
│   │   ├── gatekeeper.py        # Policy & Outage-Risk HITL Gatekeeper specialist
│   │   ├── executor.py          # Remediation Executor specialist
│   │   ├── evaluator.py         # 2-Rubric Follow-Up Evaluator (Impact + \$ Saved)
│   │   └── tools.py             # Hardened FinOps tools with code-level HITL guardrails
│   └── templates/
│       └── index.html           # Armand's FinOps Triage UI (Hub-and-Spoke live streaming dashboard)
├── eval/
│   ├── golden_dataset.json      # 6-case synthetic golden evaluation dataset
│   └── run_eval.py              # Automated CI/CD evaluation runner
├── infra/
│   ├── main.tf                  # Cloud Run v2, Pub/Sub push subscription, Secret Manager, IAM
│   └── variables.tf
├── Dockerfile                   # Non-root production container
├── pyproject.toml
├── .gitignore
└── README.md
```
