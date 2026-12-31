"""A post that went out must be found again, however it was sent and whoever recorded it."""

import sqlite3
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from crier import registry
from crier.audit import audit_content
from crier.cli import cli
from crier.config import get_config_path
from crier.platforms.base import PublishResult
from crier.publishing import PublishRequest, publish_and_record

PLATFORM = "test_platform"


def configure(**settings):
    path = get_config_path()
    path.write_text(yaml.safe_dump(yaml.safe_load(path.read_text()) | settings))


def write_post(root: Path, name: str, front_matter: str) -> Path:
    path = root / "content" / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"---\n{front_matter}\n---\nBody.")
    return path


def unsent(*posts: Path) -> list[Path]:
    report = audit_content(posts, [PLATFORM])
    return [row.source_file for row in report.files if PLATFORM not in row.published_on]


@pytest.mark.parametrize(
    "front_matters",
    [
        ('title: First\ncanonical_url: ""', 'title: Second\ncanonical_url: ""'),
        ('title: First\ncanonical_url: "  "', 'title: Second\ncanonical_url: "  "'),
        ("title: 1984", "title: 2026-01-02"),
        ("title: 日本語の記事", "title: 別の記事"),
        ('title: "🎉"', 'title: "🚀"'),
        ("title: Same", "title: Same"),
    ],
    ids=["empty-address", "blank-address", "unquoted-title", "cjk", "emoji", "same-title"],
)
def test_two_awkward_posts_are_both_recorded(front_matters, recording_platform, tmp_registry):
    """Regression (issue #4): the second post with an empty address broke a unique index."""
    posts = [write_post(tmp_registry, f"{i}.md", fm) for i, fm in enumerate(front_matters)]
    for post in posts:
        assert publish_and_record(PublishRequest(post, PLATFORM)).success
    assert unsent(*posts) == []
    assert len(registry.get_all_articles()) == 2


def test_post_without_a_returned_id_counts_as_sent(recording_platform, tmp_registry, monkeypatch):
    monkeypatch.setattr(
        recording_platform, "publish", lambda self, article: PublishResult(True, PLATFORM)
    )
    post = write_post(tmp_registry, "a.md", "title: A\ncanonical_url: https://e.com/a/")
    assert publish_and_record(PublishRequest(post, PLATFORM)).success
    assert unsent(post) == []


def test_manual_post_without_an_address_is_recorded_for_its_own_file(
    recording_platform, tmp_registry, monkeypatch
):
    """Two folders each holding ``index.md`` must not share one entry."""
    monkeypatch.setenv("CRIER_TEST_PLATFORM_API_KEY", "manual")
    posts = [write_post(tmp_registry, f"{n}/index.md", f"title: {n}") for n in ("one", "two")]
    for post in posts:
        monkeypatch.chdir(post.parent)
        result = CliRunner().invoke(
            cli, ["publish", "index.md", "--to", PLATFORM, "--yes", "--no-browser", "--no-check"]
        )
        assert result.exit_code == 0, result.output
    assert unsent(*posts) == []


def test_changed_address_does_not_make_a_sent_post_look_new(recording_platform, tmp_registry):
    """2.0.2 ignored ``slug``, so its recorded addresses differ from today's."""
    configure(site_base_url="https://e.com", content_paths=["content"])
    post = write_post(tmp_registry, "post/a/index.md", "title: A\nslug: b")
    registry.record_publication(
        "https://e.com/post/a/", PLATFORM, "1", None, title="A", source_file=post
    )
    copied = write_post(tmp_registry, "post/c/index.md", "title: A")
    assert unsent(post, copied) == [copied]


def test_registry_without_ids_from_an_earlier_version_is_repaired(tmp_registry):
    """Only failures may look unsent; an earlier version stored NULL for both."""
    for name, error in (("sent", None), ("failed", "timeout")):
        registry.record_publication(None, PLATFORM, "1", None, title=name)
        with sqlite3.connect(tmp_registry / "crier.db") as db:
            db.execute(
                "UPDATE publications SET platform_id = NULL, last_error = ? WHERE slug = ?",
                (error, name),
            )
    registry.reset_connection()
    assert registry.is_published("sent", PLATFORM)
    assert not registry.is_published("failed", PLATFORM)


def test_crier_1_registry_is_imported_once(tmp_registry, monkeypatch):
    """crier 2 looked only at its new database, so every 1.x post looked unsent."""
    address = "https://e.com/a/"
    post = write_post(tmp_registry, "a.md", f"title: A\ncanonical_url: {address}")
    legacy = tmp_registry / ".crier" / "registry.yaml"
    legacy.parent.mkdir()
    entry = {"title": "A", "source_file": "content/a.md", "platforms": {PLATFORM: {"id": "1"}}}
    legacy.write_text(yaml.safe_dump({"version": 2, "articles": {address: entry}}))
    # The same article may have been recorded again since the upgrade.
    registry.record_publication(address, "devto", "2", None, title="A", source_file=post)
    monkeypatch.chdir(post.parent)

    registry.reset_connection()
    assert unsent(post) == []
    assert registry.is_published(address, "devto")

    registry.remove_publication(address, PLATFORM)
    registry.reset_connection()
    assert unsent(post) == [post]
