"""Configuration management for Website Monitoring System."""

import os
import re
from dataclasses import dataclass, field
from typing import Optional
import yaml

from google.cloud import storage


@dataclass
class RetryConfig:
    """Retry configuration."""
    max_attempts: int = 3
    backoff_seconds: float = 2.0


@dataclass
class AIConfig:
    """AI evaluation configuration."""
    enabled: bool = True
    model: str = "gpt-4.1-mini"
    prompt_template_gcs: str = ""
    max_tokens: int = 1000
    temperature: float = 0.1


@dataclass
class ChecklistRule:
    """Single checklist rule configuration."""
    id: str
    type: str  # regex, keyword, meta_keyword
    severity: str
    description: str = ""
    pattern: str = ""
    keywords: list = field(default_factory=list)
    fields: list = field(default_factory=list)  # For meta_keyword type


@dataclass
class NotifyChannel:
    """Notification channel configuration."""
    enabled: bool = False
    webhook_secret: str = ""
    to: list = field(default_factory=list)
    from_address: str = ""


@dataclass
class NotifyConfig:
    """Notification configuration."""
    batch_interval_seconds: int = 300
    google_chat: NotifyChannel = field(default_factory=NotifyChannel)
    email: NotifyChannel = field(default_factory=NotifyChannel)
    slack: NotifyChannel = field(default_factory=NotifyChannel)
    sms: NotifyChannel = field(default_factory=NotifyChannel)


@dataclass
class ThresholdsConfig:
    """Threshold configuration."""
    notification: str = "Low"
    alarm: str = "High"


@dataclass
class ScoringConfig:
    """Scoring configuration."""
    weights: dict = field(default_factory=lambda: {
        "Info": 5,
        "Low": 15,
        "Medium": 35,
        "High": 65,
        "Critical": 100
    })
    score_mapping: list = field(default_factory=list)


@dataclass
class StorageConfig:
    """Storage configuration."""
    bucket: str = "vti-crawl-snapshots"
    snapshot_prefix: str = "snapshots"
    firestore_collection_urls: str = "urls"
    firestore_collection_findings: str = "findings"
    firestore_collection_snapshots: str = "snapshots"
    retention_days: int = 180


@dataclass
class SchedulerConfig:
    """Scheduler configuration."""
    cron: str = "0 */6 * * *"
    timezone: str = "Asia/Ho_Chi_Minh"


@dataclass
class GCPConfig:
    """GCP configuration."""
    project_id: str = ""
    region: str = "asia-southeast1"


@dataclass
class LoggingConfig:
    """Logging configuration."""
    level: str = "INFO"
    structured: bool = True
    include_trace_id: bool = True


@dataclass
class Config:
    """Main configuration class."""
    seeds: list = field(default_factory=list)
    scope: str = "domain"
    include: str = ""
    exclude: str = ""
    render_paths: str = ""
    max_pages: int = 5000
    max_depth: int = 6
    concurrency: int = 4
    delay_seconds: float = 0.8
    timeout_seconds: int = 30
    retry: RetryConfig = field(default_factory=RetryConfig)
    ai: AIConfig = field(default_factory=AIConfig)
    checklist_rules: list = field(default_factory=list)  # List of ChecklistRule
    notify: NotifyConfig = field(default_factory=NotifyConfig)
    thresholds: ThresholdsConfig = field(default_factory=ThresholdsConfig)
    scoring: ScoringConfig = field(default_factory=ScoringConfig)
    storage: StorageConfig = field(default_factory=StorageConfig)
    scheduler: SchedulerConfig = field(default_factory=SchedulerConfig)
    gcp: GCPConfig = field(default_factory=GCPConfig)
    logging: LoggingConfig = field(default_factory=LoggingConfig)

    # Compiled regex patterns (not serialized)
    _include_pattern: Optional[re.Pattern] = field(default=None, repr=False)
    _exclude_pattern: Optional[re.Pattern] = field(default=None, repr=False)
    _render_pattern: Optional[re.Pattern] = field(default=None, repr=False)

    def __post_init__(self):
        """Compile regex patterns."""
        if self.include:
            self._include_pattern = re.compile(self.include)
        if self.exclude:
            self._exclude_pattern = re.compile(self.exclude)
        if self.render_paths:
            self._render_pattern = re.compile(self.render_paths)

    def should_include_url(self, url: str) -> bool:
        """Check if URL should be included based on include/exclude patterns."""
        if self._include_pattern and not self._include_pattern.search(url):
            return False
        if self._exclude_pattern and self._exclude_pattern.search(url):
            return False
        return True

    def needs_rendering(self, url: str) -> bool:
        """Check if URL needs JavaScript rendering."""
        if self._render_pattern:
            return bool(self._render_pattern.search(url))
        return False


def load_config(config_path: str) -> Config:
    """Load configuration from file or GCS.

    Args:
        config_path: Local file path or GCS path (gs://bucket/path)

    Returns:
        Config object
    """
    if config_path.startswith("gs://"):
        # Load from GCS
        content = _load_from_gcs(config_path)
    else:
        # Load from local file
        with open(config_path, "r", encoding="utf-8") as f:
            content = f.read()

    data = yaml.safe_load(content)
    return _parse_config(data)


def _load_from_gcs(gcs_path: str) -> str:
    """Load file content from GCS."""
    # Parse gs://bucket/path
    parts = gcs_path.replace("gs://", "").split("/", 1)
    bucket_name = parts[0]
    blob_path = parts[1] if len(parts) > 1 else ""

    client = storage.Client()
    bucket = client.bucket(bucket_name)
    blob = bucket.blob(blob_path)
    return blob.download_as_text()


