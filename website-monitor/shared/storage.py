"""Storage utilities for GCS and Firestore."""

import json
from datetime import datetime
from typing import Optional, List, Dict, Any
import hashlib

from google.cloud import storage
from google.cloud import firestore


class StorageClient:
    """Google Cloud Storage client for snapshots."""

    def __init__(self, bucket_name: str, prefix: str = "snapshots"):
        self.client = storage.Client()
        self.bucket = self.client.bucket(bucket_name)
        self.prefix = prefix

    def save_snapshot(
        self,
        batch_id: str,
        url_hash: str,
        html_content: str,
        text_content: str,
        metadata: dict,
    ) -> tuple:
        """Save snapshot to GCS.

        Args:
            batch_id: Batch ID (YYYYMMDD_HHMM format)
            url_hash: Hash of the URL
            html_content: Raw HTML content
            text_content: Extracted text content
            metadata: Page metadata

        Returns:
            Tuple of (html_path, text_path, meta_path)
        """
        base_path = f"{self.prefix}/{batch_id}/{url_hash}"

        # Save HTML
        html_path = f"{base_path}/raw.html"
        html_blob = self.bucket.blob(html_path)
        html_blob.upload_from_string(
            html_content,
            content_type="text/html; charset=utf-8"
        )

        # Save text
        text_path = f"{base_path}/text.txt"
        text_blob = self.bucket.blob(text_path)
        text_blob.upload_from_string(
            text_content,
            content_type="text/plain; charset=utf-8"
        )

        # Save metadata
        meta_path = f"{base_path}/meta.json"
        meta_blob = self.bucket.blob(meta_path)
        meta_blob.upload_from_string(
            json.dumps(metadata, ensure_ascii=False, default=str),
            content_type="application/json"
        )

        return (
            f"gs://{self.bucket.name}/{html_path}",
            f"gs://{self.bucket.name}/{text_path}",
            f"gs://{self.bucket.name}/{meta_path}",
        )

    def load_snapshot(self, gcs_path: str) -> str:
        """Load content from GCS path.

        Args:
            gcs_path: Full GCS path (gs://bucket/path)

        Returns:
            File content as string
        """
        # Parse path
        path = gcs_path.replace(f"gs://{self.bucket.name}/", "")
        blob = self.bucket.blob(path)

        if not blob.exists():
            return ""

        return blob.download_as_text()

    def load_snapshot_text(self, batch_id: str, url_hash: str) -> str:
        """Load text content for a snapshot.

        Args:
            batch_id: Batch ID
            url_hash: URL hash

        Returns:
            Text content
        """
        path = f"{self.prefix}/{batch_id}/{url_hash}/text.txt"
        blob = self.bucket.blob(path)

        if not blob.exists():
            return ""

        return blob.download_as_text()

    def load_snapshot_html(self, batch_id: str, url_hash: str) -> str:
        """Load HTML content for a snapshot.

        Args:
            batch_id: Batch ID
            url_hash: URL hash

        Returns:
            HTML content
        """
        path = f"{self.prefix}/{batch_id}/{url_hash}/raw.html"
        blob = self.bucket.blob(path)

        if not blob.exists():
            return ""

        return blob.download_as_text()

    def load_snapshot_meta(self, batch_id: str, url_hash: str) -> dict:
        """Load metadata for a snapshot.

        Args:
            batch_id: Batch ID
            url_hash: URL hash

        Returns:
            Metadata dictionary
        """
        path = f"{self.prefix}/{batch_id}/{url_hash}/meta.json"
        blob = self.bucket.blob(path)

        if not blob.exists():
            return {}

        content = blob.download_as_text()
        return json.loads(content)

    def list_batches(self, limit: int = 10) -> List[str]:
        """List recent batch IDs.

        Args:
            limit: Maximum number of batches to return

        Returns:
            List of batch IDs, newest first
        """
        # List prefixes under snapshots/
        blobs = self.client.list_blobs(
            self.bucket,
            prefix=f"{self.prefix}/",
            delimiter="/",
        )

        # Collect prefixes
        batches = set()
        for page in blobs.pages:
            for prefix in page.prefixes:
                # Extract batch ID from prefix
                parts = prefix.rstrip("/").split("/")
                if len(parts) >= 2:
                    batches.add(parts[1])

        # Sort by batch ID (descending) and limit
        return sorted(batches, reverse=True)[:limit]

    def get_previous_batch(self, current_batch: str) -> Optional[str]:
        """Get the batch ID before the current one.

        Args:
            current_batch: Current batch ID

        Returns:
            Previous batch ID or None
        """
        batches = self.list_batches(limit=50)

        try:
            idx = batches.index(current_batch)
            if idx + 1 < len(batches):
                return batches[idx + 1]
        except ValueError:
            pass

        return None


