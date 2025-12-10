"""Diff engine for comparing snapshots."""

import difflib
import re
from dataclasses import dataclass, field
from typing import List, Set, Tuple, Optional
from bs4 import BeautifulSoup
import json

import sys
sys.path.insert(0, "/app")

from shared.models import DiffResult
from shared.logging_utils import get_logger

logger = get_logger("diff-engine")


@dataclass
class TextChange:
    """Represents a text change."""
    change_type: str  # 'added', 'removed', 'modified'
    old_text: str = ""
    new_text: str = ""
    line_number: int = 0
    context: str = ""


class DiffEngine:
    """Engine for computing differences between snapshots."""

    def __init__(self, similarity_threshold: float = 0.6):
        """Initialize diff engine.

        Args:
            similarity_threshold: Minimum ratio for similar line detection
        """
        self.similarity_threshold = similarity_threshold

    def compute_diff(
        self,
        old_text: str,
        new_text: str,
        old_meta: dict = None,
        new_meta: dict = None,
    ) -> DiffResult:
        """Compute diff between old and new content.

        Args:
            old_text: Previous text content
            new_text: Current text content
            old_meta: Previous metadata
            new_meta: Current metadata

        Returns:
            DiffResult object
        """
        old_meta = old_meta or {}
        new_meta = new_meta or {}

        # Check if there are any changes
        if old_text == new_text and old_meta == new_meta:
            return DiffResult(has_changes=False)

        # Compute text diff
        text_diff, changes = self._compute_text_diff(old_text, new_text)

        # Compute change percentage
        change_percentage = self._compute_change_percentage(old_text, new_text)

        # Check title changes
        title_changed = False
        old_title = old_meta.get("title", "")
        new_title = new_meta.get("title", "")
        if old_title != new_title:
            title_changed = True

        # Check meta changes
        meta_changed = self._check_meta_changes(old_meta, new_meta)

        # Compute link changes
        old_links = set(old_meta.get("links", []) if isinstance(old_meta.get("links"), list) else [])
        new_links = set(new_meta.get("links", []) if isinstance(new_meta.get("links"), list) else [])
        links_added = list(new_links - old_links)
        links_removed = list(old_links - new_links)

        # Identify changed sections (simplified)
        sections_added = []
        sections_removed = []
        sections_modified = []

        for change in changes:
            if change.change_type == "added":
                sections_added.append(change.new_text[:100])
            elif change.change_type == "removed":
                sections_removed.append(change.old_text[:100])
            elif change.change_type == "modified":
                sections_modified.append({
                    "old": change.old_text[:100],
                    "new": change.new_text[:100],
                })

        # Generate summary
        diff_summary = self._generate_summary(
            title_changed,
            old_title,
            new_title,
            len(sections_added),
            len(sections_removed),
            len(sections_modified),
            len(links_added),
            len(links_removed),
            change_percentage,
        )

        return DiffResult(
            has_changes=True,
            text_diff=text_diff,
            title_changed=title_changed,
            old_title=old_title,
            new_title=new_title,
            meta_changed=meta_changed,
            links_added=links_added[:20],  # Limit to 20
            links_removed=links_removed[:20],
            sections_added=sections_added[:10],
            sections_removed=sections_removed[:10],
            sections_modified=sections_modified[:10],
            diff_summary=diff_summary,
            change_percentage=change_percentage,
        )

    def _compute_text_diff(
        self,
        old_text: str,
        new_text: str,
    ) -> Tuple[str, List[TextChange]]:
        """Compute line-by-line text diff.

        Args:
            old_text: Previous text
            new_text: Current text

        Returns:
            Tuple of (unified diff string, list of TextChange)
        """
        old_lines = old_text.splitlines(keepends=True)
        new_lines = new_text.splitlines(keepends=True)

        # Generate unified diff
        diff = difflib.unified_diff(
            old_lines,
            new_lines,
            fromfile="previous",
            tofile="current",
            lineterm="",
        )
        diff_text = "".join(diff)

        # Parse changes
        changes = []
        matcher = difflib.SequenceMatcher(None, old_lines, new_lines)

        for tag, i1, i2, j1, j2 in matcher.get_opcodes():
            if tag == "replace":
                old_chunk = "".join(old_lines[i1:i2])
                new_chunk = "".join(new_lines[j1:j2])
                changes.append(TextChange(
                    change_type="modified",
                    old_text=old_chunk.strip(),
                    new_text=new_chunk.strip(),
                    line_number=i1 + 1,
                ))
            elif tag == "delete":
                old_chunk = "".join(old_lines[i1:i2])
                changes.append(TextChange(
                    change_type="removed",
                    old_text=old_chunk.strip(),
                    line_number=i1 + 1,
                ))
            elif tag == "insert":
                new_chunk = "".join(new_lines[j1:j2])
                changes.append(TextChange(
                    change_type="added",
                    new_text=new_chunk.strip(),
                    line_number=j1 + 1,
                ))

        return diff_text, changes

    def _compute_change_percentage(self, old_text: str, new_text: str) -> float:
        """Compute percentage of content changed.

        Args:
            old_text: Previous text
            new_text: Current text

        Returns:
            Percentage (0-100)
        """
        if not old_text and not new_text:
            return 0.0

        if not old_text:
            return 100.0

        matcher = difflib.SequenceMatcher(None, old_text, new_text)
        ratio = matcher.ratio()

        # Convert similarity ratio to change percentage
        return round((1 - ratio) * 100, 2)

    def _check_meta_changes(self, old_meta: dict, new_meta: dict) -> bool:
        """Check if metadata has changed.

        Args:
            old_meta: Previous metadata
            new_meta: Current metadata

        Returns:
            True if meta changed
        """
        check_fields = [
            "meta_description",
            "meta_keywords",
            "og_title",
            "og_description",
            "og_image",
            "canonical_url",
        ]

        for field in check_fields:
            if old_meta.get(field) != new_meta.get(field):
                return True

        return False

    def _generate_summary(
        self,
        title_changed: bool,
        old_title: str,
        new_title: str,
        sections_added: int,
        sections_removed: int,
        sections_modified: int,
        links_added: int,
        links_removed: int,
        change_percentage: float,
    ) -> str:
        """Generate human-readable diff summary.

        Returns:
            Summary string
        """
        parts = []

        if title_changed:
            parts.append(f"Title changed: '{old_title}' -> '{new_title}'")

        if sections_added > 0:
            parts.append(f"{sections_added} sections added")

        if sections_removed > 0:
            parts.append(f"{sections_removed} sections removed")

        if sections_modified > 0:
            parts.append(f"{sections_modified} sections modified")

        if links_added > 0:
            parts.append(f"{links_added} links added")

        if links_removed > 0:
            parts.append(f"{links_removed} links removed")

        parts.append(f"Content changed by {change_percentage:.1f}%")

        return "; ".join(parts)


