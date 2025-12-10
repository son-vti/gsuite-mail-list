"""URL normalization and filtering utilities."""

import re
from urllib.parse import urlparse, urlunparse, parse_qsl, urlencode, unquote
from typing import Set, Optional
import hashlib


# Common tracking parameters to remove
TRACKING_PARAMS = {
    "utm_source", "utm_medium", "utm_campaign", "utm_term", "utm_content",
    "fbclid", "gclid", "gclsrc", "dclid", "msclkid",
    "mc_eid", "mc_cid", "_ga", "_gl", "_hsenc", "_hsmi",
    "ref", "source", "share", "si", "igshid",
    "trk", "trkInfo", "originalReferer",
}


class URLNormalizer:
    """Normalize URLs for consistent comparison and deduplication."""

    def __init__(
        self,
        remove_tracking: bool = True,
        remove_fragments: bool = True,
        lowercase_host: bool = True,
        sort_query: bool = True,
        custom_tracking_params: Optional[Set[str]] = None,
    ):
        self.remove_tracking = remove_tracking
        self.remove_fragments = remove_fragments
        self.lowercase_host = lowercase_host
        self.sort_query = sort_query
        self.tracking_params = TRACKING_PARAMS.copy()
        if custom_tracking_params:
            self.tracking_params.update(custom_tracking_params)

    def normalize(self, url: str) -> str:
        """Normalize URL for consistent comparison.

        Args:
            url: URL to normalize

        Returns:
            Normalized URL string
        """
        if not url:
            return ""

        # Decode URL-encoded characters
        url = unquote(url)

        # Parse URL
        parsed = urlparse(url)

        # Normalize scheme
        scheme = parsed.scheme.lower() if parsed.scheme else "http"

        # Normalize host
        host = parsed.netloc
        if self.lowercase_host:
            host = host.lower()

        # Remove default ports
        if host.endswith(":80") and scheme == "http":
            host = host[:-3]
        elif host.endswith(":443") and scheme == "https":
            host = host[:-4]

        # Remove www prefix (optional - can be configured)
        # host = re.sub(r'^www\.', '', host)

        # Normalize path
        path = parsed.path
        if not path:
            path = "/"

        # Remove trailing slash from path (except for root)
        if path != "/" and path.endswith("/"):
            path = path.rstrip("/")

        # Normalize double slashes in path
        path = re.sub(r"/+", "/", path)

        # Handle query parameters
        query = ""
        if parsed.query:
            params = parse_qsl(parsed.query, keep_blank_values=True)

            if self.remove_tracking:
                params = [
                    (k, v) for k, v in params
                    if k.lower() not in self.tracking_params
                ]

            if self.sort_query:
                params.sort(key=lambda x: (x[0].lower(), x[1]))

            query = urlencode(params)

        # Handle fragment
        fragment = ""
        if not self.remove_fragments:
            fragment = parsed.fragment

        # Reconstruct URL
        normalized = urlunparse((
            scheme,
            host,
            path,
            "",  # params (rarely used)
            query,
            fragment,
        ))

        return normalized

    def get_url_hash(self, url: str) -> str:
        """Get SHA-256 hash of normalized URL.

        Args:
            url: URL to hash

        Returns:
            16-character hex hash
        """
        normalized = self.normalize(url)
        return hashlib.sha256(normalized.encode()).hexdigest()[:16]


