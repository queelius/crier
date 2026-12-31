"""Automated publishing workflows, independent of CLI input and rendering.

Workflow results retain their original PublishOutcome, including recovery,
recording errors and thread IDs. Only the caller formats them or chooses an
exit code.
"""

from dataclasses import dataclass, replace
from enum import Enum
from pathlib import Path
from typing import Any, Callable, Iterator, Mapping

from .publication_receipts import UnreadableReceipt
from .publishing import (
    PublishOutcome,
    PublishRequest,
    RewriteOptions,
    ThreadOptions,
    preview_rewrite,
    publish_and_record,
    recover_unrecorded,
)
from .scheduler import ScheduledPost


@dataclass(frozen=True)
class FailedPublication:
    platform: str
    canonical_url: str | None
    source_file: Path | None
    failed_at: str | None = None

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "FailedPublication":
        source = record.get("source_file")
        return cls(
            record["platform"],
            record["canonical_url"],
            Path(source) if source else None,
            record.get("error_at"),
        )


class RetryAction(str, Enum):
    WOULD_RECORD = "would_record"
    WOULD_RETRY = "would_retry"


@dataclass(frozen=True)
class RetryAttempt:
    failure: FailedPublication
    outcome: PublishOutcome | None = None
    preview_action: RetryAction | None = None
    problem: str | None = None

    @property
    def success(self) -> bool:
        return self.problem is None and (
            self.preview_action is not None or (self.outcome is not None and self.outcome.success)
        )

    @property
    def error(self) -> str | None:
        return self.problem or (self.outcome.error if self.outcome else None)


def retry_publication(
    failure: FailedPublication,
    *,
    dry_run: bool = False,
    on_retry: Callable[[FailedPublication], None] | None = None,
) -> RetryAttempt:
    """Recover local recording first, even when the source has disappeared."""
    source = failure.source_file
    request = PublishRequest(source, failure.platform) if source is not None else None
    outcome = None
    if request is not None:
        try:
            outcome = recover_unrecorded(request, failed_at=failure.failed_at, dry_run=dry_run)
        except UnreadableReceipt as exc:
            return RetryAttempt(failure, problem=f"Cannot read recovery receipt: {exc}")
    if outcome is None and (source is None or not source.exists()):
        return RetryAttempt(failure, problem="Source file not found")
    if dry_run:
        action = RetryAction.WOULD_RECORD if outcome else RetryAction.WOULD_RETRY
        return RetryAttempt(failure, outcome=outcome, preview_action=action)
    if on_retry is not None:
        on_retry(failure)
    if outcome is None:
        outcome = publish_and_record(request, failed_at=failure.failed_at)
    return RetryAttempt(failure, outcome=outcome)


@dataclass(frozen=True)
class ScheduledPublication:
    post: ScheduledPost
    outcome: PublishOutcome | None = None
    problem: str | None = None

    @property
    def success(self) -> bool:
        return self.problem is None and self.outcome is not None and self.outcome.success

    @property
    def error(self) -> str | None:
        return self.problem or (self.outcome.error if self.outcome else None)


def _scheduled_request(post: ScheduledPost, source: Path) -> PublishRequest:
    return PublishRequest(
        source,
        post.platform,
        draft=post.draft,
        rewrite=RewriteOptions(
            content=post.rewrite,
            author=post.rewrite_author,
            auto=post.auto_rewrite,
            retry_count=post.auto_rewrite_retry,
            truncate=post.auto_rewrite_truncate,
            temperature=post.temperature,
            model=post.model,
        ),
        thread=ThreadOptions(post.thread, post.thread_style),
    )


def preview_scheduled_post(post: ScheduledPost) -> str | None:
    """Why a scheduled post would fail because of its options or its rewrite, or None."""
    from .scheduler import resolve_scheduled_source

    try:
        return preview_rewrite(
            _scheduled_request(post, resolve_scheduled_source(post.file_path))
        )
    except Exception as exc:  # noqa: BLE001 — one bad post must not hide the others
        return str(exc)


def dispatch_due_posts(
    *, silent: bool = True, console: Any = None
) -> Iterator[ScheduledPublication]:
    """Claim due work once and yield each completed attempt for presentation.

    Iteration performs writes; callers must exhaust the iterator to process the
    entire claimed batch. Use scheduler.get_due_posts() for read-only previews.
    Schedule state remains terminal after a remote success even if recording
    failed, so dispatch never repeats that known remote write.
    """
    from .scheduler import claim_due_posts, resolve_scheduled_source, update_scheduled_post

    for post in claim_due_posts():
        outcome, problem = None, None
        try:
            source = resolve_scheduled_source(post.file_path)
            if not source.exists():
                raise RuntimeError("Source file not found")
            outcome = publish_and_record(
                _scheduled_request(post, source), silent=silent, console=console
            )
        except Exception as exc:
            problem = str(exc)
        status = "published" if outcome is not None and outcome.remote_success else "failed"
        error = problem or (outcome.error if outcome is not None else None)
        update_scheduled_post(post.id, status=status, error=error)
        yield ScheduledPublication(replace(post, status=status, error=error), outcome, problem)
