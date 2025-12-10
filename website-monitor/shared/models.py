"""Data models for Website Monitoring System."""

from dataclasses import dataclass, field
from datetime import datetime
from enum import Enum
from typing import Optional
import hashlib
import json


class Severity(Enum):
    """Severity levels for findings."""
    INFO = "Info"
    LOW = "Low"
    MEDIUM = "Medium"
    HIGH = "High"
    CRITICAL = "Critical"

    @classmethod
    def from_string(cls, value: str) -> "Severity":
        """Convert string to Severity enum."""
        mapping = {
            "info": cls.INFO,
            "low": cls.LOW,
            "medium": cls.MEDIUM,
            "high": cls.HIGH,
            "critical": cls.CRITICAL,
        }
        return mapping.get(value.lower(), cls.INFO)

    def __ge__(self, other: "Severity") -> bool:
        order = [self.INFO, self.LOW, self.MEDIUM, self.HIGH, self.CRITICAL]
        return order.index(self) >= order.index(other)

    def __gt__(self, other: "Severity") -> bool:
        order = [self.INFO, self.LOW, self.MEDIUM, self.HIGH, self.CRITICAL]
        return order.index(self) > order.index(other)

    def __le__(self, other: "Severity") -> bool:
        order = [self.INFO, self.LOW, self.MEDIUM, self.HIGH, self.CRITICAL]
        return order.index(self) <= order.index(other)

    def __lt__(self, other: "Severity") -> bool:
        order = [self.INFO, self.LOW, self.MEDIUM, self.HIGH, self.CRITICAL]
        return order.index(self) < order.index(other)


class ReviewStatus(Enum):
    """Review status for findings."""
    OPEN = "Open"
    REVIEWED = "Reviewed"
    DISMISSED = "Dismissed"


