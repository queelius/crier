"""Automated retry and scheduled-dispatch services retain real publication outcomes."""

from datetime import datetime, timedelta, timezone

import pytest

from crier import registry


@pytest.fixture
def source(recording_platform, tmp_path):
    path = tmp_path / "post.md"
    path.write_text("---\ntitle: Post\ncanonical_url: https://site/post\n---\nBody.")
    return path


def seed_unrecorded(source, monkeypatch):
    from crier.publishing import PublishRequest, publish_and_record

    with monkeypatch.context() as patcher:

        def unavailable(**kwargs):
            raise RuntimeError("registry unavailable")

        patcher.setattr(registry, "record_publication", unavailable)
        outcome = publish_and_record(PublishRequest(source, "test_platform"))
    assert outcome.remote_success and not outcome.success


def failure(source):
    from crier.dispatch import FailedPublication

    return FailedPublication.from_record(
        {
            "canonical_url": "https://site/post",
            "platform": "test_platform",
            "source_file": str(source) if source else None,
            "error_at": None,
        }
    )


def test_retry_records_publication_once(source, recording_platform):
    from crier.dispatch import retry_publication
    from crier.publishing import PublicationState

    result = retry_publication(failure(source))
    assert result.success and result.error is None
    assert result.outcome.state == PublicationState.RECORDED
    assert registry.get_publication_id("https://site/post", "test_platform") == "remote-1"
    assert len(recording_platform.articles) == 1


def test_retry_recovers_receipt_before_checking_missing_source(
    source, recording_platform, monkeypatch
):
    from crier.dispatch import retry_publication

    seed_unrecorded(source, monkeypatch)
    source.unlink()
    result = retry_publication(failure(source))
    assert result.success and result.outcome.recovered
    assert len(recording_platform.articles) == 1


@pytest.mark.parametrize("receipt", [False, True])
def test_retry_preview_is_read_only(source, recording_platform, monkeypatch, receipt):
    from crier.dispatch import RetryAction, retry_publication
    from crier.publication_receipts import load_receipt

    if receipt:
        seed_unrecorded(source, monkeypatch)
        source.unlink()
    result = retry_publication(failure(source), dry_run=True)
    assert result.success
    assert result.preview_action == (
        RetryAction.WOULD_RECORD if receipt else RetryAction.WOULD_RETRY
    )
    assert registry.get_all_articles() == {}
    assert len(recording_platform.articles) == int(receipt)
    assert (load_receipt(source, "test_platform") is not None) == receipt


@pytest.mark.parametrize("source_exists", [False, True])
def test_corrupt_receipts_block_retry_before_source_validation(
    source, recording_platform, source_exists
):
    from crier.dispatch import retry_publication
    from crier.publication_receipts import _path

    path = _path(source, "test_platform")
    path.parent.mkdir(parents=True)
    path.write_text("{bad json")
    if not source_exists:
        source.unlink()
    result = retry_publication(failure(source))
    assert not result.success
    assert "Cannot read recovery receipt" in result.error
    assert result.outcome is None
    assert recording_platform.articles == []
    assert registry.get_all_articles() == {}
    assert path.read_text() == "{bad json"


@pytest.mark.parametrize("has_source", [False, True])
def test_retry_reports_missing_source_without_mutation(source, recording_platform, has_source):
    from crier.dispatch import retry_publication

    source.unlink()
    result = retry_publication(failure(source if has_source else None))
    assert not result.success
    assert result.error == "Source file not found"
    assert result.outcome is None
    assert recording_platform.articles == []
    assert registry.get_all_articles() == {}


def schedule(source, **kwargs):
    from crier.scheduler import create_scheduled_post

    return create_scheduled_post(
        str(source), "test_platform", datetime.now(timezone.utc) - timedelta(minutes=1), **kwargs
    )


def test_due_dispatch_preserves_draft_rewrite_and_terminal_state(source, recording_platform):
    from crier.dispatch import dispatch_due_posts
    from crier.scheduler import get_scheduled_post

    post = schedule(source, draft=True, rewrite="Rewritten.", rewrite_author="Editor")
    results = list(dispatch_due_posts())
    assert len(results) == 1
    attempt = results[0]
    assert attempt.post.id == post.id
    assert attempt.success and attempt.error is None
    assert attempt.post.status == "published"
    assert get_scheduled_post(post.id).status == "published"
    assert recording_platform.articles[0].body == "Rewritten."
    assert recording_platform.articles[0].published is False
    info = registry.get_publication_info("https://site/post", "test_platform")
    assert info["rewrite_author"] == "Editor"
    assert attempt.outcome.request.draft is True
    assert list(dispatch_due_posts()) == []
    assert len(recording_platform.articles) == 1


def test_due_dispatch_isolates_bad_post_and_finishes_remaining_claims(source, recording_platform):
    from crier.dispatch import dispatch_due_posts
    from crier.scheduler import get_scheduled_post

    bad = schedule(source.parent / "missing.md")
    good = schedule(source)
    attempts = list(dispatch_due_posts())
    assert len(attempts) == 2
    assert attempts[0].post.id == bad.id and not attempts[0].success
    assert attempts[0].error == "Source file not found"
    assert attempts[0].outcome is None
    assert attempts[1].post.id == good.id and attempts[1].success
    assert get_scheduled_post(bad.id).status == "failed"
    assert get_scheduled_post(good.id).status == "published"
    assert len(recording_platform.articles) == 1


