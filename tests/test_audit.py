"""Application-level audit planning, independent of Click and rendering."""

from pathlib import Path

from crier.registry import get_all_articles, record_publication, set_archived


def write_source(root, name, canonical=True):
    path = root / name
    url = f"canonical_url: https://site/{path.stem}\n" if canonical else ""
    path.write_text(f"---\ntitle: {path.stem}\n{url}---\nBody.")
    return path


def test_audit_matrix_is_sorted_and_missing_items_are_typed(tmp_registry):
    from crier.audit import AuditItem, audit_content

    b = write_source(tmp_registry, "b.md")
    a = write_source(tmp_registry, "a.md")
    record_publication("https://site/a", "devto", "1", "https://dev/1", title="a")
    report = audit_content([b, a], ["devto", "bluesky"])
    assert report.platforms == ("devto", "bluesky")
    assert [row.source_file for row in report.files] == [a, b]
    assert report.files[0].published_on == frozenset({"devto"})
    assert report.published_count == 1
    assert report.missing == (
        AuditItem(a, "bluesky", "https://site/a", "a"),
        AuditItem(b, "devto", "https://site/b", "b"),
        AuditItem(b, "bluesky", "https://site/b", "b"),
    )
    assert set(get_all_articles()) == {"https://site/a"}


def test_audit_keeps_unreadable_and_noncanonical_rows(tmp_registry):
    from crier.audit import audit_content

    missing = tmp_registry / "gone.md"
    no_url = write_source(tmp_registry, "no-url.md", canonical=False)
    report = audit_content([no_url, missing], ["devto"])
    assert [row.title for row in report.files] == ["gone.md", "no-url"]
    assert all(row.canonical_url is None for row in report.files)
    assert report.missing == ()
    assert report.published_count == 0
    assert get_all_articles() == {}


def test_archive_filter_preserves_order_and_unreadable_files(tmp_registry):
    from crier.audit import exclude_archived

    archived = write_source(tmp_registry, "old.md")
    current = write_source(tmp_registry, "new.md")
    missing = tmp_registry / "gone.md"
    record_publication("https://site/old", "devto", "1", "https://dev/1", title="old")
    set_archived("https://site/old")
    assert exclude_archived([current, archived, missing]) == [current, missing]


def test_audit_accepts_string_paths(tmp_registry):
    from crier.audit import audit_content

    source = write_source(tmp_registry, "post.md")
    report = audit_content([str(source)], ["devto"])
    assert report.missing[0].source_file == Path(source)


def test_interactive_audit_publishes_only_selected_typed_item(
    recording_platform, tmp_path, monkeypatch
):
    from types import SimpleNamespace
    from click.testing import CliRunner
    from crier.cli import cli

    write_source(tmp_path, "first.md")
    write_source(tmp_path, "second.md")

    def select(message, *, choices):
        return SimpleNamespace(
            ask=lambda: [choice.value for choice in choices if choice.value.title == "second"]
        )

    monkeypatch.setattr("questionary.checkbox", select)
    result = CliRunner().invoke(cli, ["audit", str(tmp_path), "--to", "test_platform", "--publish"])
    assert result.exit_code == 0, result.output
    assert [article.title for article in recording_platform.articles] == ["second"]
    assert set(get_all_articles()) == {"https://site/second"}
