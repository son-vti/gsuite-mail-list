# Website Monitoring System - Terraform Configuration
# ===================================================

terraform {
  required_version = ">= 1.0"

  required_providers {
    google = {
      source  = "hashicorp/google"
      version = "~> 5.0"
    }
    google-beta = {
      source  = "hashicorp/google-beta"
      version = "~> 5.0"
    }
  }

  backend "gcs" {
    # Configure in terraform.tfvars or via -backend-config
    # bucket = "your-terraform-state-bucket"
    # prefix = "website-monitor"
  }
}

# Provider configuration
provider "google" {
  project = var.project_id
  region  = var.region
}

provider "google-beta" {
  project = var.project_id
  region  = var.region
}

# Enable required APIs
resource "google_project_service" "apis" {
  for_each = toset([
    "run.googleapis.com",
    "cloudbuild.googleapis.com",
    "cloudscheduler.googleapis.com",
    "pubsub.googleapis.com",
    "firestore.googleapis.com",
    "secretmanager.googleapis.com",
    "storage.googleapis.com",
    "logging.googleapis.com",
    "monitoring.googleapis.com",
    "artifactregistry.googleapis.com",
  ])

  service            = each.key
  disable_on_destroy = false
}

# Random suffix for unique resource names
resource "random_id" "suffix" {
  byte_length = 4
}

# ============================================================
# Service Accounts
# ============================================================

# Crawler service account
resource "google_service_account" "crawler" {
  account_id   = "crawler-sa"
  display_name = "Crawler Service Account"
  description  = "Service account for the crawler Cloud Run service"
}

# Diff-scorer service account
resource "google_service_account" "diff_scorer" {
  account_id   = "diff-scorer-sa"
  display_name = "Diff Scorer Service Account"
  description  = "Service account for the diff-scorer Cloud Run service"
}

# Notifier service account
resource "google_service_account" "notifier" {
  account_id   = "notifier-sa"
  display_name = "Notifier Service Account"
  description  = "Service account for the notifier Cloud Run service"
}

# Viewer service account
resource "google_service_account" "viewer" {
  account_id   = "viewer-sa"
  display_name = "Viewer Service Account"
  description  = "Service account for the viewer Cloud Run service"
}

# Scheduler service account
resource "google_service_account" "scheduler" {
  account_id   = "scheduler-sa"
  display_name = "Scheduler Service Account"
  description  = "Service account for Cloud Scheduler"
}

# ============================================================
# IAM Permissions
# ============================================================

# Crawler permissions
resource "google_project_iam_member" "crawler_storage" {
  project = var.project_id
  role    = "roles/storage.objectUser"
  member  = "serviceAccount:${google_service_account.crawler.email}"
}

resource "google_project_iam_member" "crawler_firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.crawler.email}"
}

resource "google_project_iam_member" "crawler_pubsub" {
  project = var.project_id
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${google_service_account.crawler.email}"
}

# Diff-scorer permissions
resource "google_project_iam_member" "diff_scorer_storage" {
  project = var.project_id
  role    = "roles/storage.objectViewer"
  member  = "serviceAccount:${google_service_account.diff_scorer.email}"
}

resource "google_project_iam_member" "diff_scorer_firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.diff_scorer.email}"
}

resource "google_project_iam_member" "diff_scorer_pubsub" {
  project = var.project_id
  role    = "roles/pubsub.publisher"
  member  = "serviceAccount:${google_service_account.diff_scorer.email}"
}

resource "google_project_iam_member" "diff_scorer_secrets" {
  project = var.project_id
  role    = "roles/secretmanager.secretAccessor"
  member  = "serviceAccount:${google_service_account.diff_scorer.email}"
}

# Notifier permissions
resource "google_project_iam_member" "notifier_firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.notifier.email}"
}

resource "google_project_iam_member" "notifier_secrets" {
  project = var.project_id
  role    = "roles/secretmanager.secretAccessor"
  member  = "serviceAccount:${google_service_account.notifier.email}"
}

# Viewer permissions
resource "google_project_iam_member" "viewer_storage" {
  project = var.project_id
  role    = "roles/storage.objectViewer"
  member  = "serviceAccount:${google_service_account.viewer.email}"
}

resource "google_project_iam_member" "viewer_firestore" {
  project = var.project_id
  role    = "roles/datastore.user"
  member  = "serviceAccount:${google_service_account.viewer.email}"
}

# Scheduler permissions to invoke Cloud Run
resource "google_cloud_run_service_iam_member" "scheduler_invoke_crawler" {
  service  = google_cloud_run_v2_service.crawler.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "serviceAccount:${google_service_account.scheduler.email}"
}

