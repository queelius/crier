"""Auto-rewrite logic for platform content adaptation.

Handles the LLM retry loop, truncation fallback, and Article construction
for auto-rewritten content. Used by both publish() and audit() in cli.py.
"""

from dataclasses import dataclass, replace

from .platforms.base import Article
from .utils import truncate_at_sentence

__all__ = ["AutoRewriteResult", "apply_rewrite", "auto_rewrite_for_platform"]


def apply_rewrite(article: Article, new_body: str) -> Article:
    """Return a copy of article with body replaced and is_rewrite=True.

    Single source of truth for "the article has been rewritten for a
    platform". Used by both the auto-rewrite retry loop and the MCP
    server's manual rewrite path. Using ``dataclasses.replace`` ensures
    new Article fields are picked up automatically without manual
    constructor maintenance.
    """
    return replace(article, body=new_body, is_rewrite=True)


@dataclass
class AutoRewriteResult:
    """Result of an auto-rewrite attempt."""

    success: bool
    article: Article | None = None
    rewrite_text: str | None = None
    error: str | None = None


def auto_rewrite_for_platform(
    article: Article,
    platform_name: str,
    max_len: int,
    llm_provider,
    *,
    link_room: int = 0,
    retry_count: int = 0,
    truncate_fallback: bool = False,
    silent: bool = False,
    console=None,
) -> AutoRewriteResult:
    """Run LLM auto-rewrite with retry loop and optional truncation.

    Args:
        article: The source article to rewrite.
        platform_name: Target platform name (e.g., "bluesky").
        max_len: Maximum character length to ask the LLM for.
        llm_provider: Configured LLM provider instance.
        link_room: Characters that max_len holds back for the canonical URL.
            Text that already contains the URL may use them.
        retry_count: Number of retries if output exceeds limit.
        truncate_fallback: If True, truncate at sentence boundary
            when all retries are exhausted.
        silent: Suppress console output.
        console: Rich Console instance for output (required if
            not silent).

    Returns:
        AutoRewriteResult with success status and rewritten article
        or error message.
    """
    from .llm import LLMProviderError

    def allowed(text: str) -> int:
        has_link = article.canonical_url and article.canonical_url in text
        return max_len + (link_room if has_link else 0)

    def cut(text: str) -> str:
        whole = truncate_at_sentence(text, allowed(text))
        return whole if len(whole) <= allowed(whole) else truncate_at_sentence(text, max_len)

    if not silent and console:
        console.print(
            f"[dim]Content too long for {platform_name} "
            f"({len(article.body)} > {max_len})[/dim]"
        )
        retry_info = (
            f" (max {retry_count} retries)" if retry_count else ""
        )
        console.print(
            f"[dim]Generating auto-rewrite using "
            f"{llm_provider.model}{retry_info}...[/dim]"
        )

    try:
        rewrite_result = None
        prev_text = None
        last_length = None
        max_attempts = retry_count + 1

        for attempt in range(max_attempts):
            if attempt > 0 and not silent and console:
                console.print(
                    f"[yellow]Retry {attempt}/{retry_count} "
                    f"(previous: {last_length}/{max_len} chars, "
                    f"{last_length - max_len} over)[/yellow]"
                )

            rewrite_result = llm_provider.rewrite(
                title=article.title,
                body=article.body,
                max_chars=max_len,
                platform=platform_name,
                previous_attempt=prev_text,
                previous_length=last_length,
            )

            last_length = len(rewrite_result.text)

            if last_length <= allowed(rewrite_result.text):
                break

            prev_text = rewrite_result.text

        # Check final result
        final_text = rewrite_result.text

        if len(final_text) <= allowed(final_text):
            pct = len(final_text) * 100 // max_len
            if not silent and console:
                console.print(
                    f"[green]✓ Generated {len(final_text)}/{max_len} "
                    f"char rewrite ({pct}%)[/green]"
                )
            return AutoRewriteResult(
                success=True,
                article=apply_rewrite(article, final_text),
                rewrite_text=final_text,
            )

        if truncate_fallback:
            truncated = cut(final_text)
            pct = len(truncated) * 100 // max_len
            if not silent and console:
                console.print(
                    f"[yellow]⚠ Truncated to {len(truncated)}/{max_len} "
                    f"chars ({pct}%)[/yellow]"
                )
            return AutoRewriteResult(
                success=True,
                article=apply_rewrite(article, truncated),
                rewrite_text=truncated,
            )

        # All retries failed, no truncate fallback
        return AutoRewriteResult(
            success=False,
            error=(
                f"Auto-rewrite still too long after {max_attempts} "
                f"attempt(s): {len(final_text)} chars (limit: {max_len}). "
                f"Use --auto-rewrite-retry or --auto-rewrite-truncate."
            ),
        )

    except LLMProviderError as e:
        return AutoRewriteResult(
            success=False,
            error=f"Auto-rewrite failed: {e}",
        )
