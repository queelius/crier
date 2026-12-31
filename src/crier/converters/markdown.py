"""Markdown parsing utilities."""

import locale
import logging
import re
from collections.abc import Callable
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml

from ..platforms.base import Article
from ..config import (
    get_content_paths,
    get_project_root,
    get_site_base_url,
    get_site_root,
    infer_canonical_url,
    infer_link,
    is_hugo_permalinks_enabled,
)
from ._links import resolve_relative_links as resolve_relative_links

logger = logging.getLogger(__name__)


def parse_front_matter(content: str) -> tuple[dict[str, Any], str]:
    """Parse front matter from markdown content (YAML or TOML).

    Supports:
        - YAML front matter between ``---`` markers
        - TOML front matter between ``+++`` markers

    Returns:
        Tuple of (front_matter_dict, body_content)
    """
    # Match YAML front matter between --- markers
    yaml_pattern = r'^---\s*\n(.*?)\n---\s*\n(.*)$'
    match = re.match(yaml_pattern, content, re.DOTALL)

    if match:
        front_matter_str = match.group(1)
        body = match.group(2).strip()

        try:
            front_matter = yaml.safe_load(front_matter_str) or {}
        except yaml.YAMLError:
            front_matter = {}

        return front_matter, body

    # Match TOML front matter between +++ markers
    toml_pattern = r'^\+\+\+\s*\n(.*?)\n\+\+\+\s*\n(.*)$'
    match = re.match(toml_pattern, content, re.DOTALL)

    if match:
        front_matter_str = match.group(1)
        body = match.group(2).strip()

        try:
            front_matter = _parse_toml(front_matter_str)
        except Exception:
            front_matter = {}

        return front_matter, body

    # No front matter found
    return {}, content.strip()


def read_source(path: str | Path) -> str:
    """Read a content file as UTF-8, with or without a byte order mark."""
    return _read(path)[0]


def _read(path: str | Path) -> tuple[str, str]:
    """Return a file's text, and the text as crier 2.1 saw it.

    2.1 used the system's encoding and kept a byte order mark, which hid the front
    matter. Files that are not UTF-8 still open where the system's encoding reads them.
    """
    try:
        text = Path(path).read_text(encoding="utf-8")
    except UnicodeDecodeError:
        text = Path(path).read_text()
        return text, text
    seen_by_2_1 = text.encode().decode(locale.getpreferredencoding(False), "replace")
    return text.removeprefix("\ufeff"), seen_by_2_1


def _as_text(value: Any) -> str | None:
    """YAML reads an unquoted ``title: 1984`` or ``2026-01-02`` as a number or date.

    A value that counts as false, such as ``no``, ``0`` or ``[]``, is no text.
    """
    if value is None:
        return None
    return str(value) if value else ""


def hugo_page_url(path: Path, base_url: str | None) -> tuple[str | None, str | None]:
    """The page's address from Hugo, or the reason there is none; both None if not asked."""
    if not is_hugo_permalinks_enabled():
        return None, None
    site_root = get_site_root()
    if not base_url or site_root is None:
        return None, "site_root and site_base_url must both be set"
    if not path.resolve().is_relative_to(site_root.resolve()):
        return None, None
    from ..hugo import find_page_url

    return find_page_url(path, site_root, base_url)


@lru_cache(maxsize=None)
def _warn_about_guess(page: Path, reason: str, link: str | None) -> None:
    """Say once for each page that its link may be wrong."""
    logger.warning(
        "%s: Hugo gave no address for this page (%s). Its link is guessed from the file: %s",
        page, reason, link or "none",
    )


def _find_content_root(path: Path) -> Path | None:
    """Find the configured content path that holds this file.

    Relative content paths count from the project root, not the current directory.
    """
    for content_path in get_content_paths() or ():
        root = (get_project_root() / content_path).resolve()
        if path.resolve().is_relative_to(root):
            return root
    return None


def _parse_toml(toml_str: str) -> dict[str, Any]:
    """Parse TOML consistently on every supported Python version."""
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib
    return tomllib.loads(toml_str)


def parse_markdown_file(
    path: str | Path,
    content_root: str | Path | None = None,
    base_url: str | None = None,
) -> Article:
    """Parse a markdown file into an Article.

    Extracts front matter and body content. If canonical_url is not in front matter
    and site_base_url is configured, infers it from the file path using Hugo conventions,
    or asks Hugo itself when hugo_permalinks is on. The article's identity, by which the
    registry knows it, depends on neither Hugo nor corrections of the link.

    Args:
        path: Path to the markdown file
        content_root: Root of content directory for URL inference (optional)
        base_url: Site base URL for URL inference (optional, uses config if not provided)
    """
    path = Path(path)
    content, seen_by_2_1 = _read(path)

    front_matter, body = parse_front_matter(content)

    # Extract common fields from front matter
    title = _as_text(front_matter.get("title", path.stem))
    description = _as_text(front_matter.get("description"))
    raw_tags = front_matter.get("tags", [])
    published = front_matter.get("published", True)
    cover_image = front_matter.get("cover_image") or front_matter.get("image")

    if base_url is None:
        base_url = get_site_base_url()
    if content_root is not None:
        content_root = Path(content_root)

    def inferred(infer: Callable[..., str], values: dict[str, Any]) -> str | None:
        root = content_root or _find_content_root(path)
        if not base_url or not root:
            return None
        # Keep the section in the URL: content/post/slug/ -> /post/slug/
        return infer(path, root if root.name == "content" else root.parent, base_url, values)

    # The registry knows the page by the address that crier 2.1 gave it.
    if seen_by_2_1 == content:
        values_in_2_1 = front_matter
    else:
        values_in_2_1, _ = parse_front_matter(seen_by_2_1)
    identity = values_in_2_1.get("canonical_url") or inferred(infer_canonical_url, values_in_2_1)

    # Readers get the page's real address.
    link = front_matter.get("canonical_url")
    if not link or not str(link).strip():
        link, hugo_problem = hugo_page_url(path, base_url)
        link = link or inferred(infer_link, front_matter)
        if hugo_problem:
            _warn_about_guess(path, hugo_problem, link)

    # Handle tags as list or comma-separated string
    if isinstance(raw_tags, list):
        tags = [str(tag) for tag in raw_tags if tag is not None]
    elif isinstance(raw_tags, str):
        # Split comma-separated tags and strip whitespace
        tags = [t.strip() for t in raw_tags.split(",") if t.strip()]
    else:
        tags = []

    # Resolve relative links to absolute URLs using site_base_url
    # This ensures links work correctly when cross-posted to other platforms
    if base_url:
        body = resolve_relative_links(body, base_url, page_url=link)

    return Article(
        title=title,
        body=body,
        description=description,
        tags=tags,
        canonical_url=link,
        published=published,
        cover_image=cover_image,
        identity=str(identity) if identity else None,
    )
