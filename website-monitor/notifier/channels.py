"""Notification channel implementations."""

import json
import os
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import List, Optional

import httpx
from google.cloud import secretmanager
from google.oauth2 import service_account
from googleapiclient.discovery import build
import base64
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

import sys
sys.path.insert(0, "/app")

from shared.models import Finding, Severity
from shared.logging_utils import get_logger

logger = get_logger("notifier-channels")


@dataclass
class NotificationMessage:
    """A notification message to send."""
    title: str
    body: str
    severity: Severity
    url: str
    finding_id: str
    viewer_link: str = ""
    is_alarm: bool = False


class NotificationChannel(ABC):
    """Base class for notification channels."""

    @abstractmethod
    async def send(self, message: NotificationMessage) -> bool:
        """Send a notification.

        Args:
            message: Message to send

        Returns:
            True if sent successfully
        """
        pass

    @abstractmethod
    async def send_batch(self, messages: List[NotificationMessage]) -> bool:
        """Send a batch of notifications.

        Args:
            messages: Messages to send

        Returns:
            True if all sent successfully
        """
        pass


class GoogleChatChannel(NotificationChannel):
    """Google Chat webhook notification channel."""

    def __init__(self, webhook_secret: str):
        """Initialize Google Chat channel.

        Args:
            webhook_secret: Secret Manager path to webhook URL
        """
        self.webhook_url = self._load_secret(webhook_secret)

    def _load_secret(self, secret_path: str) -> str:
        """Load secret from Secret Manager."""
        try:
            client = secretmanager.SecretManagerServiceClient()
            response = client.access_secret_version(name=secret_path)
            return response.payload.data.decode("utf-8")
        except Exception as e:
            logger.error(f"Failed to load webhook secret: {e}")
            return ""

    async def send(self, message: NotificationMessage) -> bool:
        """Send a single notification to Google Chat."""
        if not self.webhook_url:
            return False

        try:
            card = self._build_card(message)

            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    self.webhook_url,
                    json=card,
                    headers={"Content-Type": "application/json"},
                )
                response.raise_for_status()
                return True

        except Exception as e:
            logger.error(f"Failed to send Google Chat notification: {e}")
            return False

    async def send_batch(self, messages: List[NotificationMessage]) -> bool:
        """Send batch notification to Google Chat."""
        if not messages:
            return True

        # Create summary card for batch
        card = self._build_batch_card(messages)

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    self.webhook_url,
                    json=card,
                    headers={"Content-Type": "application/json"},
                )
                response.raise_for_status()
                return True

        except Exception as e:
            logger.error(f"Failed to send Google Chat batch notification: {e}")
            return False

    def _build_card(self, message: NotificationMessage) -> dict:
        """Build Google Chat card for single message."""
        severity_colors = {
            Severity.INFO: "#4285F4",
            Severity.LOW: "#34A853",
            Severity.MEDIUM: "#FBBC05",
            Severity.HIGH: "#EA4335",
            Severity.CRITICAL: "#9C27B0",
        }

        icon = "WARNING" if message.is_alarm else "BOOKMARK"
        color = severity_colors.get(message.severity, "#757575")

        return {
            "cardsV2": [{
                "cardId": message.finding_id,
                "card": {
                    "header": {
                        "title": message.title,
                        "subtitle": f"Severity: {message.severity.value}",
                        "imageUrl": f"https://fonts.gstatic.com/s/i/short-term/release/googlesymbols/{icon.lower()}/default/48px.svg",
                        "imageType": "CIRCLE",
                    },
                    "sections": [
                        {
                            "widgets": [
                                {
                                    "decoratedText": {
                                        "topLabel": "URL",
                                        "text": message.url,
                                    }
                                },
                                {
                                    "decoratedText": {
                                        "topLabel": "Details",
                                        "text": message.body[:500],
                                        "wrapText": True,
                                    }
                                },
                            ]
                        },
                        {
                            "widgets": [
                                {
                                    "buttonList": {
                                        "buttons": [
                                            {
                                                "text": "View Diff",
                                                "onClick": {
                                                    "openLink": {
                                                        "url": message.viewer_link or message.url
                                                    }
                                                }
                                            }
                                        ]
                                    }
                                }
                            ]
                        }
                    ]
                }
            }]
        }

    def _build_batch_card(self, messages: List[NotificationMessage]) -> dict:
        """Build Google Chat card for batch messages."""
        # Count by severity
        severity_counts = {}
        for msg in messages:
            severity_counts[msg.severity.value] = severity_counts.get(msg.severity.value, 0) + 1

        # Get highest severity
        alarms = [m for m in messages if m.is_alarm]
        has_alarm = len(alarms) > 0

        title = f"{'ALARM' if has_alarm else 'Notification'}: {len(messages)} changes detected"

        # Build summary
        summary_lines = []
        for severity in ["Critical", "High", "Medium", "Low", "Info"]:
            if severity in severity_counts:
                summary_lines.append(f"{severity}: {severity_counts[severity]}")

        # Build URL list (top 5)
        url_list = "\n".join([f"• {m.url}" for m in messages[:5]])
        if len(messages) > 5:
            url_list += f"\n... and {len(messages) - 5} more"

        return {
            "cardsV2": [{
                "cardId": "batch-notification",
                "card": {
                    "header": {
                        "title": title,
                        "subtitle": " | ".join(summary_lines),
                        "imageUrl": "https://fonts.gstatic.com/s/i/short-term/release/googlesymbols/monitoring/default/48px.svg",
                        "imageType": "CIRCLE",
                    },
                    "sections": [
                        {
                            "header": "Affected URLs",
                            "widgets": [
                                {
                                    "decoratedText": {
                                        "text": url_list,
                                        "wrapText": True,
                                    }
                                }
                            ]
                        }
                    ]
                }
            }]
        }