# ============================================================
# Cloud Storage
# ============================================================

resource "google_storage_bucket" "snapshots" {
  name     = "${var.project_id}-website-snapshots"
  location = var.region

  uniform_bucket_level_access = true

  versioning {
    enabled = false
  }

  lifecycle_rule {
    condition {
      age = var.snapshot_retention_days
    }
    action {
      type = "Delete"
    }
  }

  labels = var.labels
}

# ============================================================
# Firestore
# ============================================================

resource "google_firestore_database" "main" {
  provider    = google-beta
  name        = "(default)"
  location_id = var.firestore_location
  type        = "FIRESTORE_NATIVE"
}

# ============================================================
# Pub/Sub Topics and Subscriptions
# ============================================================

resource "google_pubsub_topic" "crawl_completed" {
  name = "crawl-completed"

  labels = var.labels
}

resource "google_pubsub_topic" "findings_created" {
  name = "findings-created"

  labels = var.labels
}

# Push subscription for diff-scorer
resource "google_pubsub_subscription" "diff_scorer_push" {
  name  = "diff-scorer-push"
  topic = google_pubsub_topic.crawl_completed.name

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.diff_scorer.uri}/diff-score/pubsub"

    oidc_token {
      service_account_email = google_service_account.diff_scorer.email
    }
  }

  ack_deadline_seconds = 600

  labels = var.labels
}

# Push subscription for notifier
resource "google_pubsub_subscription" "notifier_push" {
  name  = "notifier-push"
  topic = google_pubsub_topic.findings_created.name

  push_config {
    push_endpoint = "${google_cloud_run_v2_service.notifier.uri}/notify/pubsub"

    oidc_token {
      service_account_email = google_service_account.notifier.email
    }
  }

  ack_deadline_seconds = 300

  labels = var.labels
}

# ============================================================
# Artifact Registry
# ============================================================

resource "google_artifact_registry_repository" "images" {
  location      = var.region
  repository_id = "website-monitor"
  format        = "DOCKER"
  description   = "Docker images for website monitoring services"

  labels = var.labels
}

# ============================================================
# Secret Manager
# ============================================================

resource "google_secret_manager_secret" "chat_webhook" {
  secret_id = "chat_webhook"

  replication {
    auto {}
  }

  labels = var.labels
}

resource "google_secret_manager_secret" "slack_webhook" {
  secret_id = "slack_webhook"

  replication {
    auto {}
  }

  labels = var.labels
}

resource "google_secret_manager_secret" "openai_api_key" {
  secret_id = "openai-api-key"

  replication {
    auto {}
  }

  labels = var.labels
}

# ============================================================
# Cloud Run Services
# ============================================================

