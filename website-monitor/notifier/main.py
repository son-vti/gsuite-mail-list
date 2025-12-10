"""Cloud Run entry point for Notifier Service."""

import asyncio
import base64
import json
import os
from datetime import datetime, timedelta
from typing import List

from flask import Flask, request, jsonify

import sys
sys.path.insert(0, "/app")

from shared.config import load_config, get_config_from_env
from shared.models import Finding, Severity
from shared.storage import FirestoreClient
from shared.logging_utils import setup_logging, get_logger, set_trace_id, MetricsCollector
from channels import (
    NotificationMessage,
    GoogleChatChannel,
    SlackChannel,
    EmailChannel,
    SMSChannel,
)


app = Flask(__name__)

# Setup logging
setup_logging("notifier", level=os.environ.get("LOG_LEVEL", "INFO"))
logger = get_logger("notifier")
metrics = MetricsCollector("notifier")

# Viewer URL template
VIEWER_URL = os.environ.get("VIEWER_URL", "https://viewer.example.com/findings")


@app.route("/", methods=["GET"])
def health():
    """Health check endpoint."""
    return jsonify({"status": "healthy", "service": "notifier"})


@app.route("/notify/dispatch", methods=["POST"])
def dispatch_notifications():
    """Dispatch notifications for findings.

    Request body:
        - finding_ids: List of finding IDs to notify about
        - channel_override: Optional channel to use (overrides config)
        - batch_id: Optional batch ID to process all findings from batch

    Returns:
        Dispatch results
    """
    try:
        # Get trace ID from header
        trace_id = request.headers.get("X-Cloud-Trace-Context", "")
        if trace_id:
            set_trace_id(trace_id.split("/")[0])

        # Parse request
        data = request.get_json() or {}
        finding_ids = data.get("finding_ids", [])
        batch_id = data.get("batch_id")
        channel_override = data.get("channel_override")

        # Load config
        config = get_config_from_env()

        # Get findings
        firestore = FirestoreClient(
            findings_collection=config.storage.firestore_collection_findings,
        )

        findings = []
        if batch_id:
            findings = firestore.get_findings_by_batch(batch_id)
            findings = [f for f in findings if not f.get("notified", False)]
        elif finding_ids:
            for finding_id in finding_ids:
                finding = firestore.get_finding(finding_id)
                if finding and not finding.get("notified", False):
                    findings.append(finding)

        if not findings:
            return jsonify({"status": "success", "message": "No findings to notify"})

        logger.info(f"Dispatching notifications for {len(findings)} findings")

        # Run async dispatch
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            results = loop.run_until_complete(
                dispatch_all(findings, config, channel_override)
            )
        finally:
            loop.close()

        return jsonify({
            "status": "success",
            "findings_processed": len(findings),
            **results,
        })

    except Exception as e:
        logger.error(f"Dispatch failed: {e}", exc_info=True)
        return jsonify({
            "status": "error",
            "error": str(e),
        }), 500