class SlackChannel(NotificationChannel):
    """Slack webhook notification channel."""

    def __init__(self, webhook_secret: str):
        """Initialize Slack channel.

        Args:
            webhook_secret: Secret Manager path to webhook URL
        """
        self.webhook_url = self._load_secret(webhook_secret)

    def _load_secret(self, secret_path: str) -> str:
        """Load secret from Secret Manager."""
        try:
            client = secretmanager.SecretManagerServiceClient()
            response = client.access_secret_version(name=secret_path)
            return response.payload.data.decode("utf-8")
        except Exception as e:
            logger.error(f"Failed to load Slack webhook secret: {e}")
            return ""

    async def send(self, message: NotificationMessage) -> bool:
        """Send a single notification to Slack."""
        if not self.webhook_url:
            return False

        try:
            payload = self._build_message(message)

            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    self.webhook_url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                response.raise_for_status()
                return True

        except Exception as e:
            logger.error(f"Failed to send Slack notification: {e}")
            return False

    async def send_batch(self, messages: List[NotificationMessage]) -> bool:
        """Send batch notification to Slack."""
        if not messages:
            return True

        payload = self._build_batch_message(messages)

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                response = await client.post(
                    self.webhook_url,
                    json=payload,
                    headers={"Content-Type": "application/json"},
                )
                response.raise_for_status()
                return True

        except Exception as e:
            logger.error(f"Failed to send Slack batch notification: {e}")
            return False

    def _build_message(self, message: NotificationMessage) -> dict:
        """Build Slack message for single notification."""
        severity_emoji = {
            Severity.INFO: ":information_source:",
            Severity.LOW: ":white_check_mark:",
            Severity.MEDIUM: ":warning:",
            Severity.HIGH: ":rotating_light:",
            Severity.CRITICAL: ":fire:",
        }

        emoji = severity_emoji.get(message.severity, ":bell:")

        return {
            "blocks": [
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": f"{emoji} {message.title}",
                    }
                },
                {
                    "type": "section",
                    "fields": [
                        {
                            "type": "mrkdwn",
                            "text": f"*Severity:* {message.severity.value}"
                        },
                        {
                            "type": "mrkdwn",
                            "text": f"*URL:* <{message.url}|View Page>"
                        }
                    ]
                },
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": message.body[:500]
                    }
                },
                {
                    "type": "actions",
                    "elements": [
                        {
                            "type": "button",
                            "text": {
                                "type": "plain_text",
                                "text": "View Diff"
                            },
                            "url": message.viewer_link or message.url
                        }
                    ]
                }
            ]
        }

    def _build_batch_message(self, messages: List[NotificationMessage]) -> dict:
        """Build Slack message for batch notification."""
        alarms = [m for m in messages if m.is_alarm]
        title = f":rotating_light: ALARM" if alarms else ":bell: Website Changes Detected"

        # Count by severity
        severity_counts = {}
        for msg in messages:
            severity_counts[msg.severity.value] = severity_counts.get(msg.severity.value, 0) + 1

        summary = " | ".join([f"{k}: {v}" for k, v in severity_counts.items()])

        # URL list
        url_list = "\n".join([f"• <{m.url}|{m.url[:50]}...>" for m in messages[:5]])
        if len(messages) > 5:
            url_list += f"\n... and {len(messages) - 5} more"

        return {
            "blocks": [
                {
                    "type": "header",
                    "text": {
                        "type": "plain_text",
                        "text": f"{title}: {len(messages)} changes"
                    }
                },
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"*Summary:* {summary}"
                    }
                },
                {
                    "type": "section",
                    "text": {
                        "type": "mrkdwn",
                        "text": f"*Affected URLs:*\n{url_list}"
                    }
                }
            ]
        }


