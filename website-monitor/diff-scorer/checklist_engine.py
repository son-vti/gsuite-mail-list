"""Checklist engine for rule-based content evaluation."""

import re
from dataclasses import dataclass
from typing import List, Optional
from bs4 import BeautifulSoup

import sys
sys.path.insert(0, "/app")

from shared.config import ChecklistRule
from shared.models import RuleMatch, Severity
from shared.logging_utils import get_logger

logger = get_logger("checklist-engine")


class ChecklistEngine:
    """Engine for evaluating content against checklist rules."""

    def __init__(self, rules: List[ChecklistRule]):
        """Initialize checklist engine.

        Args:
            rules: List of checklist rules
        """
        self.rules = rules
        self._compiled_rules = {}
        self._compile_rules()

    def _compile_rules(self):
        """Pre-compile regex patterns for performance."""
        for rule in self.rules:
            if rule.type == "regex" and rule.pattern:
                try:
                    self._compiled_rules[rule.id] = re.compile(
                        rule.pattern,
                        re.IGNORECASE | re.MULTILINE
                    )
                except re.error as e:
                    logger.error(f"Invalid regex pattern in rule {rule.id}: {e}")

    def evaluate(
        self,
        text: str,
        html: str = "",
        metadata: dict = None,
    ) -> List[RuleMatch]:
        """Evaluate content against all rules.

        Args:
            text: Plain text content
            html: HTML content (optional, for meta rules)
            metadata: Page metadata (optional)

        Returns:
            List of matched rules
        """
        metadata = metadata or {}
        matches = []

        for rule in self.rules:
            rule_matches = self._evaluate_rule(rule, text, html, metadata)
            matches.extend(rule_matches)

        return matches

    def _evaluate_rule(
        self,
        rule: ChecklistRule,
        text: str,
        html: str,
        metadata: dict,
    ) -> List[RuleMatch]:
        """Evaluate a single rule against content.

        Args:
            rule: Checklist rule
            text: Plain text content
            html: HTML content
            metadata: Page metadata

        Returns:
            List of matches for this rule
        """
        matches = []

        if rule.type == "regex":
            matches.extend(self._evaluate_regex_rule(rule, text))

        elif rule.type == "keyword":
            matches.extend(self._evaluate_keyword_rule(rule, text))

        elif rule.type == "meta_keyword":
            matches.extend(self._evaluate_meta_keyword_rule(rule, html, metadata))

        return matches

    def _evaluate_regex_rule(
        self,
        rule: ChecklistRule,
        text: str,
    ) -> List[RuleMatch]:
        """Evaluate regex rule against text.

        Args:
            rule: Regex rule
            text: Text content

        Returns:
            List of matches
        """
        matches = []
        pattern = self._compiled_rules.get(rule.id)

        if not pattern:
            return matches

        # Find all matches
        for match in pattern.finditer(text):
            matched_text = match.group()

            # Get line number
            line_number = text[:match.start()].count("\n") + 1

            # Get context (surrounding text)
            start = max(0, match.start() - 50)
            end = min(len(text), match.end() + 50)
            context = text[start:end].strip()

            matches.append(RuleMatch(
                rule_id=rule.id,
                rule_type=rule.type,
                severity=Severity.from_string(rule.severity),
                description=rule.description,
                matched_text=matched_text,
                location="body",
                line_number=line_number,
            ))

            # Limit matches per rule
            if len(matches) >= 10:
                break

        return matches

    def _evaluate_keyword_rule(
        self,
        rule: ChecklistRule,
        text: str,
    ) -> List[RuleMatch]:
        """Evaluate keyword rule against text.

        Args:
            rule: Keyword rule
            text: Text content

        Returns:
            List of matches
        """
        matches = []
        text_lower = text.lower()

        for keyword in rule.keywords:
            keyword_lower = keyword.lower()

            # Find occurrences
            start = 0
            occurrences = 0
            while True:
                idx = text_lower.find(keyword_lower, start)
                if idx == -1:
                    break

                occurrences += 1
                line_number = text[:idx].count("\n") + 1

                # Get context
                context_start = max(0, idx - 30)
                context_end = min(len(text), idx + len(keyword) + 30)
                context = text[context_start:context_end].strip()

                matches.append(RuleMatch(
                    rule_id=rule.id,
                    rule_type=rule.type,
                    severity=Severity.from_string(rule.severity),
                    description=f"{rule.description}: '{keyword}'",
                    matched_text=keyword,
                    location="body",
                    line_number=line_number,
                ))

                start = idx + len(keyword)

                # Limit per keyword
                if occurrences >= 5:
                    break

        return matches

    def _evaluate_meta_keyword_rule(
        self,
        rule: ChecklistRule,
        html: str,
        metadata: dict,
    ) -> List[RuleMatch]:
        """Evaluate meta keyword rule against HTML meta tags.

        Args:
            rule: Meta keyword rule
            html: HTML content
            metadata: Page metadata

        Returns:
            List of matches
        """
        matches = []

        if not html:
            return matches

        soup = BeautifulSoup(html, "html.parser")

        for field in rule.fields:
            # Get field value
            value = ""

            if field.startswith("og:"):
                tag = soup.find("meta", attrs={"property": field})
                value = tag.get("content", "") if tag else ""
            elif field == "title":
                tag = soup.find("title")
                value = tag.get_text(strip=True) if tag else ""
            else:
                tag = soup.find("meta", attrs={"name": field})
                value = tag.get("content", "") if tag else ""

            # Also check metadata dict
            if not value:
                field_key = field.replace(":", "_").replace("-", "_")
                value = metadata.get(field_key, "")

            if not value:
                continue

            # Check keywords
            value_lower = value.lower()
            for keyword in rule.keywords:
                if keyword.lower() in value_lower:
                    matches.append(RuleMatch(
                        rule_id=rule.id,
                        rule_type=rule.type,
                        severity=Severity.from_string(rule.severity),
                        description=f"{rule.description}: '{keyword}' in {field}",
                        matched_text=keyword,
                        location=f"meta:{field}",
                        line_number=0,
                    ))

        return matches