class FirestoreClient:
    """Firestore client for URL records and findings."""

    def __init__(
        self,
        urls_collection: str = "urls",
        findings_collection: str = "findings",
        snapshots_collection: str = "snapshots",
        batches_collection: str = "batches",
    ):
        self.db = firestore.Client()
        self.urls_collection = urls_collection
        self.findings_collection = findings_collection
        self.snapshots_collection = snapshots_collection
        self.batches_collection = batches_collection

    # URL operations
    def get_url_record(self, url_hash: str) -> Optional[Dict[str, Any]]:
        """Get URL record by hash.

        Args:
            url_hash: URL hash

        Returns:
            URL record or None
        """
        doc = self.db.collection(self.urls_collection).document(url_hash).get()
        if doc.exists:
            return doc.to_dict()
        return None

    def save_url_record(self, url_hash: str, data: Dict[str, Any]):
        """Save or update URL record.

        Args:
            url_hash: URL hash
            data: URL record data
        """
        data["updated_at"] = datetime.utcnow()
        self.db.collection(self.urls_collection).document(url_hash).set(data, merge=True)

    def get_urls_by_batch(self, batch_id: str) -> List[Dict[str, Any]]:
        """Get all URLs from a batch.

        Args:
            batch_id: Batch ID

        Returns:
            List of URL records
        """
        docs = (
            self.db.collection(self.snapshots_collection)
            .where("batch_id", "==", batch_id)
            .stream()
        )
        return [doc.to_dict() for doc in docs]

    # Snapshot operations
    def save_snapshot(self, snapshot_id: str, data: Dict[str, Any]):
        """Save snapshot record.

        Args:
            snapshot_id: Snapshot ID
            data: Snapshot data
        """
        self.db.collection(self.snapshots_collection).document(snapshot_id).set(data)

    def get_snapshot(self, snapshot_id: str) -> Optional[Dict[str, Any]]:
        """Get snapshot by ID.

        Args:
            snapshot_id: Snapshot ID

        Returns:
            Snapshot record or None
        """
        doc = self.db.collection(self.snapshots_collection).document(snapshot_id).get()
        if doc.exists:
            return doc.to_dict()
        return None

    def get_latest_snapshot_for_url(self, url_hash: str, before_batch: str = None) -> Optional[Dict[str, Any]]:
        """Get the latest snapshot for a URL.

        Args:
            url_hash: URL hash
            before_batch: Optional batch ID to get snapshot before

        Returns:
            Latest snapshot or None
        """
        query = (
            self.db.collection(self.snapshots_collection)
            .where("url_hash", "==", url_hash)
            .order_by("timestamp", direction=firestore.Query.DESCENDING)
        )

        if before_batch:
            query = query.where("batch_id", "<", before_batch)

        docs = query.limit(1).stream()

        for doc in docs:
            return doc.to_dict()

        return None

    # Finding operations
    def save_finding(self, finding_id: str, data: Dict[str, Any]):
        """Save finding.

        Args:
            finding_id: Finding ID
            data: Finding data
        """
        data["updated_at"] = datetime.utcnow()
        self.db.collection(self.findings_collection).document(finding_id).set(data)

    def get_finding(self, finding_id: str) -> Optional[Dict[str, Any]]:
        """Get finding by ID.

        Args:
            finding_id: Finding ID

        Returns:
            Finding or None
        """
        doc = self.db.collection(self.findings_collection).document(finding_id).get()
        if doc.exists:
            return doc.to_dict()
        return None

    def get_findings_by_batch(self, batch_id: str) -> List[Dict[str, Any]]:
        """Get all findings for a batch.

        Args:
            batch_id: Batch ID

        Returns:
            List of findings
        """
        docs = (
            self.db.collection(self.findings_collection)
            .where("batch_id", "==", batch_id)
            .stream()
        )
        return [doc.to_dict() for doc in docs]

    def get_pending_findings(self, severity_threshold: str = None) -> List[Dict[str, Any]]:
        """Get findings pending notification.

        Args:
            severity_threshold: Minimum severity to include

        Returns:
            List of pending findings
        """
        query = (
            self.db.collection(self.findings_collection)
            .where("notified", "==", False)
            .where("review_status", "==", "Open")
        )

        docs = query.stream()
        findings = [doc.to_dict() for doc in docs]

        # Filter by severity if needed
        if severity_threshold:
            from .models import Severity
            threshold = Severity.from_string(severity_threshold)
            findings = [
                f for f in findings
                if Severity.from_string(f.get("severity", "Info")) >= threshold
            ]

        return findings

    def mark_findings_notified(self, finding_ids: List[str], channels: List[str]):
        """Mark findings as notified.

        Args:
            finding_ids: List of finding IDs
            channels: Notification channels used
        """
        batch = self.db.batch()
        now = datetime.utcnow()

        for finding_id in finding_ids:
            ref = self.db.collection(self.findings_collection).document(finding_id)
            batch.update(ref, {
                "notified": True,
                "notified_at": now,
                "notification_channels": channels,
            })

        batch.commit()

    def update_finding_status(self, finding_id: str, status: str, reviewed_by: str = None):
        """Update finding review status.

        Args:
            finding_id: Finding ID
            status: New status (Open/Reviewed/Dismissed)
            reviewed_by: User who reviewed
        """
        data = {
            "review_status": status,
            "updated_at": datetime.utcnow(),
        }
        if status in ("Reviewed", "Dismissed"):
            data["reviewed_at"] = datetime.utcnow()
            if reviewed_by:
                data["reviewed_by"] = reviewed_by

        self.db.collection(self.findings_collection).document(finding_id).update(data)

    # Batch operations
    def save_batch(self, batch_id: str, data: Dict[str, Any]):
        """Save batch record.

        Args:
            batch_id: Batch ID
            data: Batch data
        """
        self.db.collection(self.batches_collection).document(batch_id).set(data, merge=True)

    def get_batch(self, batch_id: str) -> Optional[Dict[str, Any]]:
        """Get batch by ID.

        Args:
            batch_id: Batch ID

        Returns:
            Batch record or None
        """
        doc = self.db.collection(self.batches_collection).document(batch_id).get()
        if doc.exists:
            return doc.to_dict()
        return None

    def list_batches(self, limit: int = 10) -> List[Dict[str, Any]]:
        """List recent batches.

        Args:
            limit: Maximum number of batches

        Returns:
            List of batch records
        """
        docs = (
            self.db.collection(self.batches_collection)
            .order_by("started_at", direction=firestore.Query.DESCENDING)
            .limit(limit)
            .stream()
        )
        return [doc.to_dict() for doc in docs]

    # Aggregation queries
    def get_findings_summary(
        self,
        start_date: datetime = None,
        end_date: datetime = None,
    ) -> Dict[str, int]:
        """Get summary of findings by severity.

        Args:
            start_date: Start date filter
            end_date: End date filter

        Returns:
            Dictionary of severity -> count
        """
        query = self.db.collection(self.findings_collection)

        if start_date:
            query = query.where("created_at", ">=", start_date)
        if end_date:
            query = query.where("created_at", "<=", end_date)

        docs = query.stream()

        summary = {
            "Info": 0,
            "Low": 0,
            "Medium": 0,
            "High": 0,
            "Critical": 0,
            "total": 0,
        }

        for doc in docs:
            data = doc.to_dict()
            severity = data.get("severity", "Info")
            summary[severity] = summary.get(severity, 0) + 1
            summary["total"] += 1

        return summary

    def check_duplicate_finding(self, url_hash: str, snapshot_id: str) -> bool:
        """Check if a finding already exists for this URL/snapshot.

        Args:
            url_hash: URL hash
            snapshot_id: Snapshot ID

        Returns:
            True if duplicate exists
        """
        docs = (
            self.db.collection(self.findings_collection)
            .where("url_hash", "==", url_hash)
            .where("snapshot_id", "==", snapshot_id)
            .limit(1)
            .stream()
        )

        for _ in docs:
            return True

        return False
