"""Web crawler with BFS traversal, deduplication, and snapshot storage."""

import asyncio
import hashlib
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime
from typing import Optional, Set, Dict, List, Tuple
from urllib.parse import urljoin, urlparse

import aiohttp
from bs4 import BeautifulSoup

import sys
sys.path.insert(0, "/app")

from shared.config import Config
from shared.models import Snapshot, URLRecord, CrawlBatch
from shared.storage import StorageClient, FirestoreClient
from shared.url_utils import URLNormalizer, URLFilter, RobotsParser
from shared.logging_utils import get_logger, set_trace_id, MetricsCollector


@dataclass
class PageContent:
    """Parsed page content."""
    url: str
    status_code: int
    content_type: str
    html: str
    text: str
    title: str
    meta_description: str
    meta_keywords: str
    og_title: str
    og_description: str
    og_image: str
    canonical_url: str
    links: List[str]
    headings: Dict[str, List[str]]  # h1, h2, h3
    images: List[Dict[str, str]]
    scripts_count: int
    styles_count: int
    word_count: int
    checksum: str


@dataclass
class CrawlTask:
    """A URL to crawl with metadata."""
    url: str
    depth: int
    parent_url: str = ""


class Crawler:
    """Async web crawler with BFS traversal."""

    def __init__(self, config: Config):
        self.config = config
        self.logger = get_logger("crawler")
        self.metrics = MetricsCollector("crawler")

        # URL handling
        self.normalizer = URLNormalizer()
        self.url_filter = URLFilter(
            seed_urls=config.seeds,
            scope=config.scope,
            include_pattern=config.include,
            exclude_pattern=config.exclude,
        )

        # State
        self.enqueued: Set[str] = set()
        self.robots_cache: Dict[str, RobotsParser] = {}
        self.queue: deque = deque()
        self.results: List[PageContent] = []

        # Storage
        self.storage = StorageClient(
            bucket_name=config.storage.bucket,
            prefix=config.storage.snapshot_prefix,
        )
        self.firestore = FirestoreClient(
            urls_collection=config.storage.firestore_collection_urls,
            findings_collection=config.storage.firestore_collection_findings,
            snapshots_collection=config.storage.firestore_collection_snapshots,
        )

        # Batch tracking
        self.batch = CrawlBatch()
        self.batch.config_hash = hashlib.sha256(
            str(config).encode()
        ).hexdigest()[:8]

        # Playwright browser (for JS rendering)
        self.browser = None
        self.playwright = None

    async def initialize(self):
        """Initialize async resources."""
        # Initialize Playwright if render_paths is configured
        if self.config.render_paths:
            try:
                from playwright.async_api import async_playwright
                self.playwright = await async_playwright().start()
                self.browser = await self.playwright.chromium.launch(
                    headless=True,
                    args=["--no-sandbox", "--disable-dev-shm-usage"]
                )
                self.logger.info("Playwright browser initialized for JS rendering")
            except ImportError:
                self.logger.warning("Playwright not installed, JS rendering disabled")
            except Exception as e:
                self.logger.error(f"Failed to initialize Playwright: {e}")

    async def cleanup(self):
        """Clean up async resources."""
        if self.browser:
            await self.browser.close()
        if self.playwright:
            await self.playwright.stop()

    async def crawl(self) -> CrawlBatch:
        """Run the crawler and return batch results.

        Returns:
            CrawlBatch with statistics
        """
        set_trace_id(self.batch.batch_id)
        self.logger.info(
            f"Starting crawl batch {self.batch.batch_id}",
            extra={"batch_id": self.batch.batch_id}
        )

        try:
            await self.initialize()

            # Save batch start
            self.firestore.save_batch(self.batch.batch_id, self.batch.to_dict())

            # Seed the queue
            for seed_url in self.config.seeds:
                normalized = self.normalizer.normalize(seed_url)
                if normalized not in self.enqueued:
                    self.enqueued.add(normalized)
                    self.queue.append(CrawlTask(url=normalized, depth=0))

            # Create semaphore for concurrency control
            semaphore = asyncio.Semaphore(self.config.concurrency)

            # Process queue with BFS
            async with aiohttp.ClientSession(
                timeout=aiohttp.ClientTimeout(total=self.config.timeout_seconds),
                headers={"User-Agent": "VTI-WebsiteMonitor/1.0"},
            ) as session:
                while self.queue and self.batch.pages_fetched < self.config.max_pages:
                    # Get batch of tasks
                    tasks = []
                    while self.queue and len(tasks) < self.config.concurrency:
                        task = self.queue.popleft()
                        if task.depth <= self.config.max_depth:
                            tasks.append(
                                self._process_url(session, semaphore, task)
                            )

                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)

            # Mark batch complete
            self.batch.status = "completed"
            self.batch.completed_at = datetime.utcnow()

        except Exception as e:
            self.batch.status = "failed"
            self.batch.error_message = str(e)
            self.logger.error(f"Crawl failed: {e}", exc_info=True)

        finally:
            await self.cleanup()

            # Save final batch status
            self.firestore.save_batch(self.batch.batch_id, self.batch.to_dict())

            # Flush metrics
            self.metrics.gauge("pages_fetched", self.batch.pages_fetched)
            self.metrics.gauge("pages_changed", self.batch.pages_changed)
            self.metrics.gauge("pages_failed", self.batch.pages_failed)
            self.metrics.flush()

            self.logger.info(
                f"Crawl completed: {self.batch.pages_fetched} pages, "
                f"{self.batch.pages_changed} changed, "
                f"{self.batch.pages_failed} failed",
                extra={"batch_id": self.batch.batch_id}
            )

        return self.batch

    async def _process_url(
        self,
        session: aiohttp.ClientSession,
        semaphore: asyncio.Semaphore,
        task: CrawlTask,
    ):
        """Process a single URL.

        Args:
            session: aiohttp session
            semaphore: Concurrency semaphore
            task: Crawl task
        """
        async with semaphore:
            url = task.url
            url_hash = self.normalizer.get_url_hash(url)

            try:
                # Check robots.txt
                if not await self._check_robots(session, url):
                    self.logger.debug(f"Blocked by robots.txt: {url}")
                    return

                # Respect delay
                await asyncio.sleep(self.config.delay_seconds)

                # Fetch and parse page
                content = await self._fetch_page(session, url, task.depth)

                if content is None:
                    self.batch.pages_failed += 1
                    self.metrics.increment("pages_failed")
                    return

                self.batch.pages_fetched += 1
                self.metrics.increment("pages_fetched")

                # Check if content changed
                url_record = self.firestore.get_url_record(url_hash)
                is_changed = (
                    url_record is None or
                    url_record.get("last_checksum", "") != content.checksum
                )

                if is_changed:
                    self.batch.pages_changed += 1
                    self.metrics.increment("pages_changed")

                # Save snapshot
                html_path, text_path, meta_path = self.storage.save_snapshot(
                    batch_id=self.batch.batch_id,
                    url_hash=url_hash,
                    html_content=content.html,
                    text_content=content.text,
                    metadata=self._build_metadata(content),
                )

                # Save snapshot record
                snapshot = Snapshot(
                    url=url,
                    url_hash=url_hash,
                    path_html=html_path,
                    path_text=text_path,
                    path_meta=meta_path,
                    checksum=content.checksum,
                    batch_id=self.batch.batch_id,
                    status_code=content.status_code,
                    content_type=content.content_type,
                    content_length=len(content.html),
                    title=content.title,
                    meta_description=content.meta_description,
                    links_count=len(content.links),
                )
                self.firestore.save_snapshot(snapshot.snapshot_id, snapshot.to_dict())

                # Update URL record
                url_record_data = URLRecord(
                    url=url,
                    url_hash=url_hash,
                    last_checksum=content.checksum,
                    last_snapshot_path=text_path,
                    last_status_code=content.status_code,
                    content_type=content.content_type,
                    depth=task.depth,
                ).to_dict()
                self.firestore.save_url_record(url_hash, url_record_data)

                # Queue new links
                self._queue_links(content.links, url, task.depth)

                self.logger.debug(
                    f"Processed: {url}",
                    extra={
                        "url": url,
                        "url_hash": url_hash,
                        "status_code": content.status_code,
                        "changed": is_changed,
                    }
                )

            except asyncio.TimeoutError:
                self.logger.warning(f"Timeout fetching {url}")
                self.batch.pages_failed += 1
                self.metrics.increment("pages_failed", labels={"reason": "timeout"})

            except Exception as e:
                self.logger.error(f"Error processing {url}: {e}")
                self.batch.pages_failed += 1
                self.metrics.increment("pages_failed", labels={"reason": "error"})

    async def _fetch_page(
        self,
        session: aiohttp.ClientSession,
        url: str,
        depth: int,
    ) -> Optional[PageContent]:
        """Fetch and parse a web page.

        Args:
            session: aiohttp session
            url: URL to fetch
            depth: Current crawl depth

        Returns:
            PageContent or None if failed
        """
        # Check if JS rendering is needed
        needs_render = self.config.needs_rendering(url)

        if needs_render and self.browser:
            return await self._fetch_with_playwright(url)

        # Standard HTTP fetch
        for attempt in range(self.config.retry.max_attempts):
            try:
                async with session.get(url, allow_redirects=True) as response:
                    # Check content type
                    content_type = response.headers.get("Content-Type", "")
                    if not content_type.startswith(("text/html", "application/xhtml")):
                        return None

                    html = await response.text()
                    return self._parse_page(url, response.status, content_type, html)

            except (aiohttp.ClientError, asyncio.TimeoutError) as e:
                if attempt < self.config.retry.max_attempts - 1:
                    await asyncio.sleep(
                        self.config.retry.backoff_seconds * (2 ** attempt)
                    )
                else:
                    raise

        return None

    async def _fetch_with_playwright(self, url: str) -> Optional[PageContent]:
        """Fetch page with Playwright for JS rendering.

        Args:
            url: URL to fetch

        Returns:
            PageContent or None
        """
        if not self.browser:
            return None

        try:
            page = await self.browser.new_page()
            await page.goto(url, wait_until="networkidle", timeout=30000)

            # Wait a bit for dynamic content
            await asyncio.sleep(1)

            html = await page.content()
            status = 200  # Playwright doesn't give us status easily

            await page.close()

            return self._parse_page(url, status, "text/html", html)

        except Exception as e:
            self.logger.error(f"Playwright error for {url}: {e}")
            return None

    def _parse_page(
        self,
        url: str,
        status_code: int,
        content_type: str,
        html: str,
    ) -> PageContent:
        """Parse HTML content and extract metadata.

        Args:
            url: Page URL
            status_code: HTTP status
            content_type: Content type header
            html: HTML content

        Returns:
            PageContent object
        """
        soup = BeautifulSoup(html, "html.parser")

        # Remove script and style elements for text extraction
        for element in soup(["script", "style", "noscript", "header", "footer", "nav"]):
            element.decompose()

        # Extract text
        text = soup.get_text(separator="\n", strip=True)

        # Calculate checksum of text
        checksum = hashlib.sha256(text.encode()).hexdigest()

        # Extract title
        title = ""
        title_tag = soup.find("title")
        if title_tag:
            title = title_tag.get_text(strip=True)

        # Extract meta tags
        meta_description = self._get_meta_content(soup, "description")
        meta_keywords = self._get_meta_content(soup, "keywords")
        og_title = self._get_meta_content(soup, "og:title", "property")
        og_description = self._get_meta_content(soup, "og:description", "property")
        og_image = self._get_meta_content(soup, "og:image", "property")

        # Get canonical URL
        canonical = ""
        canonical_tag = soup.find("link", rel="canonical")
        if canonical_tag:
            canonical = canonical_tag.get("href", "")

        # Extract links
        links = []
        for a_tag in soup.find_all("a", href=True):
            href = a_tag["href"]
            # Resolve relative URLs
            absolute_url = urljoin(url, href)
            links.append(absolute_url)

        # Extract headings
        headings = {"h1": [], "h2": [], "h3": []}
        for level in headings:
            for tag in soup.find_all(level):
                text_content = tag.get_text(strip=True)
                if text_content:
                    headings[level].append(text_content)

        # Extract images
        images = []
        for img in soup.find_all("img"):
            img_data = {
                "src": img.get("src", ""),
                "alt": img.get("alt", ""),
            }
            images.append(img_data)

        # Count scripts and styles
        scripts_count = len(soup.find_all("script"))
        styles_count = len(soup.find_all("style")) + len(soup.find_all("link", rel="stylesheet"))

        # Word count
        word_count = len(text.split())

        return PageContent(
            url=url,
            status_code=status_code,
            content_type=content_type,
            html=html,
            text=text,
            title=title,
            meta_description=meta_description,
            meta_keywords=meta_keywords,
            og_title=og_title,
            og_description=og_description,
            og_image=og_image,
            canonical_url=canonical,
            links=links,
            headings=headings,
            images=images,
            scripts_count=scripts_count,
            styles_count=styles_count,
            word_count=word_count,
            checksum=checksum,
        )

    def _get_meta_content(
        self,
        soup: BeautifulSoup,
        name: str,
        attr: str = "name",
    ) -> str:
        """Get meta tag content.

        Args:
            soup: BeautifulSoup object
            name: Meta name/property
            attr: Attribute to match (name or property)

        Returns:
            Content value or empty string
        """
        tag = soup.find("meta", attrs={attr: name})
        if tag:
            return tag.get("content", "")
        return ""

    def _build_metadata(self, content: PageContent) -> dict:
        """Build metadata dictionary for storage.

        Args:
            content: PageContent object

        Returns:
            Metadata dictionary
        """
        return {
            "url": content.url,
            "status_code": content.status_code,
            "content_type": content.content_type,
            "title": content.title,
            "meta_description": content.meta_description,
            "meta_keywords": content.meta_keywords,
            "og_title": content.og_title,
            "og_description": content.og_description,
            "og_image": content.og_image,
            "canonical_url": content.canonical_url,
            "headings": content.headings,
            "links_count": len(content.links),
            "images_count": len(content.images),
            "scripts_count": content.scripts_count,
            "styles_count": content.styles_count,
            "word_count": content.word_count,
            "checksum": content.checksum,
            "crawled_at": datetime.utcnow().isoformat(),
        }

    def _queue_links(self, links: List[str], parent_url: str, parent_depth: int):
        """Queue discovered links for crawling.

        Args:
            links: List of discovered URLs
            parent_url: Parent page URL
            parent_depth: Parent page depth
        """
        for link in links:
            # Normalize URL
            normalized = self.normalizer.normalize(link)

            # Skip if already enqueued
            if normalized in self.enqueued:
                continue

            # Check if valid and in scope
            if not self.url_filter.is_valid_url(normalized):
                continue

            if not self.url_filter.should_include(normalized):
                continue

            # Add to queue
            self.enqueued.add(normalized)
            self.queue.append(CrawlTask(
                url=normalized,
                depth=parent_depth + 1,
                parent_url=parent_url,
            ))

    async def _check_robots(
        self,
        session: aiohttp.ClientSession,
        url: str,
    ) -> bool:
        """Check if URL is allowed by robots.txt.

        Args:
            session: aiohttp session
            url: URL to check

        Returns:
            True if allowed
        """
        parsed = urlparse(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"

        # Check cache
        if robots_url not in self.robots_cache:
            try:
                async with session.get(robots_url, timeout=aiohttp.ClientTimeout(total=10)) as response:
                    if response.status == 200:
                        content = await response.text()
                        self.robots_cache[robots_url] = RobotsParser(content)
                    else:
                        # No robots.txt, allow all
                        self.robots_cache[robots_url] = RobotsParser("")
            except Exception:
                # Error fetching robots.txt, allow by default
                self.robots_cache[robots_url] = RobotsParser("")

        parser = self.robots_cache[robots_url]
        return parser.is_allowed(parsed.path)


async def run_crawl(config: Config) -> CrawlBatch:
    """Run a crawl with the given configuration.

    Args:
        config: Crawler configuration

    Returns:
        CrawlBatch with results
    """
    crawler = Crawler(config)
    return await crawler.crawl()