def _parse_config(data: dict) -> Config:
    """Parse configuration dictionary into Config object."""

    # Parse retry config
    retry_data = data.get("retry", {})
    retry = RetryConfig(
        max_attempts=retry_data.get("max_attempts", 3),
        backoff_seconds=retry_data.get("backoff_seconds", 2.0),
    )

    # Parse AI config
    ai_data = data.get("ai", {})
    ai = AIConfig(
        enabled=ai_data.get("enabled", True),
        model=ai_data.get("model", "gpt-4.1-mini"),
        prompt_template_gcs=ai_data.get("prompt_template_gcs", ""),
        max_tokens=ai_data.get("max_tokens", 1000),
        temperature=ai_data.get("temperature", 0.1),
    )

    # Parse checklist rules
    checklist_data = data.get("checklist", {})
    rules_data = checklist_data.get("rules", [])
    checklist_rules = []
    for rule in rules_data:
        checklist_rules.append(ChecklistRule(
            id=rule.get("id", ""),
            type=rule.get("type", ""),
            severity=rule.get("severity", "Info"),
            description=rule.get("description", ""),
            pattern=rule.get("pattern", ""),
            keywords=rule.get("keywords", []),
            fields=rule.get("fields", []),
        ))

    # Parse notify config
    notify_data = data.get("notify", {})
    channels = notify_data.get("channels", {})

    google_chat_data = channels.get("google_chat", {})
    google_chat = NotifyChannel(
        enabled=google_chat_data.get("enabled", False),
        webhook_secret=google_chat_data.get("webhook_secret", ""),
    )

    email_data = channels.get("email", {})
    email = NotifyChannel(
        enabled=email_data.get("enabled", False),
        to=email_data.get("to", []),
        from_address=email_data.get("from", ""),
    )

    slack_data = channels.get("slack", {})
    slack = NotifyChannel(
        enabled=slack_data.get("enabled", False),
        webhook_secret=slack_data.get("webhook_secret", ""),
    )

    sms_data = channels.get("sms", {})
    sms = NotifyChannel(
        enabled=sms_data.get("enabled", False),
        webhook_secret=sms_data.get("twilio_secret", ""),
        to=sms_data.get("to", []),
    )

    notify = NotifyConfig(
        batch_interval_seconds=notify_data.get("batch_interval_seconds", 300),
        google_chat=google_chat,
        email=email,
        slack=slack,
        sms=sms,
    )

    # Parse thresholds
    thresholds_data = data.get("thresholds", {})
    thresholds = ThresholdsConfig(
        notification=thresholds_data.get("notification", "Low"),
        alarm=thresholds_data.get("alarm", "High"),
    )

    # Parse scoring
    scoring_data = data.get("scoring", {})
    scoring = ScoringConfig(
        weights=scoring_data.get("weights", {
            "Info": 5,
            "Low": 15,
            "Medium": 35,
            "High": 65,
            "Critical": 100
        }),
        score_mapping=scoring_data.get("score_mapping", []),
    )

    # Parse storage
    storage_data = data.get("storage", {})
    storage_config = StorageConfig(
        bucket=storage_data.get("bucket", "vti-crawl-snapshots"),
        snapshot_prefix=storage_data.get("snapshot_prefix", "snapshots"),
        firestore_collection_urls=storage_data.get("firestore_collection_urls", "urls"),
        firestore_collection_findings=storage_data.get("firestore_collection_findings", "findings"),
        firestore_collection_snapshots=storage_data.get("firestore_collection_snapshots", "snapshots"),
        retention_days=storage_data.get("retention_days", 180),
    )

    # Parse scheduler
    scheduler_data = data.get("scheduler", {})
    scheduler = SchedulerConfig(
        cron=scheduler_data.get("cron", "0 */6 * * *"),
        timezone=scheduler_data.get("timezone", "Asia/Ho_Chi_Minh"),
    )

    # Parse GCP
    gcp_data = data.get("gcp", {})
    gcp = GCPConfig(
        project_id=gcp_data.get("project_id", os.environ.get("GCP_PROJECT", "")),
        region=gcp_data.get("region", "asia-southeast1"),
    )

    # Parse logging
    logging_data = data.get("logging", {})
    logging_config = LoggingConfig(
        level=logging_data.get("level", "INFO"),
        structured=logging_data.get("structured", True),
        include_trace_id=logging_data.get("include_trace_id", True),
    )

    return Config(
        seeds=data.get("seeds", []),
        scope=data.get("scope", "domain"),
        include=data.get("include", ""),
        exclude=data.get("exclude", ""),
        render_paths=data.get("render_paths", ""),
        max_pages=data.get("max_pages", 5000),
        max_depth=data.get("max_depth", 6),
        concurrency=data.get("concurrency", 4),
        delay_seconds=data.get("delay_seconds", 0.8),
        timeout_seconds=data.get("timeout_seconds", 30),
        retry=retry,
        ai=ai,
        checklist_rules=checklist_rules,
        notify=notify,
        thresholds=thresholds,
        scoring=scoring,
        storage=storage_config,
        scheduler=scheduler,
        gcp=gcp,
        logging=logging_config,
    )


def get_config_from_env() -> Config:
    """Load configuration from environment variable CONFIG_PATH."""
    config_path = os.environ.get("CONFIG_PATH", "/app/config/default.yaml")
    return load_config(config_path)