class HTMLDiffEngine:
    """Engine for computing DOM-level differences."""

    def compute_dom_diff(
        self,
        old_html: str,
        new_html: str,
    ) -> dict:
        """Compute DOM-level differences.

        Args:
            old_html: Previous HTML
            new_html: Current HTML

        Returns:
            Dictionary of DOM changes
        """
        old_soup = BeautifulSoup(old_html, "html.parser")
        new_soup = BeautifulSoup(new_html, "html.parser")

        changes = {
            "title": self._diff_element(old_soup, new_soup, "title"),
            "h1": self._diff_elements(old_soup, new_soup, "h1"),
            "h2": self._diff_elements(old_soup, new_soup, "h2"),
            "h3": self._diff_elements(old_soup, new_soup, "h3"),
            "meta": self._diff_meta(old_soup, new_soup),
            "links": self._diff_links(old_soup, new_soup),
            "images": self._diff_images(old_soup, new_soup),
        }

        return changes

    def _diff_element(
        self,
        old_soup: BeautifulSoup,
        new_soup: BeautifulSoup,
        tag: str,
    ) -> Optional[dict]:
        """Diff a single element.

        Args:
            old_soup: Previous soup
            new_soup: Current soup
            tag: Tag name

        Returns:
            Change dict or None
        """
        old_el = old_soup.find(tag)
        new_el = new_soup.find(tag)

        old_text = old_el.get_text(strip=True) if old_el else ""
        new_text = new_el.get_text(strip=True) if new_el else ""

        if old_text != new_text:
            return {"old": old_text, "new": new_text}

        return None

    def _diff_elements(
        self,
        old_soup: BeautifulSoup,
        new_soup: BeautifulSoup,
        tag: str,
    ) -> dict:
        """Diff multiple elements of same tag.

        Args:
            old_soup: Previous soup
            new_soup: Current soup
            tag: Tag name

        Returns:
            Dict with added/removed lists
        """
        old_texts = {el.get_text(strip=True) for el in old_soup.find_all(tag)}
        new_texts = {el.get_text(strip=True) for el in new_soup.find_all(tag)}

        return {
            "added": list(new_texts - old_texts),
            "removed": list(old_texts - new_texts),
        }

    def _diff_meta(
        self,
        old_soup: BeautifulSoup,
        new_soup: BeautifulSoup,
    ) -> dict:
        """Diff meta tags.

        Args:
            old_soup: Previous soup
            new_soup: Current soup

        Returns:
            Dict of changed meta tags
        """
        changes = {}
        meta_names = ["description", "keywords", "author", "robots"]
        og_properties = ["og:title", "og:description", "og:image", "og:url"]

        # Check name-based meta
        for name in meta_names:
            old_tag = old_soup.find("meta", attrs={"name": name})
            new_tag = new_soup.find("meta", attrs={"name": name})

            old_content = old_tag.get("content", "") if old_tag else ""
            new_content = new_tag.get("content", "") if new_tag else ""

            if old_content != new_content:
                changes[name] = {"old": old_content, "new": new_content}

        # Check OG properties
        for prop in og_properties:
            old_tag = old_soup.find("meta", attrs={"property": prop})
            new_tag = new_soup.find("meta", attrs={"property": prop})

            old_content = old_tag.get("content", "") if old_tag else ""
            new_content = new_tag.get("content", "") if new_tag else ""

            if old_content != new_content:
                changes[prop] = {"old": old_content, "new": new_content}

        return changes

    def _diff_links(
        self,
        old_soup: BeautifulSoup,
        new_soup: BeautifulSoup,
    ) -> dict:
        """Diff links.

        Args:
            old_soup: Previous soup
            new_soup: Current soup

        Returns:
            Dict with added/removed links
        """
        old_links = {a.get("href", "") for a in old_soup.find_all("a", href=True)}
        new_links = {a.get("href", "") for a in new_soup.find_all("a", href=True)}

        return {
            "added": list(new_links - old_links)[:20],
            "removed": list(old_links - new_links)[:20],
        }

    def _diff_images(
        self,
        old_soup: BeautifulSoup,
        new_soup: BeautifulSoup,
    ) -> dict:
        """Diff images.

        Args:
            old_soup: Previous soup
            new_soup: Current soup

        Returns:
            Dict with added/removed images
        """
        old_imgs = {img.get("src", "") for img in old_soup.find_all("img")}
        new_imgs = {img.get("src", "") for img in new_soup.find_all("img")}

        return {
            "added": list(new_imgs - old_imgs),
            "removed": list(old_imgs - new_imgs),
        }