def test_due_dispatch_retains_remote_identity_after_recording_failure(
    source, recording_platform, monkeypatch
):
    from crier.dispatch import dispatch_due_posts
    from crier.scheduler import get_scheduled_post
    from crier.publication_receipts import load_receipt

    def unavailable(**kwargs):
        raise RuntimeError("registry unavailable")

    monkeypatch.setattr(registry, "record_publication", unavailable)
    post = schedule(source)
    (attempt,) = dispatch_due_posts()
    assert not attempt.success
    assert attempt.outcome.remote_success
    assert attempt.outcome.article_id == "remote-1"
    assert attempt.error == "registry unavailable"
    stored = get_scheduled_post(post.id)
    assert stored.status == "published" and stored.error == attempt.error
    assert load_receipt(source, "test_platform") is not None
    assert list(dispatch_due_posts()) == []
    assert len(recording_platform.articles) == 1


def test_due_dispatch_retains_thread_ids_and_style(source, recording_platform):
    from crier.dispatch import dispatch_due_posts

    source.write_text(
        "---\ntitle: Thread\ncanonical_url: https://site/thread\n---\n" + "Sentence. " * 50
    )
    schedule(source, thread=True, thread_style="simple")
    (attempt,) = dispatch_due_posts()
    assert attempt.success and attempt.outcome.is_thread
    assert attempt.outcome.thread_ids == ["thread-1", "thread-2"]
    assert attempt.outcome.request.thread.style.value == "simple"
    assert registry.get_thread_ids("https://site/thread", "test_platform") == [
        "thread-1",
        "thread-2",
    ]


def test_future_schedule_is_not_claimed_or_mutated(source, recording_platform):
    from crier.dispatch import dispatch_due_posts
    from crier.scheduler import create_scheduled_post, get_schedule_path

    create_scheduled_post(
        str(source), "test_platform", datetime.now(timezone.utc) + timedelta(days=1)
    )
    before = get_schedule_path().read_bytes()
    assert list(dispatch_due_posts()) == []
    assert get_schedule_path().read_bytes() == before
    assert recording_platform.articles == []


def test_retry_cli_keeps_partial_failure_json_and_exit_code(source, recording_platform):
    import json
    from click.testing import CliRunner
    from crier.cli import cli

    registry.record_failure(
        "https://site/post", "test_platform", "old failure", title="Post", source_file=source
    )
    registry.record_failure(
        "https://site/missing",
        "test_platform",
        "old failure",
        title="Missing",
        source_file=source.parent / "missing.md",
    )
    result = CliRunner().invoke(cli, ["audit", "--retry", "--json"])
    assert result.exit_code == 2, result.output
    data = json.loads(result.output)
    assert data["summary"] == {"succeeded": 1, "failed": 1}
    attempts = {item["canonical_url"]: item for item in data["results"]}
    assert attempts["https://site/post"] == {
        "platform": "test_platform",
        "canonical_url": "https://site/post",
        "success": True,
        "url": "https://remote/1",
    }
    assert attempts["https://site/missing"] == {
        "platform": "test_platform",
        "canonical_url": "https://site/missing",
        "success": False,
        "error": "Source file not found",
    }


def test_schedule_cli_keeps_partial_failure_json_and_exit_code(source, recording_platform):
    import json
    from click.testing import CliRunner
    from crier.cli import cli

    bad = schedule(source.parent / "missing.md")
    good = schedule(source)
    result = CliRunner().invoke(cli, ["schedule", "run", "--json"])
    assert result.exit_code == 2, result.output
    data = json.loads(result.output)
    assert data["processed"] == 2
    assert data["summary"] == {"succeeded": 1, "failed": 1}
    attempts = {item["id"]: item for item in data["results"]}
    assert attempts[bad.id] == {
        "id": bad.id,
        "platform": "test_platform",
        "success": False,
        "error": "Source file not found",
    }
    assert attempts[good.id] == {
        "id": good.id,
        "platform": "test_platform",
        "success": True,
        "url": "https://remote/1",
        "article_id": "remote-1",
    }


def test_schedule_cli_goes_on_after_an_error_with_brackets(
    source, recording_platform, monkeypatch
):
    """Regression: Rich took ``[/x]`` for markup, and the crash left the next post claimed."""
    from click.testing import CliRunner
    from crier.cli import cli
    from crier.scheduler import get_scheduled_post

    publish = recording_platform.publish

    def reject_first(adapter, article):
        if article.title == "Rejected":
            raise RuntimeError("bad tag [/x]")
        return publish(adapter, article)

    monkeypatch.setattr(recording_platform, "publish", reject_first)
    rejected = source.with_name("rejected.md")
    rejected.write_text("---\ntitle: Rejected\ncanonical_url: https://site/rejected\n---\nBody.")
    posts = [schedule(rejected), schedule(source)]

    result = CliRunner().invoke(cli, ["schedule", "run"])
    assert [get_scheduled_post(post.id).status for post in posts] == ["failed", "published"]
    assert result.exit_code == 2
    assert "[/x]" in result.output


def test_retry_announces_work_before_remote_write(source, recording_platform, monkeypatch):
    from crier.dispatch import retry_publication

    events = []
    original = recording_platform.publish

    def publish(adapter, article):
        events.append("published")
        return original(adapter, article)

    monkeypatch.setattr(recording_platform, "publish", publish)
    result = retry_publication(failure(source), on_retry=lambda item: events.append("retry"))
    assert result.success
    assert events == ["retry", "published"]


def test_retry_preview_does_not_announce_an_execution(source, recording_platform):
    from crier.dispatch import retry_publication

    events = []
    result = retry_publication(
        failure(source), dry_run=True, on_retry=lambda item: events.append("retry")
    )
    assert result.success
    assert events == []
    assert recording_platform.articles == []
