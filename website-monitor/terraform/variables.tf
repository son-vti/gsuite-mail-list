# Website Monitoring System - Terraform Variables
# ================================================

variable "project_id" {
  description = "GCP Project ID"
  type        = string
}

variable "region" {
  description = "GCP Region for Cloud Run services"
  type        = string
  default     = "asia-southeast1"
}

variable "firestore_location" {
  description = "Firestore location"
  type        = string
  default     = "asia-southeast1"
}

variable "crawl_schedule" {
  description = "Cron schedule for crawl trigger (e.g., '0 */6 * * *' for every 6 hours)"
  type        = string
  default     = "0 */6 * * *"
}

variable "timezone" {
  description = "Timezone for Cloud Scheduler"
  type        = string
  default     = "Asia/Ho_Chi_Minh"
}

variable "snapshot_retention_days" {
  description = "Number of days to retain snapshots in GCS"
  type        = number
  default     = 180
}

variable "log_level" {
  description = "Log level for services (DEBUG, INFO, WARNING, ERROR)"
  type        = string
  default     = "INFO"
}

variable "viewer_public" {
  description = "Whether to make viewer publicly accessible"
  type        = bool
  default     = false
}

variable "alert_notification_channels" {
  description = "List of notification channel IDs for alerts"
  type        = list(string)
  default     = []
}

variable "labels" {
  description = "Labels to apply to all resources"
  type        = map(string)
  default = {
    app         = "website-monitor"
    environment = "production"
    managed-by  = "terraform"
  }
}