@app.route("/notify/pubsub", methods=["POST"])
def pubsub_handler():
    """Handle Pub/Sub push messages for automated notifications.

    Triggered by findings-created events.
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

        # Load config and dispatch
        config = get_config_from_env()

        firestore = FirestoreClient(
            findings_collection=config.storage.firestore_collection_findings,
        )

        # Get pending findings
        findings = firestore.get_findings_by_batch(batch_id)
        findings = [f for f in findings if not f.get("notified", False)]

        if not findings:
            return jsonify({"status": "success", "message": "No findings to notify"})

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            results = loop.run_until_complete(
                dispatch_all(findings, config, None)
            )
        finally:
            loop.close()

        return jsonify({"status": "success", **results})

    except Exception as e:
        logger.error(f"Pub/Sub processing failed: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


async def dispatch_all(findings: List[dict], config, channel_override: str = None) -> dict:
    """Dispatch notifications for all findings.

    Args:
        findings: List of finding dicts
        config: Configuration
        channel_override: Optional channel to use

    Returns:
        Dispatch results
    """
    results = {
        "notifications_sent": 0,
        "alarms_sent": 0,
        "channels_used": [],
    }

    # Separate alarms from notifications
    notification_threshold = Severity.from_string(config.thresholds.notification)
    alarm_threshold = Severity.from_string(config.thresholds.alarm)

    alarms = []
    notifications = []

    for finding in findings:
        severity = Severity.from_string(finding.get("severity", "Info"))

        if severity >= alarm_threshold:
            alarms.append(finding)
        elif severity >= notification_threshold:
            notifications.append(finding)

    # Build channels
    channels = []
    channels_used = []

    if channel_override:
        # Use specific channel
        if channel_override == "google_chat" and config.notify.google_chat.enabled:
            channels.append(GoogleChatChannel(config.notify.google_chat.webhook_secret))
            channels_used.append("google_chat")
        elif channel_override == "slack" and config.notify.slack.enabled:
            channels.append(SlackChannel(config.notify.slack.webhook_secret))
            channels_used.append("slack")
        elif channel_override == "email" and config.notify.email.enabled:
            channels.append(EmailChannel(
                config.notify.email.to,
                config.notify.email.from_address,
            ))
            channels_used.append("email")
    else:
        # Use all enabled channels
        if config.notify.google_chat.enabled:
            channels.append(GoogleChatChannel(config.notify.google_chat.webhook_secret))
            channels_used.append("google_chat")

        if config.notify.slack.enabled:
            channels.append(SlackChannel(config.notify.slack.webhook_secret))
            channels_used.append("slack")

        if config.notify.email.enabled:
            channels.append(EmailChannel(
                config.notify.email.to,
                config.notify.email.from_address,
            ))
            channels_used.append("email")

        if config.notify.sms.enabled:
            channels.append(SMSChannel(
                config.notify.sms.webhook_secret,
                config.notify.sms.to,
            ))
            channels_used.append("sms")

    if not channels:
        logger.warning("No notification channels configured")
        return results

    # Send alarm notifications (high priority, possibly individual)
    if alarms:
        alarm_messages = [
            _finding_to_message(f, is_alarm=True)
            for f in alarms
        ]

        for channel in channels:
            try:
                # For alarms, send individually or as urgent batch
                if len(alarm_messages) <= 3:
                    for msg in alarm_messages:
                        await channel.send(msg)
                else:
                    await channel.send_batch(alarm_messages)

                results["alarms_sent"] += len(alarms)
            except Exception as e:
                logger.error(f"Failed to send alarms via {type(channel).__name__}: {e}")

    # Send regular notifications (batched)
    if notifications:
        notification_messages = [
            _finding_to_message(f, is_alarm=False)
            for f in notifications
        ]

        for channel in channels:
            try:
                await channel.send_batch(notification_messages)
                results["notifications_sent"] += len(notifications)
            except Exception as e:
                logger.error(f"Failed to send notifications via {type(channel).__name__}: {e}")

    # Mark findings as notified
    firestore = FirestoreClient()
    finding_ids = [f.get("finding_id") for f in findings if f.get("finding_id")]
    if finding_ids:
        firestore.mark_findings_notified(finding_ids, channels_used)

    results["channels_used"] = channels_used
    metrics.increment("notifications_sent", results["notifications_sent"])
    metrics.increment("alarms_sent", results["alarms_sent"])
    metrics.flush()

    return results


def _finding_to_message(finding: dict, is_alarm: bool) -> NotificationMessage:
    """Convert finding dict to NotificationMessage.

    Args:
        finding: Finding dictionary
        is_alarm: Whether this is an alarm

    Returns:
        NotificationMessage
    """
    url = finding.get("url", "")
    finding_id = finding.get("finding_id", "")
    severity = Severity.from_string(finding.get("severity", "Info"))

    # Build title
    prefix = "ALARM" if is_alarm else "Change Detected"
    title = f"[{severity.value}] {prefix}"

    # Build body
    body_parts = []

    if finding.get("diff_summary"):
        body_parts.append(finding["diff_summary"])

    rules = finding.get("rules_triggered", [])
    if rules:
        rule_ids = [r.get("rule_id", "") for r in rules[:5]]
        body_parts.append(f"Rules: {', '.join(rule_ids)}")

    if finding.get("suggested_action"):
        body_parts.append(f"Action: {finding['suggested_action'][:200]}")

    body = "\n".join(body_parts) or "Content changes detected"

    # Build viewer link
    viewer_link = f"{VIEWER_URL}/{finding_id}" if finding_id else url

    return NotificationMessage(
        title=title,
        body=body,
        severity=severity,
        url=url,
        finding_id=finding_id,
        viewer_link=viewer_link,
        is_alarm=is_alarm,
    )


@app.route("/notify/test", methods=["POST"])
def test_notification():
    """Send a test notification.

    Request body:
        - channel: Channel to test (google_chat, slack, email, sms)
        - message: Optional custom message

    Returns:
        Test result
    """
    try:
        data = request.get_json() or {}
        channel_name = data.get("channel", "google_chat")
        custom_message = data.get("message", "This is a test notification from VTI Website Monitor")

        config = get_config_from_env()

        # Create test message
        message = NotificationMessage(
            title="[Test] Website Monitor Notification",
            body=custom_message,
            severity=Severity.INFO,
            url="https://vti.com.vn/ja/",
            finding_id="test-001",
            viewer_link=f"{VIEWER_URL}/test-001",
            is_alarm=False,
        )

        # Get channel
        channel = None
        if channel_name == "google_chat" and config.notify.google_chat.enabled:
            channel = GoogleChatChannel(config.notify.google_chat.webhook_secret)
        elif channel_name == "slack" and config.notify.slack.enabled:
            channel = SlackChannel(config.notify.slack.webhook_secret)
        elif channel_name == "email" and config.notify.email.enabled:
            channel = EmailChannel(
                config.notify.email.to,
                config.notify.email.from_address,
            )

        if not channel:
            return jsonify({"error": f"Channel {channel_name} not enabled"}), 400

        # Send test
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            success = loop.run_until_complete(channel.send(message))
        finally:
            loop.close()

        if success:
            return jsonify({"status": "success", "message": f"Test notification sent via {channel_name}"})
        else:
            return jsonify({"status": "error", "message": "Failed to send test notification"}), 500

    except Exception as e:
        logger.error(f"Test notification failed: {e}", exc_info=True)
        return jsonify({"error": str(e)}), 500


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 8080))
    app.run(host="0.0.0.0", port=port, debug=False)