class EmailChannel(NotificationChannel):
    """Email notification channel using Gmail API."""

    def __init__(self, to_addresses: List[str], from_address: str):
        """Initialize Email channel.

        Args:
            to_addresses: List of recipient addresses
            from_address: Sender address
        """
        self.to_addresses = to_addresses
        self.from_address = from_address
        self.service = self._build_service()

    def _build_service(self):
        """Build Gmail API service."""
        try:
            # Use default credentials (service account)
            credentials_path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
            if credentials_path:
                credentials = service_account.Credentials.from_service_account_file(
                    credentials_path,
                    scopes=["https://www.googleapis.com/auth/gmail.send"]
                )
                # Delegate to sender address
                credentials = credentials.with_subject(self.from_address)
                return build("gmail", "v1", credentials=credentials)
        except Exception as e:
            logger.error(f"Failed to build Gmail service: {e}")
        return None

    async def send(self, message: NotificationMessage) -> bool:
        """Send a single email notification."""
        if not self.service:
            return False

        try:
            email = self._build_email(message)
            raw = base64.urlsafe_b64encode(email.as_bytes()).decode("utf-8")

            self.service.users().messages().send(
                userId="me",
                body={"raw": raw}
            ).execute()

            return True

        except Exception as e:
            logger.error(f"Failed to send email notification: {e}")
            return False

    async def send_batch(self, messages: List[NotificationMessage]) -> bool:
        """Send batch email notification."""
        if not messages or not self.service:
            return True

        try:
            email = self._build_batch_email(messages)
            raw = base64.urlsafe_b64encode(email.as_bytes()).decode("utf-8")

            self.service.users().messages().send(
                userId="me",
                body={"raw": raw}
            ).execute()

            return True

        except Exception as e:
            logger.error(f"Failed to send batch email notification: {e}")
            return False

    def _build_email(self, message: NotificationMessage) -> MIMEMultipart:
        """Build email for single notification."""
        email = MIMEMultipart("alternative")
        email["Subject"] = f"[{message.severity.value}] Website Change: {message.url[:50]}"
        email["From"] = self.from_address
        email["To"] = ", ".join(self.to_addresses)

        # Plain text version
        text_content = f"""
Website Change Detected

URL: {message.url}
Severity: {message.severity.value}

{message.body}

View Diff: {message.viewer_link or message.url}
        """

        # HTML version
        severity_colors = {
            "Info": "#4285F4",
            "Low": "#34A853",
            "Medium": "#FBBC05",
            "High": "#EA4335",
            "Critical": "#9C27B0",
        }
        color = severity_colors.get(message.severity.value, "#757575")

        html_content = f"""
        <html>
        <body style="font-family: Arial, sans-serif;">
            <h2 style="color: {color};">Website Change Detected</h2>
            <p><strong>URL:</strong> <a href="{message.url}">{message.url}</a></p>
            <p><strong>Severity:</strong> <span style="color: {color};">{message.severity.value}</span></p>
            <hr/>
            <p>{message.body}</p>
            <hr/>
            <p><a href="{message.viewer_link or message.url}" style="background: {color}; color: white; padding: 10px 20px; text-decoration: none; border-radius: 5px;">View Diff</a></p>
        </body>
        </html>
        """

        email.attach(MIMEText(text_content, "plain"))
        email.attach(MIMEText(html_content, "html"))

        return email

    def _build_batch_email(self, messages: List[NotificationMessage]) -> MIMEMultipart:
        """Build email for batch notification."""
        alarms = [m for m in messages if m.is_alarm]
        subject_prefix = "ALARM" if alarms else "Notification"

        # Count by severity
        severity_counts = {}
        for msg in messages:
            severity_counts[msg.severity.value] = severity_counts.get(msg.severity.value, 0) + 1

        email = MIMEMultipart("alternative")
        email["Subject"] = f"[{subject_prefix}] {len(messages)} Website Changes Detected"
        email["From"] = self.from_address
        email["To"] = ", ".join(self.to_addresses)

        # Build URL list
        url_list_text = "\n".join([f"• [{m.severity.value}] {m.url}" for m in messages])
        summary = " | ".join([f"{k}: {v}" for k, v in severity_counts.items()])

        text_content = f"""
Website Changes Detected: {len(messages)} total

Summary: {summary}

Affected URLs:
{url_list_text}
        """

        # HTML version
        url_rows = ""
        for msg in messages:
            color = "#EA4335" if msg.severity >= Severity.HIGH else "#FBBC05" if msg.severity >= Severity.MEDIUM else "#34A853"
            url_rows += f"<tr><td style='color: {color};'>{msg.severity.value}</td><td><a href='{msg.url}'>{msg.url}</a></td></tr>"

        html_content = f"""
        <html>
        <body style="font-family: Arial, sans-serif;">
            <h2>Website Changes Detected: {len(messages)} total</h2>
            <p><strong>Summary:</strong> {summary}</p>
            <hr/>
            <table style="border-collapse: collapse; width: 100%;">
                <tr style="background: #f0f0f0;">
                    <th style="padding: 8px; text-align: left;">Severity</th>
                    <th style="padding: 8px; text-align: left;">URL</th>
                </tr>
                {url_rows}
            </table>
        </body>
        </html>
        """

        email.attach(MIMEText(text_content, "plain"))
        email.attach(MIMEText(html_content, "html"))

        return email


