"""Routing integration: Hugo owns its permalink rules; attribution is separate."""

import csv
import io
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import patch

import pytest

from crier.config import infer_canonical_url
from crier.converters.markdown import parse_markdown_file


def project(root):
    (root / "hugo.toml").write_text('baseURL = "https://example.com/"\n')
    page = root / "content" / "post" / "Mixed" / "index.md"
    page.parent.mkdir(parents=True)
    page.write_text("---\ntitle: Example\n---\n![figure](figure.png)")
    return page


def listing(path, url):
    output = io.StringIO()
    writer = csv.DictWriter(output, fieldnames=["path", "permalink"])
    writer.writeheader()
    writer.writerow({"path": str(path), "permalink": url})
    return subprocess.CompletedProcess([], 0, output.getvalue(), "")


def test_hugo_csv_is_authoritative_and_preserves_base_path(tmp_path):
    page = project(tmp_path)
    with patch(
        "subprocess.run", return_value=listing(page, "https://example.com/fr/2026/foo.html")
    ) as run:
        assert (
            infer_canonical_url(page, tmp_path / "content", "https://example.com")
            == "https://example.com/fr/2026/foo.html"
        )
    assert run.call_args.args[0][:3] == ["hugo", "list", "all"]


def test_unavailable_hugo_warns_and_fallback_handles_root_and_extensions(tmp_path):
    page = project(tmp_path)
    with (
        patch("subprocess.run", side_effect=FileNotFoundError),
        pytest.warns(UserWarning, match="Hugo.*fallback"),
    ):
        assert (
            infer_canonical_url(page, tmp_path / "content", "https://example.com", {"url": "/"})
            == "https://example.com/"
        )
    with patch("subprocess.run", side_effect=FileNotFoundError), pytest.warns(UserWarning):
        assert (
            infer_canonical_url(
                page, tmp_path / "content", "https://example.com", {"url": "/custom.html"}
            )
            == "https://example.com/custom.html"
        )


def test_external_canonical_does_not_relocate_local_images(tmp_path):
    page = project(tmp_path)
    page.write_text(
        "---\ntitle: Example\ncanonical_url: https://archive.example/paper/\n---\n![figure](figure.png)"
    )
    with patch("subprocess.run", return_value=listing(page, "https://example.com/post/mixed/")):
        article = parse_markdown_file(page, tmp_path / "content", "https://example.com")
    assert article.canonical_url == "https://archive.example/paper/"
    assert "https://example.com/post/mixed/figure.png" in article.body


@pytest.mark.skipif(not shutil.which("hugo"), reason="Hugo integration requires hugo")
def test_real_hugo_permalink_language_section_slug_and_case():
    # Snap Hugo cannot access /tmp. Keep this disposable fixture under HOME.
    with tempfile.TemporaryDirectory(prefix="crier-hugo-test-", dir=Path.home()) as directory:
        root = Path(directory)
        page = project(root)
        (root / "hugo.toml").write_text("""baseURL = "https://example.com/base/"
defaultContentLanguage = "en"
defaultContentLanguageInSubdir = true
[languages.en]
weight = 1
[permalinks.page]
post = "/:year/:slug/"
""")
        page.write_text("---\ntitle: Example\ndate: 2026-01-02\nslug: Mixed-Slug\n---\nHello")
        assert (
            infer_canonical_url(page, root / "content", "https://example.com/base")
            == "https://example.com/base/en/2026/mixed-slug/"
        )
        # Branch slug also changes descendant paths in Hugo.
        section = root / "content" / "about" / "_index.md"
        section.parent.mkdir()
        section.write_text("---\ntitle: About\nslug: Other\n---\n")
        child = section.parent / "Child.md"
        child.write_text("---\ntitle: Child\n---\n")
        assert (
            infer_canonical_url(section, root / "content", "https://example.com/base")
            == "https://example.com/base/en/other/"
        )
        assert (
            infer_canonical_url(child, root / "content", "https://example.com/base")
            == "https://example.com/base/en/other/child/"
        )


@pytest.mark.parametrize(
    "result",
    [
        subprocess.CompletedProcess([], 0, "wrong,headers\nx,y\n", ""),
        subprocess.CompletedProcess([], 0, "path,permalink\nother.md,https://example.com/a/\n", ""),
        subprocess.TimeoutExpired("hugo", 60),
        subprocess.CalledProcessError(1, "hugo", stderr="configuration failed"),
    ],
)
def test_invalid_or_failed_listing_warns_instead_of_silently_claiming_hugo_url(tmp_path, result):
    page = project(tmp_path)
    options = {"side_effect": result} if isinstance(result, Exception) else {"return_value": result}
    with (
        patch("subprocess.run", **options),
        pytest.warns(UserWarning, match="approximate path fallback"),
    ):
        assert (
            infer_canonical_url(page, tmp_path / "content", "https://example.com")
            == "https://example.com/post/Mixed/"
        )