@dataclass
class URLRecord:
    """Represents a URL record in Firestore."""
    url: str
    url_hash: str = ""
    last_checksum: str = ""
    last_snapshot_path: str = ""
    last_status_code: int = 0
    content_type: str = ""
    depth: int = 0
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)

    def __post_init__(self):
        if not self.url_hash:
            self.url_hash = self._compute_hash()

    def _compute_hash(self) -> str:
        """Compute SHA-256 hash of URL."""
        return hashlib.sha256(self.url.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        """Convert to dictionary for Firestore."""
        return {
            "url": self.url,
            "url_hash": self.url_hash,
            "last_checksum": self.last_checksum,
            "last_snapshot_path": self.last_snapshot_path,
            "last_status_code": self.last_status_code,
            "content_type": self.content_type,
            "depth": self.depth,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "URLRecord":
        """Create from Firestore document."""
        return cls(
            url=data.get("url", ""),
            url_hash=data.get("url_hash", ""),
            last_checksum=data.get("last_checksum", ""),
            last_snapshot_path=data.get("last_snapshot_path", ""),
            last_status_code=data.get("last_status_code", 0),
            content_type=data.get("content_type", ""),
            depth=data.get("depth", 0),
            created_at=data.get("created_at", datetime.utcnow()),
            updated_at=data.get("updated_at", datetime.utcnow()),
        )


@dataclass
class Snapshot:
    """Represents a snapshot of a web page."""
    snapshot_id: str = ""
    url: str = ""
    url_hash: str = ""
    path_html: str = ""
    path_text: str = ""
    path_meta: str = ""
    checksum: str = ""
    batch_id: str = ""
    timestamp: datetime = field(default_factory=datetime.utcnow)
    status_code: int = 0
    content_type: str = ""
    content_length: int = 0
    title: str = ""
    meta_description: str = ""
    links_count: int = 0

    def __post_init__(self):
        if not self.snapshot_id:
            self.snapshot_id = self._generate_id()
        if not self.url_hash and self.url:
            self.url_hash = hashlib.sha256(self.url.encode()).hexdigest()[:16]

    def _generate_id(self) -> str:
        """Generate unique snapshot ID."""
        timestamp_str = self.timestamp.strftime("%Y%m%d%H%M%S")
        unique = f"{self.url}{timestamp_str}"
        return hashlib.sha256(unique.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        """Convert to dictionary for Firestore."""
        return {
            "snapshot_id": self.snapshot_id,
            "url": self.url,
            "url_hash": self.url_hash,
            "path_html": self.path_html,
            "path_text": self.path_text,
            "path_meta": self.path_meta,
            "checksum": self.checksum,
            "batch_id": self.batch_id,
            "timestamp": self.timestamp,
            "status_code": self.status_code,
            "content_type": self.content_type,
            "content_length": self.content_length,
            "title": self.title,
            "meta_description": self.meta_description,
            "links_count": self.links_count,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Snapshot":
        """Create from Firestore document."""
        return cls(
            snapshot_id=data.get("snapshot_id", ""),
            url=data.get("url", ""),
            url_hash=data.get("url_hash", ""),
            path_html=data.get("path_html", ""),
            path_text=data.get("path_text", ""),
            path_meta=data.get("path_meta", ""),
            checksum=data.get("checksum", ""),
            batch_id=data.get("batch_id", ""),
            timestamp=data.get("timestamp", datetime.utcnow()),
            status_code=data.get("status_code", 0),
            content_type=data.get("content_type", ""),
            content_length=data.get("content_length", 0),
            title=data.get("title", ""),
            meta_description=data.get("meta_description", ""),
            links_count=data.get("links_count", 0),
        )


@dataclass
class DiffResult:
    """Represents the diff between two snapshots."""
    has_changes: bool = False
    text_diff: str = ""
    title_changed: bool = False
    old_title: str = ""
    new_title: str = ""
    meta_changed: bool = False
    links_added: list = field(default_factory=list)
    links_removed: list = field(default_factory=list)
    sections_added: list = field(default_factory=list)
    sections_removed: list = field(default_factory=list)
    sections_modified: list = field(default_factory=list)
    diff_summary: str = ""
    change_percentage: float = 0.0

    def to_dict(self) -> dict:
        """Convert to dictionary."""
        return {
            "has_changes": self.has_changes,
            "text_diff": self.text_diff,
            "title_changed": self.title_changed,
            "old_title": self.old_title,
            "new_title": self.new_title,
            "meta_changed": self.meta_changed,
            "links_added": self.links_added,
            "links_removed": self.links_removed,
            "sections_added": self.sections_added,
            "sections_removed": self.sections_removed,
            "sections_modified": self.sections_modified,
            "diff_summary": self.diff_summary,
            "change_percentage": self.change_percentage,
        }


@dataclass
class RuleMatch:
    """Represents a matched checklist rule."""
    rule_id: str
    rule_type: str
    severity: Severity
    description: str
    matched_text: str = ""
    location: str = ""  # e.g., "body", "title", "meta:description"
    line_number: int = 0

    def to_dict(self) -> dict:
        """Convert to dictionary."""
        return {
            "rule_id": self.rule_id,
            "rule_type": self.rule_type,
            "severity": self.severity.value,
            "description": self.description,
            "matched_text": self.matched_text,
            "location": self.location,
            "line_number": self.line_number,
        }


@dataclass
class Finding:
    """Represents a security/content finding."""
    finding_id: str = ""
    url: str = ""
    url_hash: str = ""
    snapshot_id: str = ""
    batch_id: str = ""
    severity: Severity = Severity.INFO
    score: int = 0
    rules_triggered: list = field(default_factory=list)  # List of RuleMatch dicts
    diff_summary: str = ""
    ai_rationale: str = ""
    suggested_action: str = ""
    review_status: ReviewStatus = ReviewStatus.OPEN
    reviewed_by: str = ""
    reviewed_at: Optional[datetime] = None
    notified: bool = False
    notified_at: Optional[datetime] = None
    notification_channels: list = field(default_factory=list)
    created_at: datetime = field(default_factory=datetime.utcnow)
    updated_at: datetime = field(default_factory=datetime.utcnow)

    def __post_init__(self):
        if not self.finding_id:
            self.finding_id = self._generate_id()
        if not self.url_hash and self.url:
            self.url_hash = hashlib.sha256(self.url.encode()).hexdigest()[:16]

    def _generate_id(self) -> str:
        """Generate unique finding ID."""
        timestamp_str = self.created_at.strftime("%Y%m%d%H%M%S%f")
        unique = f"{self.url}{self.snapshot_id}{timestamp_str}"
        return hashlib.sha256(unique.encode()).hexdigest()[:16]

    def to_dict(self) -> dict:
        """Convert to dictionary for Firestore."""
        return {
            "finding_id": self.finding_id,
            "url": self.url,
            "url_hash": self.url_hash,
            "snapshot_id": self.snapshot_id,
            "batch_id": self.batch_id,
            "severity": self.severity.value,
            "score": self.score,
            "rules_triggered": self.rules_triggered,
            "diff_summary": self.diff_summary,
            "ai_rationale": self.ai_rationale,
            "suggested_action": self.suggested_action,
            "review_status": self.review_status.value,
            "reviewed_by": self.reviewed_by,
            "reviewed_at": self.reviewed_at,
            "notified": self.notified,
            "notified_at": self.notified_at,
            "notification_channels": self.notification_channels,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict) -> "Finding":
        """Create from Firestore document."""
        return cls(
            finding_id=data.get("finding_id", ""),
            url=data.get("url", ""),
            url_hash=data.get("url_hash", ""),
            snapshot_id=data.get("snapshot_id", ""),
            batch_id=data.get("batch_id", ""),
            severity=Severity.from_string(data.get("severity", "Info")),
            score=data.get("score", 0),
            rules_triggered=data.get("rules_triggered", []),
            diff_summary=data.get("diff_summary", ""),
            ai_rationale=data.get("ai_rationale", ""),
            suggested_action=data.get("suggested_action", ""),
            review_status=ReviewStatus(data.get("review_status", "Open")),
            reviewed_by=data.get("reviewed_by", ""),
            reviewed_at=data.get("reviewed_at"),
            notified=data.get("notified", False),
            notified_at=data.get("notified_at"),
            notification_channels=data.get("notification_channels", []),
            created_at=data.get("created_at", datetime.utcnow()),
            updated_at=data.get("updated_at", datetime.utcnow()),
        )


@dataclass
class CrawlBatch:
    """Represents a crawl batch/run."""
    batch_id: str = ""
    started_at: datetime = field(default_factory=datetime.utcnow)
    completed_at: Optional[datetime] = None
    status: str = "running"  # running, completed, failed
    config_hash: str = ""
    pages_fetched: int = 0
    pages_changed: int = 0
    pages_failed: int = 0
    findings_created: int = 0
    error_message: str = ""

    def __post_init__(self):
        if not self.batch_id:
            self.batch_id = self._generate_id()

    def _generate_id(self) -> str:
        """Generate batch ID from timestamp."""
        return self.started_at.strftime("%Y%m%d_%H%M%S")

    def to_dict(self) -> dict:
        """Convert to dictionary."""
        return {
            "batch_id": self.batch_id,
            "started_at": self.started_at,
            "completed_at": self.completed_at,
            "status": self.status,
            "config_hash": self.config_hash,
            "pages_fetched": self.pages_fetched,
            "pages_changed": self.pages_changed,
            "pages_failed": self.pages_failed,
            "findings_created": self.findings_created,
            "error_message": self.error_message,
        }