class SMSChannel(NotificationChannel):
    """SMS notification channel using Twilio."""

    def __init__(self, twilio_secret: str, to_numbers: List[str]):
        """Initialize SMS channel.

        Args:
            twilio_secret: Secret Manager path to Twilio credentials
            to_numbers: List of recipient phone numbers
        """
        self.to_numbers = to_numbers
        self.account_sid = ""
        self.auth_token = ""
        self.from_number = ""
        self._load_credentials(twilio_secret)

    def _load_credentials(self, secret_path: str):
        """Load Twilio credentials from Secret Manager."""
        try:
            client = secretmanager.SecretManagerServiceClient()
            response = client.access_secret_version(name=secret_path)
            credentials = json.loads(response.payload.data.decode("utf-8"))
            self.account_sid = credentials.get("account_sid", "")
            self.auth_token = credentials.get("auth_token", "")
            self.from_number = credentials.get("from_number", "")
        except Exception as e:
            logger.error(f"Failed to load Twilio credentials: {e}")

    async def send(self, message: NotificationMessage) -> bool:
        """Send a single SMS notification."""
        if not self.account_sid:
            return False

        # Only send SMS for critical alerts
        if message.severity < Severity.CRITICAL:
            return True

        try:
            sms_body = f"[{message.severity.value}] {message.title[:50]}\n{message.url[:100]}"

            async with httpx.AsyncClient(timeout=30.0) as client:
                for number in self.to_numbers:
                    response = await client.post(
                        f"https://api.twilio.com/2010-04-01/Accounts/{self.account_sid}/Messages.json",
                        auth=(self.account_sid, self.auth_token),
                        data={
                            "From": self.from_number,
                            "To": number,
                            "Body": sms_body,
                        },
                    )
                    response.raise_for_status()

            return True

        except Exception as e:
            logger.error(f"Failed to send SMS notification: {e}")
            return False

    async def send_batch(self, messages: List[NotificationMessage]) -> bool:
        """Send batch SMS notification."""
        # For SMS, only send for critical findings
        critical = [m for m in messages if m.severity >= Severity.CRITICAL]
        if not critical:
            return True

        sms_body = f"CRITICAL ALERT: {len(critical)} critical website changes detected. Check email for details."

        try:
            async with httpx.AsyncClient(timeout=30.0) as client:
                for number in self.to_numbers:
                    response = await client.post(
                        f"https://api.twilio.com/2010-04-01/Accounts/{self.account_sid}/Messages.json",
                        auth=(self.account_sid, self.auth_token),
                        data={
                            "From": self.from_number,
                            "To": number,
                            "Body": sms_body,
                        },
                    )
                    response.raise_for_status()

            return True

        except Exception as e:
            logger.error(f"Failed to send batch SMS notification: {e}")
            return False
