terraform {
  required_version = ">= 1.6.0"
  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 6.0"
    }
  }
}

provider "google" {
  project = var.project_id
  region  = var.region
}

# 1. Enable required GCP APIs
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "pubsub.googleapis.com",
    "secretmanager.googleapis.com",
  ])
  service            = each.key
  disable_on_destroy = false
}

# 2. Least-privilege Service Account for Cloud Run
resource "google_service_account" "finops_agent_sa" {
  account_id   = "finops-triage-agent-sa"
  display_name = "FinOps Triage Agent Runtime SA"
}

# 3. Secret Manager container for Gemini API Key (populate secret version out-of-band)
resource "google_secret_manager_secret" "gemini_api_key" {
  secret_id = "finops-gemini-api-key"
  replication {
    auto {}
  }
  depends_on = [google_project_service.apis]
}

resource "google_secret_manager_secret_iam_member" "agent_secret_access" {
  secret_id = google_secret_manager_secret.gemini_api_key.id
  role      = "roles/secretmanager.secretAccessor"
  member    = "serviceAccount:${google_service_account.finops_agent_sa.email}"
}

# 4. Cloud Run v2 Service
resource "google_cloud_run_v2_service" "finops_agent" {
  name     = "gcp-finops-triage-agent"
  location = var.region
  ingress  = "INGRESS_TRAFFIC_ALL"

  template {
    service_account = google_service_account.finops_agent_sa.email

    scaling {
      min_instance_count = 1
      max_instance_count = 1 # Keeps SQLite shared memory consistent during demos
    }

    containers {
      image = var.container_image

      ports {
        container_port = 8080
      }

      env {
        name  = "FINOPS_PRO_MODEL"
        value = var.finops_model
      }

      env {
        name  = "FINOPS_FLASH_MODEL"
        value = var.finops_model
      }

      env {
        name = "GOOGLE_API_KEY"
        value_source {
          secret_key_ref {
            secret  = google_secret_manager_secret.gemini_api_key.secret_id
            version = "latest"
          }
        }
      }

      startup_probe {
        http_get {
          path = "/healthz"
        }
      }
    }
  }

  depends_on = [
    google_project_service.apis,
    google_secret_manager_secret_iam_member.agent_secret_access,
  ]
}

# 5. Pub/Sub Topic + Authenticated Push Subscription for GCP Billing Budgets
resource "google_pubsub_topic" "billing_alerts" {
  name       = "finops-billing-alerts"
  depends_on = [google_project_service.apis]
}

resource "google_service_account" "pubsub_invoker_sa" {
  account_id   = "finops-pubsub-invoker-sa"
  display_name = "Pub/Sub Push Invoker SA"
}

resource "google_cloud_run_v2_service_iam_member" "pubsub_invoker" {
  name     = google_cloud_run_v2_service.finops_agent.name
  location = google_cloud_run_v2_service.finops_agent.location
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.pubsub_invoker_sa.email}"
}

resource "google_pubsub_subscription" "billing_alerts_push" {
  name  = "finops-billing-alerts-push-sub"
  topic = google_pubsub_topic.billing_alerts.name

  ack_deadline_seconds = 60

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.finops_agent.uri}/pubsub/push"
    oidc_token {
      service_account_email = google_service_account.pubsub_invoker_sa.email
    }
  }
}

output "cloud_run_url" {
  value = google_cloud_run_v2_service.finops_agent.uri
}

output "pubsub_topic" {
  value = google_pubsub_topic.billing_alerts.id
}
