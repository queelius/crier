"""Base platform interface for crier."""

import logging
import time
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

import requests

logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    """Return current UTC time (timezone-aware)."""
    return datetime.now(timezone.utc)


@dataclass
class ArticleStats:
    """Engagement statistics for an article on a platform."""

    views: int | None = None
    likes: int | None = None
    comments: int | None = None
    reposts: int | None = None
    fetched_at: datetime = field(default_factory=_utcnow)


@dataclass
class DeleteResult:
    """Result of a delete operation."""

    success: bool
    platform: str
    error: str | None = None


@dataclass
class Article:
    """Represents an article to be published."""

    title: str
    body: str
    description: str | None = None
    tags: list[str] | None = None
    canonical_url: str | None = None
    published: bool = True
    cover_image: str | None = None
    # Set to True when body contains a short-form rewrite (via --rewrite)
    # rather than the full article content. Short-form platforms use body
    # directly when this is True.
    is_rewrite: bool = False

    # Platform-specific ID after publishing
    platform_id: str | None = None
    url: str | None = None

    # What the registry knows the page by: always the address that crier 2.1 gave it.
    # canonical_url is the link for readers, which may be corrected. Without an
    # identity of its own, a page is known by its link.
    identity: str | None = ...  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.identity is ...:
            self.identity = self.canonical_url


@dataclass
class ArticleListing:
    """Remote observations; absence is authoritative only when complete is true."""

    articles: list[dict[str, Any]] = field(default_factory=list)
    complete: bool = False
    error: str | None = None


@dataclass
class PublishResult:
    """Result of a publish operation."""

    success: bool
    platform: str
    article_id: str | None = None
    url: str | None = None
    error: str | None = None
    # Manual mode fields - when set, CLI should handle confirmation flow
    requires_confirmation: bool = False
    manual_content: str | None = None
    compose_url: str | None = None