def test_relative_csv_paths_and_base_override(tmp_path):
    page = project(tmp_path)
    with patch(
        "subprocess.run",
        return_value=listing(page.relative_to(tmp_path), "https://other.example/site/post/"),
    ) as run:
        assert (
            infer_canonical_url(page, tmp_path / "content", "https://other.example/site/")
            == "https://other.example/site/post/"
        )
    assert run.call_args.kwargs["env"]["HUGO_BASEURL"] == "https://other.example/site/"


def test_ambiguous_multilingual_source_warns(tmp_path):
    page = project(tmp_path)
    first = listing(page, "https://example.com/en/page/").stdout
    second = listing(page, "https://example.com/fr/page/").stdout.splitlines()[1]
    result = subprocess.CompletedProcess([], 0, first + second + "\n", "")
    with patch("subprocess.run", return_value=result), pytest.warns(UserWarning, match="found 2"):
        infer_canonical_url(page, tmp_path / "content", "https://example.com")


def test_real_hugo_explicit_root_and_html_urls():
    if not shutil.which("hugo"):
        pytest.skip("Hugo integration requires hugo")
    with tempfile.TemporaryDirectory(prefix="crier-hugo-test-", dir=Path.home()) as directory:
        root = Path(directory)
        page = project(root)
        page.write_text("---\ntitle: Root\nurl: /\n---\n")
        assert (
            infer_canonical_url(page, root / "content", "https://override.example")
            == "https://override.example/"
        )
        page.write_text("---\ntitle: HTML\nurl: /custom.html\n---\n")
        assert (
            infer_canonical_url(page, root / "content", "https://override.example")
            == "https://override.example/custom.html"
        )


def test_non_hugo_fallback_preserves_absolute_url_and_root(tmp_path):
    page = tmp_path / "index.md"
    page.touch()
    assert (
        infer_canonical_url(page, tmp_path, "https://example.com/base")
        == "https://example.com/base/"
    )
    assert (
        infer_canonical_url(
            page, tmp_path, "https://example.com", {"url": "https://other.example/paper.pdf"}
        )
        == "https://other.example/paper.pdf"
    )


def test_hugo_directory_config_detection(tmp_path):
    from crier._urls import find_hugo_project

    config = tmp_path / "config" / "_default"
    config.mkdir(parents=True)
    (config / "hugo.toml").write_text('baseURL = "https://example.com/"')
    assert find_hugo_project(tmp_path / "articles") == tmp_path


def test_legacy_hugo_config_with_custom_content_directory(tmp_path):
    from crier._urls import find_hugo_project

    (tmp_path / "config.toml").write_text('contentDir = "articles"\n')
    content = tmp_path / "articles"
    content.mkdir()
    assert find_hugo_project(content) == tmp_path


def test_bulk_audit_reuses_one_hugo_listing_and_next_operation_refreshes(tmp_path):
    from crier.audit import audit_content

    first = project(tmp_path)
    second = first.parent.parent / "Second.md"
    second.write_text("---\ntitle: Second\n---\nHello")
    output = listing(first, "https://example.com/first/").stdout
    output += listing(second, "https://example.com/second/").stdout.splitlines()[1] + "\n"
    result = subprocess.CompletedProcess([], 0, output, "")
    with (
        patch("subprocess.run", return_value=result) as run,
        patch("crier.converters.markdown.get_site_base_url", return_value="https://example.com"),
        patch(
            "crier.converters.markdown.get_content_paths", return_value=[str(tmp_path / "content")]
        ),
        patch("crier.audit.is_published", return_value=False),
    ):
        report = audit_content([first, second], ["devto"])
        assert {row.canonical_url for row in report.files} == {
            "https://example.com/first/",
            "https://example.com/second/",
        }
        assert run.call_count == 1
        audit_content([first, second], ["devto"])
        assert run.call_count == 2


def test_nested_snapshot_reuses_listing_and_exception_discards_it(tmp_path):
    from crier._urls import url_resolution_snapshot

    page = project(tmp_path)
    with patch("subprocess.run", return_value=listing(page, "https://example.com/old/")) as run:
        with pytest.raises(RuntimeError), url_resolution_snapshot():
            assert (
                infer_canonical_url(page, tmp_path / "content", "https://example.com")
                == "https://example.com/old/"
            )
            with url_resolution_snapshot():
                infer_canonical_url(page, tmp_path / "content", "https://example.com")
            assert run.call_count == 1
            raise RuntimeError("abort operation")
        run.return_value = listing(page, "https://example.com/new/")
        assert (
            infer_canonical_url(page, tmp_path / "content", "https://example.com")
            == "https://example.com/new/"
        )
        assert run.call_count == 2
        infer_canonical_url(page, tmp_path / "content", "https://example.com")
        assert run.call_count == 3  # standalone calls never retain a snapshot


def test_snapshot_keeps_base_urls_separate_and_caches_failed_listing(tmp_path):
    from crier._urls import url_resolution_snapshot

    page = project(tmp_path)
    with patch("subprocess.run", side_effect=FileNotFoundError) as run, url_resolution_snapshot():
        for base in ["https://example.com", "https://example.com", "https://other.example"]:
            with pytest.warns(UserWarning, match="approximate path fallback"):
                infer_canonical_url(page, tmp_path / "content", base)
        assert run.call_count == 2