class ScoringEngine:
    """Engine for calculating risk scores from rule matches."""

    def __init__(self, weights: dict = None, score_mapping: list = None):
        """Initialize scoring engine.

        Args:
            weights: Severity -> weight mapping
            score_mapping: Score -> severity mapping
        """
        self.weights = weights or {
            "Info": 5,
            "Low": 15,
            "Medium": 35,
            "High": 65,
            "Critical": 100,
        }
        self.score_mapping = score_mapping or [
            {"max_score": 10, "severity": "Info"},
            {"max_score": 25, "severity": "Low"},
            {"max_score": 50, "severity": "Medium"},
            {"max_score": 80, "severity": "High"},
            {"max_score": 100, "severity": "Critical"},
        ]

    def calculate_score(self, matches: List[RuleMatch]) -> int:
        """Calculate overall risk score from matches.

        Args:
            matches: List of rule matches

        Returns:
            Score (0-100)
        """
        if not matches:
            return 0

        # Sum weights for all matches
        total = 0
        for match in matches:
            severity_name = match.severity.value
            weight = self.weights.get(severity_name, 5)
            total += weight

        # Cap at 100
        return min(total, 100)

    def get_overall_severity(self, score: int) -> Severity:
        """Get overall severity from score.

        Args:
            score: Risk score

        Returns:
            Severity level
        """
        for mapping in self.score_mapping:
            if score <= mapping["max_score"]:
                return Severity.from_string(mapping["severity"])

        return Severity.CRITICAL

    def get_highest_severity(self, matches: List[RuleMatch]) -> Severity:
        """Get highest severity from matches.

        Args:
            matches: List of rule matches

        Returns:
            Highest severity level
        """
        if not matches:
            return Severity.INFO

        severity_order = [
            Severity.INFO,
            Severity.LOW,
            Severity.MEDIUM,
            Severity.HIGH,
            Severity.CRITICAL,
        ]

        highest = Severity.INFO
        for match in matches:
            if severity_order.index(match.severity) > severity_order.index(highest):
                highest = match.severity

        return highest

    def generate_suggested_action(
        self,
        matches: List[RuleMatch],
        severity: Severity,
    ) -> str:
        """Generate suggested action based on matches.

        Args:
            matches: List of rule matches
            severity: Overall severity

        Returns:
            Suggested action text
        """
        if not matches:
            return "No issues detected."

        # Group by rule type
        rule_ids = set(m.rule_id for m in matches)

        actions = []

        if severity >= Severity.CRITICAL:
            actions.append("URGENT: Immediate review required.")

        if severity >= Severity.HIGH:
            actions.append("Escalate to security team.")

        # Specific actions based on rules
        for rule_id in rule_ids:
            if "PII" in rule_id:
                actions.append("Review for PII exposure and consider removal.")
            elif "CLIENT" in rule_id:
                actions.append("Verify client name disclosure is authorized.")
            elif "CONFIDENTIAL" in rule_id:
                actions.append("Check for unauthorized confidential information.")
            elif "TECH_INFO" in rule_id or "AWS" in rule_id:
                actions.append("Rotate any exposed credentials immediately.")
            elif "INTERNAL_URL" in rule_id:
                actions.append("Remove internal network references.")
            elif "DRIVE_LINK" in rule_id:
                actions.append("Review external link permissions.")

        if not actions:
            actions.append("Review the changes and update as needed.")

        return " ".join(actions)
