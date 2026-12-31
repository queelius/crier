"""Markdown parsing utilities."""

import re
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
    is_hugo_permalinks_enabled,
)
from ._links import resolve_relative_links as resolve_relative_links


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
    """Read a content file as UTF-8, with or without a byte order mark.

    Files in another encoding still open where the system's own encoding reads them.
    """
    try:
        return Path(path).read_text(encoding="utf-8-sig")
    except UnicodeDecodeError:
        return Path(path).read_text()


def _as_text(value: Any) -> str | None:
    """YAML reads an unquoted ``title: 1984`` or ``2026-01-02`` as a number or date."""
    return None if value is None else str(value)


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
    and site_base_url is configured, asks Hugo for the page's address when
    hugo_permalinks is on, and otherwise infers it from the file path using Hugo
    conventions.

    Args:
        path: Path to the markdown file
        content_root: Root of content directory for URL inference (optional)
        base_url: Site base URL for URL inference (optional, uses config if not provided)
    """
    path = Path(path)
    content = read_source(path)

    front_matter, body = parse_front_matter(content)

    # Extract common fields from front matter
    title = _as_text(front_matter.get("title", path.stem))
    description = _as_text(front_matter.get("description"))
    raw_tags = front_matter.get("tags", [])
    canonical_url = front_matter.get("canonical_url")
    if isinstance(canonical_url, str) and not canonical_url.strip():
        canonical_url = None
    published = front_matter.get("published", True)
    cover_image = front_matter.get("cover_image") or front_matter.get("image")

    if base_url is None:
        base_url = get_site_base_url()
    if content_root is not None:
        content_root = Path(content_root)

    if not canonical_url:
        canonical_url, _ = hugo_page_url(path, base_url)

    # Infer canonical_url if not present and we have config
    if not canonical_url:
        # Get content_root from config if not provided
        if content_root is None:
            content_paths = get_content_paths()
            if content_paths:
                project_root = get_project_root()
                # Try each content path to find one that contains this file.
                # Resolve relative content paths against project_root so we
                # don't depend on the caller's current working directory.
                for cp in content_paths:
                    cp_path = Path(cp)
                    if not cp_path.is_absolute():
                        cp_path = project_root / cp_path
                    cp_path = cp_path.resolve()
                    try:
                        path.resolve().relative_to(cp_path)
                        content_root = cp_path
                        break
                    except ValueError:
                        continue

        # Infer URL if we have both base_url and content_root.
        # Use the parent of content_root so the section name (e.g., "post")
        # is preserved in the URL: content/post/slug/ -> /post/slug/
        if base_url and content_root:
            inference_root = content_root.parent if content_root.name != "content" else content_root
            canonical_url = infer_canonical_url(path, inference_root, base_url, front_matter)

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
        body = resolve_relative_links(body, base_url, page_url=canonical_url)

    return Article(
        title=title,
        body=body,
        description=description,
        tags=tags,
        canonical_url=canonical_url,
        published=published,
        cover_image=cover_image,
    )
