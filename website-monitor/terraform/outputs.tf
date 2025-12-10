# Website Monitoring System - Terraform Outputs
# ==============================================

output "crawler_url" {
  description = "Crawler service URL"
  value       = google_cloud_run_v2_service.crawler.uri
}

output "diff_scorer_url" {
  description = "Diff-Scorer service URL"
  value       = google_cloud_run_v2_service.diff_scorer.uri
}

output "notifier_url" {
  description = "Notifier service URL"
  value       = google_cloud_run_v2_service.notifier.uri
}

output "viewer_url" {
  description = "Viewer service URL"
  value       = google_cloud_run_v2_service.viewer.uri
}

output "snapshots_bucket" {
  description = "GCS bucket for snapshots"
  value       = google_storage_bucket.snapshots.name
}

output "artifact_registry" {
  description = "Artifact Registry repository"
  value       = "${var.region}-docker.pkg.dev/${var.project_id}/${google_artifact_registry_repository.images.repository_id}"
}

output "pubsub_topics" {
  description = "Pub/Sub topics"
  value = {
    crawl_completed  = google_pubsub_topic.crawl_completed.id
    findings_created = google_pubsub_topic.findings_created.id
  }
}

output "service_accounts" {
  description = "Service account emails"
  value = {
    crawler     = google_service_account.crawler.email
    diff_scorer = google_service_account.diff_scorer.email
    notifier    = google_service_account.notifier.email
    viewer      = google_service_account.viewer.email
    scheduler   = google_service_account.scheduler.email
  }
}

output "scheduler_job" {
  description = "Cloud Scheduler job name"
  value       = google_cloud_scheduler_job.crawl_trigger.name
}
