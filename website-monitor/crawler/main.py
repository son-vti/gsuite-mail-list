"""Cloud Run entry point for Crawler Service."""

import asyncio
import os
from datetime import datetime

from flask import Flask, request, jsonify
from google.cloud import pubsub_v1

import sys
sys.path.insert(0, "/app")

from shared.config import load_config, get_config_from_env
from shared.logging_utils import setup_logging, get_logger, set_trace_id
from crawler import run_crawl


app = Flask(__name__)

# Setup logging
setup_logging("crawler", level=os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger("crawler")

# Pub/Sub publisher for notifying diff service
publisher = None
DIFF_TOPIC = os.environ.get("DIFF_TOPIC", "projects/vti-project/topics/crawl-completed")


def get_publisher():
    """Get or create Pub/Sub publisher."""
    global publisher
    if publisher is None:
        publisher = pubsub_v1.PublisherClient()
    return publisher


@app.route("/", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({"status": "healthy", "service": "crawler"})


@app.route("/crawl/run", methods=["POST"])
def run_crawl_endpoint():
    """Run a crawl job.

    Request body:
        - config_path: Path to config file (local or GCS)
        - inline_config: Inline YAML config (optional, overrides config_path)

    Returns:
        Batch results
    """
    try:
        # Get trace ID from header if available
        trace_id = request.headers.get("X-Cloud-Trace-Context", "")
        if trace_id:
            set_trace_id(trace_id.split("/")[0])

        # Parse request
        data = request.get_json() or {}

        # Load config
        if "inline_config" in data:
            import yaml
            from shared.config import _parse_config
            config = _parse_config(yaml.safe_load(data["inline_config"]))
        elif "config_path" in data:
            config = load_config(data["config_path"])
        else:
            config = get_config_from_env()

        logger.info(
            f"Starting crawl with {len(config.seeds)} seeds",
            extra={"seeds": config.seeds}
        )

        # Run crawl
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            batch = loop.run_until_complete(run_crawl(config))
        finally:
            loop.close()

        # Publish completion event
        if batch.status == "completed" and batch.pages_changed > 0:
            try:
                pub = get_publisher()
                import json
                message = json.dumps({
                    "batch_id": batch.batch_id,
                    "pages_fetched": batch.pages_fetched,
                    "pages_changed": batch.pages_changed,
                    "timestamp": datetime.utcnow().isoformat(),
                })
                pub.publish(DIFF_TOPIC, message.encode("utf-8"))
                logger.info(f"Published crawl completion event for batch {batch.batch_id}")
            except Exception as e:
                logger.error(f"Failed to publish completion event: {e}")

        return jsonify({
            "status": "success",
            "batch_id": batch.batch_id,
            "pages_fetched": batch.pages_fetched,
            "pages_changed": batch.pages_changed,
            "pages_failed": batch.pages_failed,
            "duration_seconds": (
                (batch.completed_at - batch.started_at).total_seconds()
                if batch.completed_at else None
            ),
        })

    except Exception as e:
        logger.error(f"Crawl failed: {e}", exc_info=True)
        return jsonify({
            "status": "error",
            "error": str(e),
        }), 500


@app.route("/crawl/status/<batch_id>", methods=["GET"])
def get_batch_status(batch_id: str):
    """Get status of a crawl batch.

    Args:
        batch_id: Batch ID

    Returns:
        Batch status
    """
    try:
        from shared.storage import FirestoreClient

        firestore = FirestoreClient()
        batch = firestore.get_batch(batch_id)

        if batch is None:
            return jsonify({"error": "Batch not found"}), 404

        return jsonify(batch)

    except Exception as e:
        logger.error(f"Error getting batch status: {e}")
        return jsonify({"error": str(e)}), 500


@app.route("/crawl/batches", methods=["GET"])
def list_batches():
    """List recent crawl batches.

    Query params:
        - limit: Maximum number of batches (default 10)

    Returns:
        List of batches
    """
    try:
        from shared.storage import FirestoreClient

        limit = request.args.get("limit", 10, type=int)

        firestore = FirestoreClient()
        batches = firestore.list_batches(limit=limit)

        return jsonify({"batches": batches})

    except Exception as e:
        logger.error(f"Error listing batches: {e}")
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
