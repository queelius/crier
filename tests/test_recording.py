"""A post that went out must be found again, however it was sent and whoever recorded it."""

import sqlite3
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from crier import registry
from crier.audit import audit_content
from crier.campaign import build_plan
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
    """The posts that audit would still send. A campaign must choose the same ones."""
    report = audit_content(posts, [PLATFORM])
    by_audit = [row.source_file for row in report.files if PLATFORM not in row.published_on]
    by_campaign = [post["file"] for post in build_plan("c", list(posts), [PLATFORM])["posts"]]
    assert sorted(map(Path, by_campaign)) == by_audit
    return by_audit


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


def test_articles_that_share_a_path_ending_and_a_title_stay_apart(
    recording_platform, tmp_registry
):
    """2.1 stored some paths as typed, so ``index.md`` can be the tail of many files."""
    posts = [
        write_post(tmp_registry, f"{n}/index.md", f"title: Weekly\ncanonical_url: https://e.com/{n}")
        for n in ("one", "two")
    ]
    registry.record_publication(
        "https://e.com/one", PLATFORM, "1", None, title="Weekly", source_file="index.md"
    )
    assert unsent(*posts) == posts[1:]
    assert publish_and_record(PublishRequest(posts[1], PLATFORM)).success
    assert unsent(*posts) == []


@pytest.mark.parametrize(
    ("page", "address_in_2_1"),
    [
        ("---\nurl: /2012/x.html\n", "https://e.com/2012/x.html/"),
        ("---\nurl: https://e.com/x/\n", "https://e.com/https://e.com/x/"),
        ("---\nurl: https://other.org/x\n", "https://e.com/https://other.org/x/"),
        ("---\nurl: /\n", "https://e.com//"),
        ("\ufeff---\nslug: x\n", "https://e.com/post/a/"),
    ],
    ids=["html", "own-site", "other-site", "home", "byte-order-mark"],
)
def test_post_sent_under_its_2_1_address_is_not_sent_again(
    page, address_in_2_1, recording_platform, tmp_registry
):
    """The title was edited since, so only the address can tell."""
    configure(site_base_url="https://e.com", content_paths=["content"])
    post = write_post(tmp_registry, "post/a.md", "")
    registry.record_publication(
        address_in_2_1, PLATFORM, "1", None, title="Before", source_file=post
    )
    post.write_text(f"{page}title: After\n---\nBody.", encoding="utf-8")
    assert unsent(post) == []
    assert publish_and_record(PublishRequest(post, PLATFORM)).success
    assert len(registry.get_all_articles()) == 1


def test_file_used_again_for_a_new_article_is_sent(recording_platform, tmp_registry):
    """A monthly "Now" page keeps its file and title. Only its address is new."""
    for month in ("november", "december"):
        post = write_post(
            tmp_registry, "now.md", f"title: Now\ncanonical_url: https://e.com/now/{month}"
        )
        assert unsent(post) == [post]
        assert publish_and_record(PublishRequest(post, PLATFORM)).success
        assert unsent(post) == []


def test_audit_sends_no_post_without_a_real_title(recording_platform, tmp_registry):
    """``title: no`` is false in YAML, not the word "False"; a year is a title."""
    for i, title in enumerate(("no", "0", "[]", "1984")):
        write_post(tmp_registry, f"{i}.md", f"title: {title}\ncanonical_url: https://e.com/{i}")
    result = CliRunner().invoke(
        cli, ["audit", str(tmp_registry / "content"), "--to", PLATFORM, "--publish", "--yes"]
    )
    assert result.exit_code == 0, result.output
    assert [article.title for article in recording_platform.articles] == ["1984"]


def test_registry_without_ids_from_an_earlier_version_is_repaired(tmp_registry):
    """Only the address shows that a post without an id went out.

    crier 2.0 also stored neither for a tweet that nobody had made yet, and such a
    post must stay on the list.
    """
    rows = {
        "sent": ("https://remote/1", None),
        "unconfirmed": (None, None),
        "failed": (None, "timeout"),
    }
    for name, (url, error) in rows.items():
        registry.record_publication(None, PLATFORM, "1", url, title=name)
        with sqlite3.connect(tmp_registry / "crier.db") as db:
            db.execute(
                "UPDATE publications SET platform_id = NULL, last_error = ? WHERE slug = ?",
                (error, name),
            )
    registry.reset_connection()
    assert [name for name in rows if registry.is_published(name, PLATFORM)] == ["sent"]


