"""The opt-in ``hugo_permalinks`` setting, with a stand-in for the hugo program."""

import os
import stat

import pytest
import yaml

from crier.audit import audit_content
from crier.checker import check_file
from crier.converters import parse_markdown_file
from crier.registry import record_publication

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

    record_publication("https://e.com/blog/post/a/", "devto", "1", None, title="Before")
    page = site(hugo_permalinks=True)
    assert parse_markdown_file(page).canonical_url == "https://e.com/blog/2024/a/"
    assert setup_findings(page) == []
    assert audit_content([page], ["devto"]).missing == ()  # sent before the setting was on


@pytest.mark.parametrize(
    "script",
    [None, "echo broken config >&2; exit 1", "echo not a listing", "echo path,permalink"],
    ids=["not-installed", "fails", "other-output", "page-missing"],
)
def test_without_an_answer_there_is_no_address_and_the_check_says_so(site, tmp_path, script):
    """A guess would make posts sent under Hugo's address look new, and send them again."""
    if script:
        install_hugo(tmp_path / "bin", script)
    page = site(hugo_permalinks=True)
    assert parse_markdown_file(page).canonical_url is None
    report = check_file(page, ["devto"])
    assert report.passed and len(setup_findings(page)) == 1


def test_a_hugo_program_in_the_content_folder_is_never_run(site, monkeypatch):
    page = site(hugo_permalinks=True)
    ran = install_hugo(page.parent, LISTING)
    monkeypatch.chdir(page.parent)
    monkeypatch.setenv("PATH", ".")
    assert parse_markdown_file(page).canonical_url is None
    assert not ran.exists()
