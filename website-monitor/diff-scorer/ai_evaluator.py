"""AI-based content evaluation using LLM."""

import json
import os
from dataclasses import dataclass
from typing import Optional

import httpx
from google.cloud import secretmanager

import sys
sys.path.insert(0, "/app")

from shared.config import AIConfig
from shared.models import Severity
from shared.storage import StorageClient
from shared.logging_utils import get_logger

logger = get_logger("ai-evaluator")


# Default prompt template
DEFAULT_PROMPT = """You are a security and content reviewer for a corporate website. Analyze the following website content changes and evaluate for potential security risks, information disclosure, and communication issues.

## Content to Review:

**URL:** {url}
**Title:** {title}

**New Content:**
{new_text}

**Changes Summary:**
{diff_summary}

## Evaluation Criteria:

1. **PII Exposure**: Personal information like emails, phone numbers, names
2. **Client Information**: Unauthorized disclosure of client names or project details
3. **Confidential Data**: NDA-protected information, internal documents
4. **Technical Leakage**: Internal IPs, API keys, credentials, architecture details
5. **Brand Consistency**: Language errors, inappropriate content
6. **External Links**: Suspicious or unauthorized external links
7. **Compliance**: GDPR, privacy policy violations

## Response Format (JSON):

{{
  "severity": "Info|Low|Medium|High|Critical",
  "score": 0-100,
  "findings": [
    {{
      "category": "category name",
      "description": "what was found",
      "location": "where in the content"
    }}
  ],
  "rationale": "brief explanation of the severity assessment",
  "suggested_action": "recommended actions to take"
}}

Provide your analysis:"""


@dataclass
class AIEvaluationResult:
    """Result from AI evaluation."""
    severity: Severity
    score: int
    findings: list
    rationale: str
    suggested_action: str
    raw_response: str = ""
    error: str = ""


