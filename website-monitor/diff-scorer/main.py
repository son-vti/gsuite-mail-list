"""Cloud Run entry point for Diff & Scoring Service."""

import asyncio
import base64
import json
import os
from datetime import datetime

from flask import Flask, request, jsonify
from google.cloud import pubsub_v1

import sys
sys.path.insert(0, "/app")

from shared.config import load_config, get_config_from_env
from shared.models import Finding, Severity, DiffResult
from shared.storage import StorageClient, FirestoreClient
from shared.logging_utils import setup_logging, get_logger, set_trace_id, MetricsCollector
from diff_engine import DiffEngine, HTMLDiffEngine
from checklist_engine import ChecklistEngine, ScoringEngine
from ai_evaluator import AIEvaluator


app = Flask(__name__)

# Setup logging
setup_logging("diff-scorer", level=os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger("diff-scorer")
metrics = MetricsCollector("diff-scorer")

# Pub/Sub publisher for notifying notifier service
publisher = None
NOTIFY_TOPIC = os.environ.get("NOTIFY_TOPIC", "projects/vti-project/topics/findings-created")


def get_publisher():
    """Get or create Pub/Sub publisher."""
    global publisher
    if publisher is None:
        publisher = pubsub_v1.PublisherClient()
    return publisher


@app.route("/", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({"status": "healthy", "service": "diff-scorer"})


@app.route("/diff-score/run", methods=["POST"])
def run_diff_score():
    """Run diff and scoring for a batch.

    Request body:
        - batch_id: Batch ID to process
        - config_path: Path to config (optional)

    Returns:
        Processing results
    """
    try:
        # Get trace ID from header
        trace_id = request.headers.get("X-Cloud-Trace-Context", "")
        if trace_id:
            set_trace_id(trace_id.split("/")[0])

        # Parse request
        data = request.get_json() or {}
        batch_id = data.get("batch_id")

        if not batch_id:
            return jsonify({"error": "batch_id required"}), 400

        # Load config
        if "config_path" in data:
            config = load_config(data["config_path"])
        else:
            config = get_config_from_env()

        logger.info(f"Processing diff/scoring for batch {batch_id}")

        # Run processing
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            results = loop.run_until_complete(
                process_batch(batch_id, config)
            )
        finally:
            loop.close()

        # Publish finding notifications
        if results["findings_created"] > 0:
            try:
                pub = get_publisher()
                message = json.dumps({
                    "batch_id": batch_id,
                    "findings_created": results["findings_created"],
                    "high_severity_count": results["high_severity_count"],
                    "timestamp": datetime.utcnow().isoformat(),
                })
                pub.publish(NOTIFY_TOPIC, message.encode("utf-8"))
                logger.info(f"Published {results['findings_created']} findings for notification")
            except Exception as e:
                logger.error(f"Failed to publish notification event: {e}")

        return jsonify({
            "status": "success",
            "batch_id": batch_id,
            **results,
        })

    except Exception as e:
        logger.error(f"Diff/scoring failed: {e}", exc_info=True)
        return jsonify({
            "status": "error",
            "error": str(e),
        }), 500


@app.route("/diff-score/pubsub", methods=["POST"])
def pubsub_handler():
    """Handle Pub/Sub push messages for automated processing.

    Triggered by crawl completion events.
    """
    try:
        envelope = request.get_json()
        if not envelope:
            return jsonify({"error": "No Pub/Sub message received"}), 400

        # Decode message
        pubsub_message = envelope.get("message", {})
        if not pubsub_message:
            return jsonify({"error": "Invalid Pub/Sub message"}), 400

        data = base64.b64decode(pubsub_message.get("data", "")).decode("utf-8")
        message_data = json.loads(data)

        batch_id = message_data.get("batch_id")
        if not batch_id:
            return jsonify({"error": "No batch_id in message"}), 400

        logger.info(f"Received Pub/Sub trigger for batch {batch_id}")

        # Load config and process
        config = get_config_from_env()

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            results = loop.run_until_complete(
                process_batch(batch_id, config)
            )
        finally:
            loop.close()

        # Publish finding notifications
        if results["findings_created"] > 0:
            try:
                pub = get_publisher()
                message = json.dumps({
                    "batch_id": batch_id,
                    "findings_created": results["findings_created"],
                    "high_severity_count": results["high_severity_count"],
                    "timestamp": datetime.utcnow().isoformat(),
                })
                pub.publish(NOTIFY_TOPIC, message.encode("utf-8"))
            except Exception as e:
                logger.error(f"Failed to publish notification event: {e}")

        return jsonify({"status": "success"})

    except Exception as e:
        logger.error(f"Pub/Sub processing failed: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


async def process_batch(batch_id: str, config) -> dict:
    """Process all changed pages in a batch.

    Args:
        batch_id: Batch ID
        config: Configuration

    Returns:
        Processing results
    """
    # Initialize components
    storage = StorageClient(
        bucket_name=config.storage.bucket,
        prefix=config.storage.snapshot_prefix,
    )
    firestore = FirestoreClient(
        urls_collection=config.storage.firestore_collection_urls,
        findings_collection=config.storage.firestore_collection_findings,
        snapshots_collection=config.storage.firestore_collection_snapshots,
    )

    diff_engine = DiffEngine()
    html_diff_engine = HTMLDiffEngine()
    checklist_engine = ChecklistEngine(config.checklist_rules)
    scoring_engine = ScoringEngine(
        weights=config.scoring.weights,
        score_mapping=config.scoring.score_mapping,
    )
    ai_evaluator = AIEvaluator(config.ai)

    # Get snapshots for this batch
    snapshots = firestore.get_urls_by_batch(batch_id)
    logger.info(f"Processing {len(snapshots)} snapshots from batch {batch_id}")

    results = {
        "snapshots_processed": 0,
        "changes_detected": 0,
        "findings_created": 0,
        "high_severity_count": 0,
    }

    # Get previous batch ID
    previous_batch = storage.get_previous_batch(batch_id)

    for snapshot in snapshots:
        try:
            url = snapshot.get("url", "")
            url_hash = snapshot.get("url_hash", "")
            snapshot_id = snapshot.get("snapshot_id", "")

            # Check for duplicate finding
            if firestore.check_duplicate_finding(url_hash, snapshot_id):
                logger.debug(f"Skipping duplicate finding for {url}")
                continue

            # Load current content
            current_text = storage.load_snapshot_text(batch_id, url_hash)
            current_html = storage.load_snapshot_html(batch_id, url_hash)
            current_meta = storage.load_snapshot_meta(batch_id, url_hash)

            # Load previous content
            previous_text = ""
            previous_html = ""
            previous_meta = {}

            if previous_batch:
                previous_text = storage.load_snapshot_text(previous_batch, url_hash)
                previous_html = storage.load_snapshot_html(previous_batch, url_hash)
                previous_meta = storage.load_snapshot_meta(previous_batch, url_hash)

            results["snapshots_processed"] += 1

            # Compute diff
            diff_result = diff_engine.compute_diff(
                previous_text,
                current_text,
                previous_meta,
                current_meta,
            )

            if not diff_result.has_changes and previous_text:
                continue

            results["changes_detected"] += 1

            # Run checklist evaluation
            rule_matches = checklist_engine.evaluate(
                current_text,
                current_html,
                current_meta,
            )

            # Calculate score
            score = scoring_engine.calculate_score(rule_matches)
            highest_severity = scoring_engine.get_highest_severity(rule_matches)

            # Run AI evaluation if enabled and content is significant
            ai_result = None
            if config.ai.enabled and (diff_result.change_percentage > 5 or rule_matches):
                ai_result = await ai_evaluator.evaluate(
                    url=url,
                    title=current_meta.get("title", ""),
                    new_text=current_text,
                    diff_summary=diff_result.diff_summary,
                    old_text=previous_text,
                )

                # Combine AI score with rule score
                if ai_result.score > score:
                    score = ai_result.score
                if ai_result.severity > highest_severity:
                    highest_severity = ai_result.severity

            # Generate suggested action
            suggested_action = scoring_engine.generate_suggested_action(
                rule_matches,
                highest_severity,
            )
            if ai_result and ai_result.suggested_action:
                suggested_action = f"{suggested_action} {ai_result.suggested_action}"

            # Create finding
            finding = Finding(
                url=url,
                url_hash=url_hash,
                snapshot_id=snapshot_id,
                batch_id=batch_id,
                severity=highest_severity,
                score=score,
                rules_triggered=[m.to_dict() for m in rule_matches],
                diff_summary=diff_result.diff_summary,
                ai_rationale=ai_result.rationale if ai_result else "",
                suggested_action=suggested_action,
            )

            # Save finding
            firestore.save_finding(finding.finding_id, finding.to_dict())
            results["findings_created"] += 1

            if highest_severity >= Severity.HIGH:
                results["high_severity_count"] += 1

            metrics.increment("findings_created", labels={"severity": highest_severity.value})
            logger.info(
                f"Created finding for {url}",
                extra={
                    "url": url,
                    "finding_id": finding.finding_id,
                    "severity": highest_severity.value,
                    "score": score,
                }
            )

        except Exception as e:
            logger.error(f"Error processing snapshot {snapshot.get('url', 'unknown')}: {e}")
            metrics.increment("processing_errors")

    metrics.flush()
    return results


@app.route("/diff-score/single", methods=["POST"])
def diff_score_single():
    """Diff and score a single URL.

    Request body:
        - url: URL to check
        - batch_id: Current batch ID
        - previous_batch_id: Previous batch ID (optional)

    Returns:
        Diff and scoring results
    """
    try:
        data = request.get_json() or {}
        url = data.get("url")
        batch_id = data.get("batch_id")

        if not url or not batch_id:
            return jsonify({"error": "url and batch_id required"}), 400

        config = get_config_from_env()

        # Initialize components
        from shared.url_utils import URLNormalizer
        normalizer = URLNormalizer()
        url_hash = normalizer.get_url_hash(url)

        storage = StorageClient(
            bucket_name=config.storage.bucket,
            prefix=config.storage.snapshot_prefix,
        )

        # Load content
        current_text = storage.load_snapshot_text(batch_id, url_hash)
        current_meta = storage.load_snapshot_meta(batch_id, url_hash)

        previous_batch = data.get("previous_batch_id") or storage.get_previous_batch(batch_id)
        previous_text = ""
        previous_meta = {}

        if previous_batch:
            previous_text = storage.load_snapshot_text(previous_batch, url_hash)
            previous_meta = storage.load_snapshot_meta(previous_batch, url_hash)

        # Compute diff
        diff_engine = DiffEngine()
        diff_result = diff_engine.compute_diff(
            previous_text,
            current_text,
            previous_meta,
            current_meta,
        )

        # Run checklist
        checklist_engine = ChecklistEngine(config.checklist_rules)
        rule_matches = checklist_engine.evaluate(current_text, "", current_meta)

        # Calculate score
        scoring_engine = ScoringEngine()
        score = scoring_engine.calculate_score(rule_matches)
        severity = scoring_engine.get_highest_severity(rule_matches)

        return jsonify({
            "url": url,
            "has_changes": diff_result.has_changes,
            "diff_summary": diff_result.diff_summary,
            "change_percentage": diff_result.change_percentage,
            "title_changed": diff_result.title_changed,
            "links_added": len(diff_result.links_added),
            "links_removed": len(diff_result.links_removed),
            "score": score,
            "severity": severity.value,
            "rules_triggered": [m.to_dict() for m in rule_matches],
        })

    except Exception as e:
        logger.error(f"Single diff/score failed: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
