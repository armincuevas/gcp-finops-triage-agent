# Armand's FinOps Triage — Experimental Multi-Agent Blueprint

> **Experimental Concept & Reference Implementation**  
> This repository is a **test and working idea** exploring how multi-agent AI systems can triage cloud billing alerts safely. It is an independent proof-of-concept built for learning, experimentation, and reuse—**not** a production-ready product or an official cloud service. All environments, projects, billing accounts, and telemetry are **100% synthetic**.

---

## Why This Idea? (The Logic Behind the Design)

A 30-line serverless function can stop a VM whenever spend crosses a budget threshold—and accidentally take down production during a legitimate traffic spike. Real FinOps triage requires **investigation, context, blast-radius control, and memory**.

This project tests **five core design principles** you can reuse in any operational AI agent:

| Design Principle | Why It Matters | How It's Built Here |
|---|---|---|
| **1. Hub-and-Spoke Coordinator (Not Sequential)** | Real alerts don't follow one rigid path—some are noise, some are safe `dev` fixes, and some must pause for humans. | A **Supervisor** routes dynamically to 4 specialists only when needed, skipping unnecessary LLM calls. |
| **2. Code-Enforced Guardrails (Never Prompt-Only)** | LLMs can misclassify risk or ignore prompt rules under edge cases. | `_require_approval_if_risky()` in Python blocks any `staging`/`prod` mutation unless SQLite confirms `APPROVED` or `AUTO_APPROVED`. |
| **3. Deadline-Based Human-in-the-Loop (HITL)** | Waiting forever on an unanswered alert lets runaway spend bleed out; auto-acting on everything causes outages. | Outage-risk actions pause with a live countdown timer (15m for `staging`, 30m for `prod`) and auto-release if untouched. |
| **4. Closed-Loop 2-Rubric Learning** | Agents shouldn't repeat the same mistakes or forget approved events. | A **Follow-Up Evaluator** scores every action on **Impact (0–100, zero outage)** and **Effectiveness ($ Saved)**, saving reusable rules to Shared Memory. |
| **5. Deterministic + Chaos Testing** | You need repeatable tests for CI/CD *and* unpredictable inputs to stress-test judgment. | Combines 5 fixed presets (`eval/run_eval.py`) with an **AI Chaos Simulator Agent** that invents novel alerts on demand. |

---

## Architecture Overview

```text
  Cloud Billing Pub/Sub Push   OR   UI Presets / AI Chaos Simulator Agent
                      │                                  │
                      └────────────────┬─────────────────┘
                                       ▼
                      ┌─────────────────────────────────┐
                      │  FastAPI Server + Live Web UI   │ ◄──► Background HITL
                      │   (750ms Real-Time Streaming)   │      Deadline Worker
                      └────────────────┬────────────────┘
                                       │ (Idempotency / Deduplication Check)
                                       ▼
                      ┌─────────────────────────────────┐
                      │     FinOps Supervisor (Hub)     │  ← Context Caching +
                      │ Noise Filter + Dynamic Routing  │    Persistent Sessions
                      └──┬─────────┬─────────┬───────┬──┘
                         │         │         │       │
         ┌───────────────┘   ┌─────┘         └─────┐ └──────────────┐
         ▼                   ▼                     ▼                ▼
  ┌──────────────┐   ┌──────────────┐   ┌────────────────┐   ┌──────────────┐
  │ Investigator │   │  Gatekeeper  │   │    Executor    │   │  Evaluator   │
  │ Audits burn, │   │ Scores risk  │   │ Stops VMs, BQ  │   │ Scores Impact│
  │ VMs, BQ &    │   │ & opens HITL │   │ jobs, throttles│   │ & \$ Saved,   │
  │ Memory Rules │   │ timers       │   │ API RPM quotas │   │ learns rules │
  └──────┬───────┘   └──────┬───────┘   └───────┬────────┘   └──────┬───────┘
         └──────────────────┴─────────┬─────────┴───────────────────┘
                                      ▼
                      ┌─────────────────────────────────┐
                      │     SQLite Persistence Layer    │
                      │  Shared Memory + Agent Sessions │
                      └─────────────────────────────────┘
```

### Modular Agent Roster

| Agent | File | Responsibility |
|---|---|---|
| **Alert Simulator Agent** | `app/simulator_agent.py` | Synthesizes spec-compliant, base64-encoded Cloud Billing Pub/Sub envelopes on demand. |
| **FinOps Supervisor (Hub)** | `app/agents/supervisor.py` | Filters noise pings, streams human-readable narratives, and delegates dynamically. |
| **Root-Cause Investigator** | `app/agents/investigator.py` | Audits live burn rate, VMs, BigQuery jobs, API quotas, approved events, and prior learned rules. |
| **Policy & HITL Gatekeeper** | `app/agents/gatekeeper.py` | Evaluates blast radius against the outage-risk matrix and opens HITL approval tickets with deadlines. |
| **Remediation Executor** | `app/agents/executor.py` | Executes authorized actions with code-level guardrails and `recovery_hint` error recovery. |
| **Follow-Up Evaluator** | `app/agents/evaluator.py` | Checks post-action service health & savings, scores **Impact + Effectiveness**, and updates Shared Memory. |