# Crawler Service
resource "google_cloud_run_v2_service" "crawler" {
  name     = "crawler"
  location = var.region

  template {
    service_account = google_service_account.crawler.email

    scaling {
      min_instance_count = 0
      max_instance_count = 5
    }

    timeout = "3600s"

    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/website-monitor/crawler:latest"

      resources {
        limits = {
          cpu    = "2"
          memory = "2Gi"
        }
      }

      env {
        name  = "GCP_PROJECT"
        value = var.project_id
      }

      env {
        name  = "CONFIG_PATH"
        value = "/app/config/default.yaml"
      }

      env {
        name  = "DIFF_TOPIC"
        value = google_pubsub_topic.crawl_completed.id
      }

      env {
        name  = "LOG_LEVEL"
        value = var.log_level
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  labels = var.labels

  depends_on = [
    google_project_service.apis,
    google_artifact_registry_repository.images,
  ]
}

# Diff-Scorer Service
resource "google_cloud_run_v2_service" "diff_scorer" {
  name     = "diff-scorer"
  location = var.region

  template {
    service_account = google_service_account.diff_scorer.email

    scaling {
      min_instance_count = 0
      max_instance_count = 10
    }

    timeout = "600s"

    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/website-monitor/diff-scorer:latest"

      resources {
        limits = {
          cpu    = "1"
          memory = "1Gi"
        }
      }

      env {
        name  = "GCP_PROJECT"
        value = var.project_id
      }

      env {
        name  = "CONFIG_PATH"
        value = "/app/config/default.yaml"
      }

      env {
        name  = "NOTIFY_TOPIC"
        value = google_pubsub_topic.findings_created.id
      }

      env {
        name  = "LOG_LEVEL"
        value = var.log_level
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  labels = var.labels

  depends_on = [
    google_project_service.apis,
    google_artifact_registry_repository.images,
  ]
}

# Notifier Service
resource "google_cloud_run_v2_service" "notifier" {
  name     = "notifier"
  location = var.region

  template {
    service_account = google_service_account.notifier.email

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    timeout = "300s"

    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/website-monitor/notifier:latest"

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }

      env {
        name  = "GCP_PROJECT"
        value = var.project_id
      }

      env {
        name  = "CONFIG_PATH"
        value = "/app/config/default.yaml"
      }

      env {
        name  = "LOG_LEVEL"
        value = var.log_level
      }

      env {
        name  = "VIEWER_URL"
        value = "https://viewer-${random_id.suffix.hex}-${var.region}.a.run.app/findings"
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  labels = var.labels

  depends_on = [
    google_project_service.apis,
    google_artifact_registry_repository.images,
  ]
}

# Viewer Service (public)
resource "google_cloud_run_v2_service" "viewer" {
  name     = "viewer"
  location = var.region

  template {
    service_account = google_service_account.viewer.email

    scaling {
      min_instance_count = 0
      max_instance_count = 3
    }

    containers {
      image = "${var.region}-docker.pkg.dev/${var.project_id}/website-monitor/viewer:latest"

      resources {
        limits = {
          cpu    = "1"
          memory = "512Mi"
        }
      }

      env {
        name  = "GCP_PROJECT"
        value = var.project_id
      }

      env {
        name  = "CONFIG_PATH"
        value = "/app/config/default.yaml"
      }

      env {
        name  = "LOG_LEVEL"
        value = var.log_level
      }
    }
  }

  traffic {
    type    = "TRAFFIC_TARGET_ALLOCATION_TYPE_LATEST"
    percent = 100
  }

  labels = var.labels

  depends_on = [
    google_project_service.apis,
    google_artifact_registry_repository.images,
  ]
}

# Make viewer publicly accessible (or configure IAP)
resource "google_cloud_run_v2_service_iam_member" "viewer_public" {
  count    = var.viewer_public ? 1 : 0
  name     = google_cloud_run_v2_service.viewer.name
  location = var.region
  role     = "roles/run.invoker"
  member   = "allUsers"
}

# ============================================================
# Cloud Scheduler
# ============================================================

resource "google_cloud_scheduler_job" "crawl_trigger" {
  name             = "crawl-trigger"
  description      = "Triggers the website crawler on schedule"
  schedule         = var.crawl_schedule
  time_zone        = var.timezone
  attempt_deadline = "3600s"

  retry_config {
    retry_count = 3
  }

  http_target {
    http_method = "POST"
    uri         = "${google_cloud_run_v2_service.crawler.uri}/crawl/run"

    headers = {
      "Content-Type" = "application/json"
    }

    body = base64encode(jsonencode({
      config_path = "gs://${google_storage_bucket.snapshots.name}/config/default.yaml"
    }))

    oidc_token {
      service_account_email = google_service_account.scheduler.email
    }
  }

  labels = var.labels

  depends_on = [
    google_cloud_run_v2_service.crawler,
    google_cloud_run_service_iam_member.scheduler_invoke_crawler,
  ]
}

# ============================================================
# Monitoring
# ============================================================

# Log-based metric for errors
resource "google_logging_metric" "crawler_errors" {
  name   = "website-monitor/crawler-errors"
  filter = "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"crawler\" AND severity>=ERROR"

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }
}

resource "google_logging_metric" "high_severity_findings" {
  name   = "website-monitor/high-severity-findings"
  filter = "resource.type=\"cloud_run_revision\" AND jsonPayload.severity IN (\"High\", \"Critical\")"

  metric_descriptor {
    metric_kind = "DELTA"
    value_type  = "INT64"
    unit        = "1"
  }
}

# Alert policy for crawler errors
resource "google_monitoring_alert_policy" "crawler_errors" {
  display_name = "Website Monitor - Crawler Errors"
  combiner     = "OR"

  conditions {
    display_name = "Crawler error rate"

    condition_threshold {
      filter          = "metric.type=\"logging.googleapis.com/user/${google_logging_metric.crawler_errors.name}\""
      duration        = "300s"
      comparison      = "COMPARISON_GT"
      threshold_value = 5

      aggregations {
        alignment_period   = "60s"
        per_series_aligner = "ALIGN_RATE"
      }
    }
  }

  notification_channels = var.alert_notification_channels

  alert_strategy {
    auto_close = "604800s"
  }
}
