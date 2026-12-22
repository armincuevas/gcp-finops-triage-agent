variable "project_id" {
  description = "GCP Project ID where the FinOps Triage Agent will be deployed"
  type        = string
}

variable "region" {
  description = "GCP region for Cloud Run"
  type        = string
  default     = "us-central1"
}

variable "container_image" {
  description = "Artifact Registry container image URI (e.g. us-central1-docker.pkg.dev/PROJECT/finops/agent:latest)"
  type        = string
}

variable "finops_model" {
  description = "Gemini model name used by the FinOps agents"
  type        = string
  default     = "gemini-3.8-flash"
}