class Platform(ABC):
    """Abstract base class for publishing platforms."""

    name: str = "base"
    # Short description for the platforms command
    description: str = "Publishing platform"
    # Character limit for content (None means no limit)
    max_content_length: int | None = None
    # Whether this is a short-form platform (tweets, toots, skeets, etc.)
    # Short-form platforms typically need a --rewrite or auto-rewrite.
    is_short_form: bool = False
    # URL for manual compose page (e.g., https://twitter.com/compose/tweet)
    compose_url: str | None = None
    # URL to get API key/credentials
    api_key_url: str | None = None
    # Whether the platform supports deletion via API
    supports_delete: bool = True
    # Whether the platform supports engagement stats via API
    supports_stats: bool = False
    # Whether the platform supports thread posting
    supports_threads: bool = False
    # Maximum number of posts in a thread (if supports_threads)
    thread_max_posts: int = 25
    #: Short-form platforms append the canonical URL to rewritten posts
    #: (see ``_append_canonical_url``). Auto-rewrites must reserve room for it.
    appends_canonical_url: bool = False
    #: What goes between a rewritten post and the appended URL.
    canonical_url_separator: str = "\n\n"
    # Request timeout in seconds
    timeout: int = 30
    # Max retries for transient failures (429, 502, 503, 504, ConnectionError)
    max_retries: int = 3
    # Initial backoff in seconds (doubles each retry)
    retry_backoff: float = 1.0

    # HTTP status codes that should trigger a retry
    _RETRYABLE_STATUS_CODES = {429, 502, 503, 504}
    # HTTP status codes that should NOT be retried (client errors)
    _NON_RETRYABLE_STATUS_CODES = {400, 401, 403, 404, 405, 409, 422}

    def __init__(self, api_key: str):
        self.api_key = api_key

    def format_for_manual(self, article: Article) -> str:
        """Format article content for manual posting.

        Override in subclasses for platform-specific formatting.
        Default: returns full body for long-form platforms.
        """
        return article.body

    def rewrite_max_length(self, article: Article) -> int | None:
        """Return the max output length for an auto-rewrite of ``article``.

        Short-form platforms append the canonical URL to rewritten content
        (see ``_append_canonical_url``). If the LLM is told to write up to
        ``max_content_length`` characters and the URL is appended afterwards,
        the final post exceeds the platform limit and the content-length check
        fails. Returning a reduced budget lets the rewrite leave room for the
        URL. A URL in the original body does not count: the rewrite may drop it.

        Subclasses that append the URL should set ``appends_canonical_url``.
        Returns ``None`` when the platform has no character limit.
        """
        if self.max_content_length is None:
            return None

        budget = self.max_content_length
        if self.appends_canonical_url and article.canonical_url:
            budget -= len(self.canonical_url_separator) + len(article.canonical_url)

        # Guard against limits smaller than a canonical URL.
        return max(budget, 1)

    def rewrite_length(self, article: Article) -> int:
        """Length of the post that a rewritten ``article`` becomes, link included."""
        if self.appends_canonical_url:
            return len(self._append_canonical_url(article.body, article))
        return len(article.body)

    def _check_content_length(self, content: str) -> str | None:
        """Check if content exceeds platform limit.

        Returns error message if too long, None if OK.
        """
        if self.max_content_length is None:
            return None

        if len(content) > self.max_content_length:
            return (
                f"Content too long for {self.name}: {len(content)} characters "
                f"(limit: {self.max_content_length}). "
                f"Use --rewrite to provide a shorter version for {self.name}."
            )
        return None

    def _append_canonical_url(self, text: str, article: Article) -> str:
        """Append the canonical URL to text if not already present.

        Used by short-form platforms when publishing a rewrite to ensure
        the link back to the canonical source is included.
        """
        if article.canonical_url and article.canonical_url not in text:
            return f"{text}{self.canonical_url_separator}{article.canonical_url}"
        return text

    def retry_request(
        self,
        method: str,
        url: str,
        **kwargs,
    ) -> requests.Response:
        """Make an HTTP request with retry logic for transient failures.

        Handles: HTTP 429 (rate limit), 502/503/504 (server errors),
        ConnectionError, and Timeout with exponential backoff.

        Args:
            method: HTTP method (get, post, put, patch, delete)
            url: Request URL
            **kwargs: Passed to requests (json, headers, params, etc.)

        Returns:
            requests.Response object

        Raises:
            requests.ConnectionError: After all retries exhausted
            requests.Timeout: After all retries exhausted
        """
        kwargs.setdefault("timeout", self.timeout)
        request_fn = getattr(requests, method.lower())

        last_exception = None
        for attempt in range(self.max_retries + 1):
            try:
                resp = request_fn(url, **kwargs)

                # Non-retryable status codes: return immediately
                if resp.status_code in self._NON_RETRYABLE_STATUS_CODES:
                    return resp

                # Success: return immediately
                if resp.status_code < 500 and resp.status_code != 429:
                    return resp

                # Retryable status code: retry if attempts remain
                if attempt < self.max_retries:
                    wait = self._get_retry_wait(resp, attempt)
                    logger.debug(
                        "%s: HTTP %d, retrying in %.1fs (attempt %d/%d)",
                        self.name, resp.status_code, wait, attempt + 1, self.max_retries,
                    )
                    time.sleep(wait)
                    continue

                # All retries exhausted, return the last response
                return resp

            except (requests.ConnectionError, requests.Timeout) as exc:
                last_exception = exc
                if attempt < self.max_retries:
                    wait = self.retry_backoff * (2 ** attempt)
                    logger.debug(
                        "%s: %s, retrying in %.1fs (attempt %d/%d)",
                        self.name, type(exc).__name__, wait, attempt + 1, self.max_retries,
                    )
                    time.sleep(wait)
                    continue
                raise

        # Should not reach here, but just in case
        if last_exception:
            raise last_exception
        raise RuntimeError("Retry loop exited unexpectedly")

    def _get_retry_wait(self, resp: requests.Response, attempt: int) -> float:
        """Calculate wait time for retry, respecting Retry-After header."""
        # Check for Retry-After header (common with 429 responses)
        retry_after = resp.headers.get("Retry-After")
        if retry_after:
            try:
                return float(retry_after)
            except (ValueError, TypeError):
                pass

        # Exponential backoff: 1s, 2s, 4s, ...
        return self.retry_backoff * (2 ** attempt)

    @abstractmethod
    def publish(self, article: Article) -> PublishResult:
        """Publish an article to the platform."""
        ...

    @abstractmethod
    def update(self, article_id: str, article: Article) -> PublishResult:
        """Update an existing article on the platform."""
        ...

    @abstractmethod
    def list_articles(self, limit: int = 10) -> list[dict[str, Any]]:
        """List articles on the platform."""
        ...

    def list_articles_snapshot(self, limit: int = 10) -> ArticleListing:
        """Wrap legacy listings conservatively without assuming pagination ended."""
        return ArticleListing(articles=self.list_articles(limit))

    @abstractmethod
    def get_article(self, article_id: str) -> dict[str, Any] | None:
        """Get a specific article by ID."""
        ...

    def delete(self, article_id: str) -> DeleteResult:
        """Delete an article from the platform.

        Returns DeleteResult with success status and optional error message.
        Subclasses should override if deletion is supported.
        """
        if not self.supports_delete:
            return DeleteResult(
                success=False,
                platform=self.name,
                error=f"{self.name} does not support deletion via API",
            )
        raise NotImplementedError(f"{self.name}.delete() not implemented")

    def get_stats(self, article_id: str) -> ArticleStats | None:
        """Fetch engagement statistics for an article.

        Returns ArticleStats if stats are available, None otherwise.
        Subclasses should override if stats are supported.
        """
        return None

    def publish_thread(self, posts: list[str]) -> "ThreadPublishResult":
        """Publish a thread of posts.

        Args:
            posts: List of post content strings (already formatted with thread indicators)

        Returns:
            ThreadPublishResult with success status and list of individual results.
            Subclasses should override if threading is supported.
        """
        if not self.supports_threads:
            return ThreadPublishResult(
                success=False,
                platform=self.name,
                error=f"{self.name} does not support thread posting",
            )
        raise NotImplementedError(f"{self.name}.publish_thread() not implemented")


@dataclass
class ThreadPublishResult:
    """Result of publishing a thread."""

    success: bool
    platform: str
    # ID of the first post (root of thread) - used as the main article_id
    root_id: str | None = None
    # URL of the first post
    root_url: str | None = None
    # All post IDs in order
    post_ids: list[str] | None = None
    # All post URLs in order
    post_urls: list[str] | None = None
    # Individual results for each post
    results: list[PublishResult] | None = None
    # Error message if failed
    error: str | None = None