---

## How the UI & Buttons Work

The dashboard streams live agent activity every **750ms** so you can watch the **Hub-and-Spoke Topology** light up and read a **JSON-free decision narrative** as each specialist runs.

### 1. Deterministic Preset Buttons (`Section 01`)

| Button | Synthetic Project (`env`) | What It Tests |
|---|---|---|
| **`▶ dev_idle_gpus`** | `synthetic-dev-sandbox` (`dev`) | **Autonomous:** Stops 2 idle GPU VMs (`< 2%` CPU), scores `100/100` Impact, logs `$ Saved`, and writes a rule. |
| **`▶ dev_runaway_bq`** | `synthetic-dev-sandbox` (`dev`) | **Autonomous:** Cancels an 85 TB ad-hoc `CROSS JOIN` BigQuery job and logs scan spend prevented. |
| **`▶ staging_llm_loop`** | `synthetic-staging-ai` (`staging`) | **Manual Approval (HITL):** Pauses before throttling Vertex AI RPM with a live **15:00 countdown**. |
| **`▶ prod_traffic_surge`** | `synthetic-prod-checkout` (`prod`) | **Manual Approval (HITL):** Detects an active Flash Sale + `prod` VM and pauses with a **30:00 countdown**. |
| **`▶ noise_status_ping`** | `synthetic-prod-etl` (`prod`) | **NO-OP:** Recognizes a routine Pub/Sub status ping (`alertThresholdExceeded = null`) and ignores it. |

### 2. Dynamic AI Chaos Simulator (`🎲 AI Chaos Alert`)

Calls `POST /api/simulate-ai?background=true`, invoking `alert_simulator_agent` with your custom prompt (or a random scenario). The backend extracts the exact Pub/Sub envelope from the tool output—guaranteeing valid JSON—and streams the triage live.

### 3. Human Override Buttons (`Section 03 — Pending Approvals`)

| Button | What Happens |
|---|---|
| **`Approve`** | Marks `APPROVED`, unlocks the Python policy guardrail, and streams **Executor → Evaluator** live. |
| **`Reject`** | Marks `REJECTED`, skips execution, and immediately saves a rejection guardrail into **Shared Memory**. |
| **`Fast-Forward Timeout`** | Simulates the deadline expiring immediately (`AUTO_APPROVED`) and triggers **Executor → Evaluator**. |

### 4. `Reset Sandbox`

Restores `app/mock_gcp.py` to its baseline burn rates, VMs, and quotas **without erasing SQLite Shared Memory**, so you can test how learned rules change future triage runs.

---

## Scenarios That Trigger Manual Revision (HITL)

Click **`Reset Sandbox`**, then paste any of these into the **AI Chaos Alert** input box to test the manual approval workflow:

| Scenario | Paste Into AI Chaos Input | Expected Behavior |
|---|---|---|
| **Staging API Throttle** | `Simulate a 95% budget breach ($2,375 of $2,500) on synthetic-staging-ai with a 180% forecast spike` | Pauses at **Gatekeeper** (`MEDIUM` risk, `15:00` timer); **Executor** stays on `Standby`. |
| **Prod Flash-Sale Guardrail** | `Simulate a 115% budget breach ($11,500 of $10,000) on synthetic-prod-checkout with a 140% forecast spike` | Pauses at **Gatekeeper** (`HIGH`/`CRITICAL` risk, `30:00` timer); refuses to auto-touch `prod`. |
| **Forecast-Only Breach** | `Simulate a forecast-only 160% spike on synthetic-staging-ai ($1,800 of $2,500, actual threshold null)` | Catches the forecast threshold instead of treating it as a noise ping, and opens HITL review. |

---

## Lessons Learned & Possible Pitfalls

Building this test surfaced several real-world traps worth knowing before adapting this pattern to production:

| Lesson / Pitfall | What Goes Wrong in Practice | How This Blueprint Handles It (or Production Fix) |
|---|---|---|
| **1. Billing Pub/Sub Is Noisy & At-Least-Once** | Real billing Pub/Sub sends routine pings with *no* threshold crossed and can deliver the same message twice. | Explicitly filter `alertThresholdExceeded == null && forecastThresholdExceeded == null` as NO-OP, and deduplicate by `messageId` in SQLite. |
| **2. Never Trust Prompt-Only Guardrails** | Even strong models occasionally skip a policy instruction under unusual phrasing or retries. | Enforce blast-radius rules **in tool code** (`_require_approval_if_risky`) so mutations fail closed if `approval_status` isn't `APPROVED`/`AUTO_APPROVED`. |
| **3. Auto-Approving `prod` Timeouts Is Risky** | Auto-stopping `prod` workloads on a missed page can cause a worse outage than the budget overrun. | In production, configure `prod` timeouts to **auto-approve a safer fallback** (e.g., 30% quota throttle or executive escalation) rather than hard-stopping VMs. |
| **4. SQLite on Serverless (Cloud Run)** | Serverless containers have ephemeral disks and scale horizontally—SQLite state disappears on scale-to-zero or splits across replicas. | Demo Terraform pins `min=1, max=1` for simplicity. For production, swap `ADK_SESSION_DB_URL` and `memory.py` to **Cloud SQL (PostgreSQL)** or **Firestore**. |
| **5. Multi-Agent Transfers Multiply Token Costs** | Every handoff between agents swaps system instructions and tools, busting uncached prompt prefixes. | Wrap the Coordinator in an ADK `App` with `ContextCacheConfig` (`min_tokens=4096`, `ttl_seconds=1800`) and pair Flash models for data gathering with Pro models for policy/evaluation. |
| **6. Strict Tool Schemas Prevent Silent Drift** | Returning loosely typed `dict[str, Any]` from tools makes agent behavior brittle and hard to debug. | Validate every tool response against strict Pydantic models (`app/schemas.py`) and return structured `recovery_hint` errors so agents self-correct gracefully. |
| **7. Telemetry & PII Leakage** | Billing alerts and logs easily leak account IDs, emails, or API keys into centralized logging. | Apply regex redaction (`app/observability.py`) before emitting structured JSON logs or OpenTelemetry spans. |

---

## Quick Start (Local)

```bash
# 1. Clone and install
python3 -m venv .venv
source .venv/bin/activate
pip install -e .

# 2. Launch the live dashboard (uses 100% synthetic cloud data)
export GOOGLE_API_KEY="your-gemini-api-key"
uvicorn app.main:app --reload --port 8080
```
Open **`http://127.0.0.1:8080`** to try the presets, the **AI Chaos Alert** simulator, and the HITL override buttons.

### Run the Automated Evaluation Suite (6 Scenarios)
```bash
python eval/run_eval.py | grep -E "^\[(PASS|FAIL)\]|^Result:" ; echo "Exit code: ${PIPESTATUS[0]}"
```

---

## Optional: Deploy to Cloud Run (Terraform)

```bash
export PROJECT_ID="<YOUR_PROJECT_ID>"
export IMAGE="us-central1-docker.pkg.dev/${PROJECT_ID}/finops/agent:latest"

# 1. Build & push container
gcloud builds submit --project="\$PROJECT_ID" --tag "\$IMAGE" .

# 2. Provision APIs & Secret Manager container
cd infra && terraform init
terraform apply -target=google_secret_manager_secret.gemini_api_key \
  -var="project_id=\$PROJECT_ID" -var="container_image=\$IMAGE"

# 3. Upload Gemini API key out-of-band (never committed to Git or Terraform state)
printf "%s" "$GOOGLE_API_KEY" | gcloud secrets versions add finops-gemini-api-key \
  --project="$PROJECT_ID" --data-file=-

# 4. Deploy Cloud Run v2 + OIDC-authenticated Pub/Sub Push Subscription
terraform apply -var="project_id=\$PROJECT_ID" -var="container_image=\$IMAGE"
```

---

## Repository Structure

```text
gcp-finops-triage-agent/
├── app/
│   ├── main.py                  # FastAPI server, Pub/Sub webhook, live background tasks & HITL worker
│   ├── schemas.py               # Strict Pydantic schemas for Pub/Sub envelopes & all tool responses
│   ├── memory.py                # Shared SQLite memory (incidents, learned_rules, trace_events)
│   ├── observability.py         # Structured JSON logs, Intent vs Outcome, PII redaction, OTel spans
│   ├── simulator_agent.py       # ADK AI Chaos Simulator Agent + 5 deterministic presets
│   ├── mock_gcp.py              # Stateful synthetic cloud backend (zero real credentials)
│   ├── agents/
│   │   ├── supervisor.py        # Hub Coordinator + ContextCacheConfig + DatabaseSessionService
│   │   ├── investigator.py      # Root-Cause Investigator specialist
│   │   ├── gatekeeper.py        # Policy & Outage-Risk HITL Gatekeeper specialist
│   │   ├── executor.py          # Remediation Executor specialist
│   │   ├── evaluator.py         # 2-Rubric Follow-Up Evaluator (Impact + \$ Saved)
│   │   └── tools.py             # Pydantic-validated FinOps tools with code-level HITL guardrails
│   └── templates/
│       └── index.html           # Live Hub-and-Spoke streaming dashboard
├── eval/
│   ├── golden_dataset.json      # 6-case synthetic evaluation dataset
│   └── run_eval.py              # Automated evaluation runner
├── infra/
│   ├── main.tf                  # Cloud Run v2, Pub/Sub push subscription, Secret Manager, IAM
│   └── variables.tf
├── Dockerfile                   # Non-root production container
├── pyproject.toml
├── .gitignore
└── README.md
```
