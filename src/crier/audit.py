"""Content audit planning, independent of command-line selection and rendering."""

from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

from .converters import parse_markdown_file
from .registry import find_tracked_article, is_archived, is_file_published, is_published


@dataclass(frozen=True)
class AuditItem:
    source_file: Path
    platform: str
    canonical_url: str
    title: str


@dataclass(frozen=True)
class AuditFile:
    source_file: Path
    title: str
    canonical_url: str | None
    published_on: frozenset[str]


@dataclass(frozen=True)
class AuditReport:
    files: tuple[AuditFile, ...]
    platforms: tuple[str, ...]

    @property
    def published_count(self) -> int:
        return sum(
            platform in row.published_on for row in self.files for platform in self.platforms
        )

    @property
    def missing(self) -> tuple[AuditItem, ...]:
        return tuple(
            AuditItem(row.source_file, platform, row.canonical_url, row.title)
            for row in self.files
            if row.canonical_url
            for platform in self.platforms
            if platform not in row.published_on
        )


def exclude_archived(files: Iterable[str | Path]) -> list[Path]:
    """Keep discoverable files when archive status cannot be established."""
    selected = []
    for file in files:
        path = Path(file)
        try:
            article = parse_markdown_file(str(path))
            tracked = find_tracked_article(article.canonical_url, path, article.title)
            if tracked is not None and is_archived(tracked):
                continue
        except Exception:
            pass
        selected.append(path)
    return selected


def audit_content(files: Iterable[str | Path], platforms: Iterable[str]) -> AuditReport:
    """Build a published/missing matrix without changing registry state."""
    targets = tuple(platforms)
    rows = []
    for path in sorted(Path(file) for file in files):
        try:
            article = parse_markdown_file(str(path))
            canonical, title = article.canonical_url, article.title
        except Exception:
            canonical, title = None, path.name
        published_on = frozenset(
            platform for platform in targets
            if (canonical and is_published(canonical, platform))
            or is_file_published(path, title, platform)
        )
        rows.append(AuditFile(path, title, canonical, published_on))
    return AuditReport(tuple(rows), targets)