class AIEvaluator:
    """AI-based content evaluator using LLM."""

    def __init__(self, config: AIConfig):
        """Initialize AI evaluator.

        Args:
            config: AI configuration
        """
        self.config = config
        self.enabled = config.enabled
        self.model = config.model
        self.prompt_template = None
        self._api_key = None

        if self.enabled:
            self._load_prompt_template()
            self._load_api_key()

    def _load_prompt_template(self):
        """Load prompt template from GCS or use default."""
        if self.config.prompt_template_gcs:
            try:
                # Parse GCS path
                path = self.config.prompt_template_gcs
                parts = path.replace("gs://", "").split("/", 1)
                bucket_name = parts[0]
                blob_path = parts[1] if len(parts) > 1 else ""

                storage = StorageClient(bucket_name, "")
                self.prompt_template = storage.load_snapshot(path)
                logger.info("Loaded AI prompt template from GCS")
            except Exception as e:
                logger.warning(f"Failed to load prompt template from GCS: {e}")
                self.prompt_template = DEFAULT_PROMPT
        else:
            self.prompt_template = DEFAULT_PROMPT

    def _load_api_key(self):
        """Load API key from environment or Secret Manager."""
        # Try environment variable first
        self._api_key = os.environ.get("OPENAI_API_KEY")

        if not self._api_key:
            # Try Secret Manager
            secret_name = os.environ.get(
                "AI_API_KEY_SECRET",
                "projects/vti-project/secrets/openai-api-key/versions/latest"
            )
            try:
                client = secretmanager.SecretManagerServiceClient()
                response = client.access_secret_version(name=secret_name)
                self._api_key = response.payload.data.decode("utf-8")
                logger.info("Loaded AI API key from Secret Manager")
            except Exception as e:
                logger.warning(f"Failed to load API key from Secret Manager: {e}")

    async def evaluate(
        self,
        url: str,
        title: str,
        new_text: str,
        diff_summary: str,
        old_text: str = "",
    ) -> AIEvaluationResult:
        """Evaluate content using AI.

        Args:
            url: Page URL
            title: Page title
            new_text: New content text
            diff_summary: Summary of changes
            old_text: Previous content (optional)

        Returns:
            AIEvaluationResult
        """
        if not self.enabled or not self._api_key:
            return AIEvaluationResult(
                severity=Severity.INFO,
                score=0,
                findings=[],
                rationale="AI evaluation disabled or API key not available",
                suggested_action="Manual review recommended",
            )

        try:
            # Prepare prompt
            prompt = self.prompt_template.format(
                url=url,
                title=title,
                new_text=new_text[:5000],  # Limit text length
                diff_summary=diff_summary,
            )

            # Call AI API
            response = await self._call_openai(prompt)

            # Parse response
            return self._parse_response(response)

        except Exception as e:
            logger.error(f"AI evaluation failed: {e}")
            return AIEvaluationResult(
                severity=Severity.INFO,
                score=0,
                findings=[],
                rationale="",
                suggested_action="",
                error=str(e),
            )

    async def _call_openai(self, prompt: str) -> str:
        """Call OpenAI API.

        Args:
            prompt: Prompt text

        Returns:
            Response text
        """
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {self._api_key}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model,
                    "messages": [
                        {
                            "role": "system",
                            "content": "You are a security and content reviewer. Always respond with valid JSON."
                        },
                        {
                            "role": "user",
                            "content": prompt
                        }
                    ],
                    "max_tokens": self.config.max_tokens,
                    "temperature": self.config.temperature,
                },
            )

            response.raise_for_status()
            data = response.json()

            return data["choices"][0]["message"]["content"]

    def _parse_response(self, response: str) -> AIEvaluationResult:
        """Parse AI response.

        Args:
            response: Raw response text

        Returns:
            AIEvaluationResult
        """
        try:
            # Try to extract JSON from response
            json_start = response.find("{")
            json_end = response.rfind("}") + 1

            if json_start >= 0 and json_end > json_start:
                json_str = response[json_start:json_end]
                data = json.loads(json_str)
            else:
                raise ValueError("No JSON found in response")

            return AIEvaluationResult(
                severity=Severity.from_string(data.get("severity", "Info")),
                score=int(data.get("score", 0)),
                findings=data.get("findings", []),
                rationale=data.get("rationale", ""),
                suggested_action=data.get("suggested_action", ""),
                raw_response=response,
            )

        except (json.JSONDecodeError, ValueError) as e:
            logger.warning(f"Failed to parse AI response: {e}")

            # Try to extract severity from text
            severity = Severity.INFO
            for level in ["Critical", "High", "Medium", "Low"]:
                if level.lower() in response.lower():
                    severity = Severity.from_string(level)
                    break

            return AIEvaluationResult(
                severity=severity,
                score=0,
                findings=[],
                rationale=response[:500],
                suggested_action="Review AI response manually",
                raw_response=response,
            )


class AnthropicEvaluator(AIEvaluator):
    """AI evaluator using Anthropic Claude API."""

    def _load_api_key(self):
        """Load Anthropic API key."""
        self._api_key = os.environ.get("ANTHROPIC_API_KEY")

        if not self._api_key:
            secret_name = os.environ.get(
                "AI_API_KEY_SECRET",
                "projects/vti-project/secrets/anthropic-api-key/versions/latest"
            )
            try:
                client = secretmanager.SecretManagerServiceClient()
                response = client.access_secret_version(name=secret_name)
                self._api_key = response.payload.data.decode("utf-8")
            except Exception as e:
                logger.warning(f"Failed to load Anthropic API key: {e}")

    async def _call_openai(self, prompt: str) -> str:
        """Call Anthropic Claude API.

        Args:
            prompt: Prompt text

        Returns:
            Response text
        """
        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                "https://api.anthropic.com/v1/messages",
                headers={
                    "x-api-key": self._api_key,
                    "anthropic-version": "2024-01-01",
                    "Content-Type": "application/json",
                },
                json={
                    "model": self.model or "claude-3-haiku-20240307",
                    "max_tokens": self.config.max_tokens,
                    "messages": [
                        {
                            "role": "user",
                            "content": prompt
                        }
                    ],
                },
            )

            response.raise_for_status()
            data = response.json()

            return data["content"][0]["text"]