class URLFilter:
    """Filter URLs based on scope and patterns."""

    def __init__(
        self,
        seed_urls: list,
        scope: str = "domain",
        include_pattern: str = "",
        exclude_pattern: str = "",
    ):
        """Initialize URL filter.

        Args:
            seed_urls: List of seed URLs to determine scope
            scope: One of "domain", "etld1", "all"
            include_pattern: Regex pattern for URLs to include
            exclude_pattern: Regex pattern for URLs to exclude
        """
        self.scope = scope
        self.seed_domains = set()
        self.seed_etld1s = set()

        # Extract domains from seed URLs
        for url in seed_urls:
            parsed = urlparse(url)
            domain = parsed.netloc.lower()
            self.seed_domains.add(domain)

            # Extract eTLD+1 (simplified - real implementation would use publicsuffix)
            parts = domain.split(".")
            if len(parts) >= 2:
                # Simple heuristic for eTLD+1
                etld1 = ".".join(parts[-2:])
                self.seed_etld1s.add(etld1)

        # Compile patterns
        self.include_pattern = re.compile(include_pattern) if include_pattern else None
        self.exclude_pattern = re.compile(exclude_pattern) if exclude_pattern else None

    def is_in_scope(self, url: str) -> bool:
        """Check if URL is in scope.

        Args:
            url: URL to check

        Returns:
            True if URL is in scope
        """
        parsed = urlparse(url)
        domain = parsed.netloc.lower()

        if self.scope == "all":
            return True

        if self.scope == "domain":
            return domain in self.seed_domains

        if self.scope == "etld1":
            parts = domain.split(".")
            if len(parts) >= 2:
                etld1 = ".".join(parts[-2:])
                return etld1 in self.seed_etld1s

        return False

    def should_include(self, url: str) -> bool:
        """Check if URL should be included based on all filters.

        Args:
            url: URL to check

        Returns:
            True if URL should be crawled
        """
        # Check scope first
        if not self.is_in_scope(url):
            return False

        # Check include pattern
        if self.include_pattern and not self.include_pattern.search(url):
            return False

        # Check exclude pattern
        if self.exclude_pattern and self.exclude_pattern.search(url):
            return False

        return True

    def is_valid_url(self, url: str) -> bool:
        """Check if URL is valid for crawling.

        Args:
            url: URL to check

        Returns:
            True if URL is valid
        """
        if not url:
            return False

        # Must be HTTP(S)
        if not url.startswith(("http://", "https://")):
            return False

        # Parse URL
        try:
            parsed = urlparse(url)
        except Exception:
            return False

        # Must have a host
        if not parsed.netloc:
            return False

        # Skip common non-HTML resources
        path = parsed.path.lower()
        skip_extensions = {
            ".jpg", ".jpeg", ".png", ".gif", ".svg", ".webp", ".ico",
            ".css", ".js", ".json", ".xml",
            ".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx",
            ".zip", ".rar", ".tar", ".gz",
            ".mp3", ".mp4", ".wav", ".avi", ".mov", ".webm",
            ".woff", ".woff2", ".ttf", ".eot",
        }
        for ext in skip_extensions:
            if path.endswith(ext):
                return False

        # Skip common non-page paths
        skip_patterns = [
            r"/wp-content/uploads/",
            r"/wp-includes/",
            r"/assets/",
            r"/static/",
            r"/_next/",
            r"/api/",
        ]
        for pattern in skip_patterns:
            if re.search(pattern, path):
                return False

        return True


class RobotsParser:
    """Simple robots.txt parser."""

    def __init__(self, robots_content: str, user_agent: str = "*"):
        self.rules = []
        self.crawl_delay = 0
        self._parse(robots_content, user_agent)

    def _parse(self, content: str, target_agent: str):
        """Parse robots.txt content."""
        if not content:
            return

        current_agents = []
        rules_for_agent = []

        for line in content.split("\n"):
            line = line.strip()

            # Skip comments and empty lines
            if not line or line.startswith("#"):
                continue

            # Split field and value
            if ":" not in line:
                continue

            field, _, value = line.partition(":")
            field = field.strip().lower()
            value = value.strip()

            if field == "user-agent":
                # New agent section
                if rules_for_agent and self._matches_agent(current_agents, target_agent):
                    self.rules.extend(rules_for_agent)
                current_agents = [value]
                rules_for_agent = []

            elif field == "disallow":
                rules_for_agent.append(("disallow", value))

            elif field == "allow":
                rules_for_agent.append(("allow", value))

            elif field == "crawl-delay":
                try:
                    self.crawl_delay = float(value)
                except ValueError:
                    pass

        # Handle last section
        if rules_for_agent and self._matches_agent(current_agents, target_agent):
            self.rules.extend(rules_for_agent)

    def _matches_agent(self, agents: list, target: str) -> bool:
        """Check if target agent matches any in the list."""
        for agent in agents:
            if agent == "*" or target.lower() in agent.lower():
                return True
        return False

    def is_allowed(self, path: str) -> bool:
        """Check if path is allowed by robots.txt.

        Args:
            path: URL path to check

        Returns:
            True if path is allowed
        """
        if not self.rules:
            return True

        # Check rules in order (longer matches take precedence)
        sorted_rules = sorted(self.rules, key=lambda x: len(x[1]), reverse=True)

        for rule_type, pattern in sorted_rules:
            if self._matches_path(path, pattern):
                return rule_type == "allow"

        return True

    def _matches_path(self, path: str, pattern: str) -> bool:
        """Check if path matches robots pattern."""
        if not pattern:
            return False

        # Handle wildcard patterns
        if "*" in pattern:
            regex = pattern.replace("*", ".*")
            if pattern.endswith("$"):
                regex = regex[:-1] + "$"
            return bool(re.match(regex, path))

        # Simple prefix match
        return path.startswith(pattern)
