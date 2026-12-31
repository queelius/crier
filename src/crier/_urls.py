"""Source-to-URL mapping, delegated to Hugo when a Hugo project is present."""

import csv
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import io
import os
from pathlib import Path
import subprocess
from urllib.parse import urljoin, urlsplit
import warnings


def find_hugo_project(content_root: Path) -> Path | None:
    """Find the nearest Hugo configuration without assuming a content directory name."""
    for directory in (content_root, *content_root.parents):
        if (
            any(
                (directory / f"{stem}.{extension}").is_file()
                for stem in ("hugo", "config")
                if stem == "hugo"
                or directory in (content_root, content_root.parent)
                or (directory / "content").is_dir()
                for extension in ("toml", "yaml", "yml", "json")
            )
            or (directory / "config" / "_default").is_dir()
        ):
            return directory
    return None


@dataclass(frozen=True)
class _HugoListing:
    urls: dict[Path, set[str]]
    error: str | None = None


_listing_snapshot: ContextVar[dict[tuple[Path, str], _HugoListing] | None] = ContextVar(
    "hugo_listing_snapshot",
    default=None,
)


@contextmanager
def url_resolution_snapshot():
    """Share one Hugo listing per project/base URL during a synchronous operation.

    Nested services reuse the caller's snapshot. The outer operation always
    discards it on exit, including exceptions; subsequent operations reread
    current source/configuration. Context-local storage isolates concurrent
    operations. Standalone parsing, outside this scope, always reads afresh.
    """
    if _listing_snapshot.get() is not None:
        yield
        return
    token = _listing_snapshot.set({})
    try:
        yield
    finally:
        _listing_snapshot.reset(token)


def _read_hugo_listing(project: Path, base_url: str) -> _HugoListing:
    try:
        result = subprocess.run(
            ["hugo", "list", "all", "--source", str(project), "--noBuildLock"],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
            env={**os.environ, "HUGO_BASEURL": base_url.rstrip("/") + "/"},
        )
        rows = csv.DictReader(io.StringIO(result.stdout))
        if not rows.fieldnames or not {"path", "permalink"}.issubset(rows.fieldnames):
            raise ValueError("listing did not contain path and permalink columns")
        urls: dict[Path, set[str]] = {}
        for row in rows:
            if not row.get("path") or not row.get("permalink"):
                continue
            source = Path(row["path"])
            if not source.is_absolute():
                source = project / source
            urls.setdefault(source.resolve(), set()).add(row["permalink"])
        return _HugoListing(urls)
    except (OSError, subprocess.SubprocessError, ValueError, csv.Error) as error:
        return _HugoListing({}, str(error))


def hugo_page_url(file_path: Path, project: Path, base_url: str) -> str | None:
    """Resolve a source from Hugo's CSV listing, optionally scoped to a batch."""
    snapshot = _listing_snapshot.get()
    key = (project, base_url.rstrip("/"))
    listing = snapshot.get(key) if snapshot is not None else None
    if listing is None:
        listing = _read_hugo_listing(project, base_url)
        if snapshot is not None:
            snapshot[key] = listing
    matches = listing.urls.get(file_path, set())
    if listing.error is None and len(matches) == 1:
        return next(iter(matches))
    reason = listing.error or f"expected one permalink for {file_path}, found {len(matches)}"
    warnings.warn(
        f"Hugo URL inference failed for {file_path}: {reason}. "
        "Using approximate path fallback; permalink, language, cascade, and mount rules "
        "may be wrong. Install/fix Hugo and verify the URL before publishing.",
        UserWarning,
        stacklevel=3,
    )
    return None


def fallback_page_url(file_path: Path, content_root: Path, base_url: str, metadata: dict) -> str:
    """Basic directory/bundle URL conventions, not an emulator for Hugo."""
    base = base_url.rstrip("/") + "/"
    explicit = metadata.get("url")
    if explicit:
        explicit = str(explicit)
        if urlsplit(explicit).scheme or explicit.startswith("//"):
            return urljoin(base, explicit)
        route = explicit.strip("/")
        if route and not Path(urlsplit(route).path).suffix:
            route += "/"
        return base + route
    try:
        relative = file_path.relative_to(content_root)
    except ValueError:
        relative = Path(file_path.name)
    parts = list(relative.parts)
    section = parts[-1] == "_index.md"
    if parts[-1] in ("index.md", "_index.md"):
        parts.pop()
    else:
        parts[-1] = Path(parts[-1]).stem
    if metadata.get("slug") and parts and not section:
        parts[-1] = str(metadata["slug"]).strip("/")
    route = "/".join(parts)
    return base + (route + "/" if route else "")
