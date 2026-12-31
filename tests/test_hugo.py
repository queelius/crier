"""The opt-in ``hugo_permalinks`` setting, with a stand-in for the hugo program."""

import os
import stat

import pytest
import yaml

from crier.audit import audit_content
from crier.checker import check_file
from crier.converters import parse_markdown_file
from crier.publishing import PublishRequest, publish_and_record

pytestmark = pytest.mark.skipif(os.name == "nt", reason="the stand-in is a shell script")


def install_hugo(folder, script):
    """Install a stand-in that runs ``script`` and leaves a ``ran`` file beside it."""
    folder.mkdir(exist_ok=True)
    program = folder / "hugo"
    program.write_text(f"#!/bin/sh\n: > '{folder / 'ran'}'\n{script}\n")
    program.chmod(program.stat().st_mode | stat.S_IXUSR)
    return folder / "ran"


@pytest.fixture
def site(tmp_path, monkeypatch):
    """A site with one page, configured with ``configure(hugo_permalinks=...)``."""
    page = tmp_path / "site" / "content" / "post" / "a.md"
    page.parent.mkdir(parents=True)
    page.write_text("---\ntitle: A\n---\n![pic](/x.png)")
    config = tmp_path / "config.yaml"
    monkeypatch.setenv("CRIER_CONFIG", str(config))
    monkeypatch.setenv("CRIER_DB", str(tmp_path / "crier.db"))
    monkeypatch.setenv("PATH", str(tmp_path / "bin"))

    def configure(**settings):
        config.write_text(yaml.safe_dump({
            "site_root": str(tmp_path / "site"),
            "site_base_url": "https://e.com/blog",
            "content_paths": ["content"],
            **settings,
        }))
        return page

    return configure


def setup_findings(page):
    return [r for r in check_file(page, ["devto"]).results if r.check_name == "hugo-permalinks"]


LISTING = 'echo "path,title,permalink"\necho "content/post/a.md,A,${HUGO_BASEURL}2024/a/"'


def test_hugo_decides_the_address_only_when_asked(site, tmp_path):
    ran = install_hugo(tmp_path / "bin", LISTING)

    assert parse_markdown_file(site()).canonical_url == "https://e.com/blog/post/a/"
    assert not ran.exists()

    page = site(hugo_permalinks=True)
    assert parse_markdown_file(page).canonical_url == "https://e.com/blog/2024/a/"
    assert setup_findings(page) == []


@pytest.mark.parametrize(
    "script",
    [None, "echo broken config >&2; exit 1", "echo not a listing", "echo path,permalink"],
    ids=["not-installed", "fails", "other-output", "page-missing"],
)
def test_without_an_answer_the_path_decides_and_crier_says_so(site, tmp_path, script, caplog):
    if script:
        install_hugo(tmp_path / "bin", script)
    page = site(hugo_permalinks=True)
    assert parse_markdown_file(page).canonical_url == "https://e.com/blog/post/a/"
    assert str(page) in caplog.text
    report = check_file(page, ["devto"])
    assert report.passed and len(setup_findings(page)) == 1


BY_TITLE = """while read -r key value; do [ "$key" = title: ] && title=$value; done < "$4/content/post/a.md"
echo path,permalink; echo "content/post/a.md,${HUGO_BASEURL}$title/\""""


@pytest.mark.parametrize("sent_with_hugo", [True, False])
def test_what_hugo_says_never_makes_a_sent_post_look_new(
    sent_with_hugo, recording_platform, site, tmp_path
):
    install_hugo(tmp_path / "bin", BY_TITLE)
    page = site(hugo_permalinks=sent_with_hugo)
    assert publish_and_record(PublishRequest(page, "test_platform")).success
    path = "A" if sent_with_hugo else "post/a"
    assert recording_platform.articles[0].canonical_url == f"https://e.com/blog/{path}/"

    def is_sent():
        return audit_content([page], ["test_platform"]).missing == ()

    site(hugo_permalinks=not sent_with_hugo)
    assert is_sent()
    site(hugo_permalinks=True)
    page.write_text(page.read_text().replace("title: A", "title: B"))
    assert parse_markdown_file(page).canonical_url == "https://e.com/blog/B/"
    assert is_sent()
    install_hugo(tmp_path / "bin", "exit 1")
    page.write_text(page.read_text().replace("title: B", "title: C"))
    assert is_sent()


def test_a_hugo_program_in_the_content_folder_is_never_run(site, monkeypatch):
    page = site(hugo_permalinks=True)
    ran = install_hugo(page.parent, LISTING)
    monkeypatch.chdir(page.parent)
    monkeypatch.setenv("PATH", ".")
    assert parse_markdown_file(page).canonical_url == "https://e.com/blog/post/a/"
    assert not ran.exists()