class Crier1Project:
    """A project whose posts were recorded by crier 1.x in ``.crier/registry.yaml``."""

    def __init__(self, root: Path):
        self.root = root
        self.path = root / ".crier" / "registry.yaml"
        self.path.parent.mkdir()
        self.articles: dict = {}

    def post(self, name: str, **entry) -> Path:
        """Write a post that 1.x sent, or tried to send, to the test platform."""
        address = self.address(name)
        self.articles[address] = {
            "title": name,
            "source_file": f"content/{name}.md",
            "platforms": {PLATFORM: entry or {"id": "1", "url": f"https://remote/{name}"}},
        }
        self.path.write_text(yaml.safe_dump({"version": 2, "articles": self.articles}))
        return write_post(self.root, f"{name}.md", f"title: {name}\ncanonical_url: {address}")

    @staticmethod
    def address(name: str) -> str:
        return f"https://e.com/{name}/"


@pytest.fixture
def crier_1(tmp_registry):
    return Crier1Project(tmp_registry)


def next_run():
    """Every command opens the registry again."""
    registry.reset_connection()


def test_crier_1_posts_count_as_sent_and_the_file_is_only_read(crier_1, monkeypatch):
    """Regression: the import renamed a file that Git or crier 1.x may still use."""
    sent = crier_1.post("sent")
    failed = crier_1.post("failed", last_error="timeout", last_error_at="2025-01-01T00:00:00Z")
    before = crier_1.path.read_bytes()
    monkeypatch.chdir(sent.parent)

    next_run()
    assert unsent(sent, failed) == [failed]
    assert crier_1.path.read_bytes() == before
    assert [path.name for path in crier_1.path.parent.iterdir()] == ["registry.yaml"]


def test_crier_1_posts_removed_later_do_not_come_back(crier_1):
    """crier 1.x may still add posts to the file after the first import."""
    removed = crier_1.post("removed")
    next_run()
    result = CliRunner().invoke(cli, ["unregister", str(removed), "--platform", PLATFORM])
    assert result.exit_code == 0
    assert unsent(removed) == [removed]

    next_run()
    assert unsent(removed) == [removed]

    added = crier_1.post("added")
    next_run()
    assert unsent(removed, added) == [removed]


def test_database_wins_over_the_crier_1_registry(crier_1):
    """Only a failed attempt gives way: 1.x shows that the post had gone out before."""
    address = crier_1.address
    registry.record_publication(address("again"), PLATFORM, "2", None, title="again")
    registry.record_publication(address("deleted"), PLATFORM, "2", None, title="deleted")
    registry.record_deletion(address("deleted"), PLATFORM)
    registry.record_failure(address("retried"), PLATFORM, "duplicate", title="retried")

    again, _, retried = (crier_1.post(name) for name in ("again", "deleted", "retried"))
    next_run()
    assert registry.get_publication_id(address("again"), PLATFORM) == "2"
    assert registry.is_deleted(address("deleted"), PLATFORM)
    assert unsent(again, retried) == []
    assert registry.get_failures() == []


@pytest.mark.parametrize(
    "content",
    [
        b"articles: [",
        b"- a list",
        b"\xff\xfe\x00",
        b"articles: {https://e.com/good/: {platforms: {devto: {id: 1}}}, https://e.com/b/: text}",
        b"articles: {https://e.com/good/: {platforms: {devto: {id: 1}}}, "
        b"https://e.com/b/: {platforms: {devto: {id: \"\\ud800\"}}}}",
    ],
    ids=["broken-yaml", "list", "not-text", "odd-article", "unstorable-id"],
)
def test_odd_crier_1_registry_blocks_nothing_and_leaves_nothing(crier_1, content):
    crier_1.path.write_bytes(content)
    next_run()
    assert CliRunner().invoke(cli, ["status"]).exit_code == 0
    assert registry.get_all_articles() == {}

    fixed = crier_1.post("good")
    next_run()
    assert unsent(fixed) == []
