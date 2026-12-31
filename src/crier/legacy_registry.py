"""Read the registry that crier 1.x keeps in a project, ``.crier/registry.yaml``.

crier 2 has its own database, so without this file every post made with 1.x looks
unpublished and could be sent again. The file belongs to the project: it may be in
Git or still in use by 1.x, so it is only ever read. The database remembers what was
taken from it.
"""

import hashlib
import json
import logging
import os
import sqlite3
from dataclasses import dataclass
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any

import yaml

logger = logging.getLogger(__name__)


# Created with the first import, so other databases stay as they are.
_TABLES = (
    "CREATE TABLE IF NOT EXISTS legacy_files (sha256 TEXT PRIMARY KEY)",
    "CREATE TABLE IF NOT EXISTS legacy_entries ("
    "canonical_url TEXT NOT NULL, platform TEXT NOT NULL, "
    "PRIMARY KEY (canonical_url, platform))",
)


@dataclass(frozen=True)
class LegacyPublication:
    platform: str
    platform_id: str  # empty when the platform returned no id
    url: str | None
    published_at: str
    deleted_at: str | None
    rewritten: bool
    rewrite_author: str | None
    posted_content: str | None
    thread_ids: tuple[str, ...]
    thread_urls: tuple[str, ...]


@dataclass(frozen=True)
class LegacyArticle:
    canonical_url: str
    title: str
    source_file: str | None
    section: str | None
    archived_at: str | None
    publications: tuple[LegacyPublication, ...]


def import_legacy_registries(conn: sqlite3.Connection) -> None:
    """Take over what crier 1.x recorded for this project and crier 2 has not seen yet.

    Whatever goes wrong here, the command that opened the registry goes on.
    """
    try:
        paths = _find_files()
    except Exception as error:  # noqa: BLE001
        logger.debug("Could not look for a crier 1.x registry: %s", error)
        return
    for path in paths:
        try:
            imported = _import(conn, path.read_bytes())
        except Exception as error:  # noqa: BLE001
            logger.warning(
                "Could not import the crier 1.x registry %s, "
                "so posts recorded only there look unpublished: %s", path, error,
            )
            continue
        if imported:
            logger.warning("Imported %d post(s) from the crier 1.x registry %s.", imported, path)


def parse_legacy_registry(content: bytes) -> list[LegacyArticle]:
    """Parse the whole file, or raise ``ValueError`` or ``yaml.YAMLError``.

    Only entries that matter for later posting are returned: posts and archived
    articles. An entry needs an id or an address to count as a post. Without either
    it is a failed attempt, or a manual post that nobody confirmed.
    """
    now = datetime.now(timezone.utc).isoformat()
    articles = []
    for address, article in _mapping(_mapping(yaml.safe_load(content)).get("articles")).items():
        canonical_url, article = _text(address), _mapping(article)
        publications = tuple(
            LegacyPublication(
                platform=str(_text(name)),
                platform_id=_text(entry.get("id")) or "",
                url=_text(entry.get("url")),
                published_at=_text(entry.get("published_at")) or now,
                deleted_at=_text(entry.get("deleted_at")),
                rewritten=bool(entry.get("rewritten")),
                rewrite_author=_text(entry.get("rewrite_author")),
                posted_content=_text(entry.get("posted_content")),
                thread_ids=_texts(entry.get("thread_ids")),
                thread_urls=_texts(entry.get("thread_urls")),
            )
            for name, entry in (
                (name, _mapping(entry))
                for name, entry in _mapping(article.get("platforms")).items()
            )
            if _text(entry.get("id")) or _text(entry.get("url"))
        )
        archived_at = (_text(article.get("archived_at")) or now) if article.get("archived") else None
        if canonical_url and (publications or archived_at):
            articles.append(LegacyArticle(
                canonical_url=canonical_url,
                title=_text(article.get("title")) or canonical_url,
                source_file=_text(article.get("source_file")),
                section=_text(article.get("section")),
                archived_at=archived_at,
                publications=publications,
            ))
    return articles


def _find_files() -> list[Path]:
    """Find the nearest file from the current directory upward, like 1.x, and at site_root."""
    from .config import get_site_root

    here = Path.cwd()
    upward = (place / ".crier" / "registry.yaml" for place in (here, *here.parents))
    # os.path.isfile is False for a folder that may not be entered; Path.is_file can raise.
    found = [path for path in upward if os.path.isfile(path)][:1]
    if site_root := get_site_root():
        path = site_root / ".crier" / "registry.yaml"
        if path not in found and os.path.isfile(path):
            found.append(path)
    return found


def _import(conn: sqlite3.Connection, content: bytes) -> int:
    """Import new entries in one transaction and return the number of posts added.

    What the database already has stays as it is. Every entry is remembered, so one
    that is removed from the database later does not come back.
    """
    from .registry import _ensure_unique_slug, make_slug

    digest = hashlib.sha256(content).hexdigest()
    if _is_imported(conn, digest):
        return 0
    articles = parse_legacy_registry(content)

    added = 0
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        for table in _TABLES:
            conn.execute(table)
        for article in articles:
            seen = {row["platform"] for row in conn.execute(
                "SELECT platform FROM legacy_entries WHERE canonical_url = ?",
                (article.canonical_url,),
            )}
            new = [p for p in article.publications if p.platform not in seen]
            if seen and not new:
                continue
            row = conn.execute(
                "SELECT slug FROM articles WHERE canonical_url = ?", (article.canonical_url,)
            ).fetchone()
            if row:
                slug = row["slug"]
            else:
                slug = _ensure_unique_slug(conn, make_slug(article.title) or "untitled")
                conn.execute(
                    "INSERT INTO articles "
                    "(slug, title, canonical_url, source_file, section, archived_at) "
                    "VALUES (?, ?, ?, ?, ?, ?)",
                    (slug, article.title, article.canonical_url, article.source_file,
                     article.section, article.archived_at),
                )
            added += sum(_add_publication(conn, slug, publication) for publication in new)
            conn.executemany(
                "INSERT OR IGNORE INTO legacy_entries (canonical_url, platform) VALUES (?, ?)",
                # The empty name stands for the article itself.
                [(article.canonical_url, name) for name in ("", *(p.platform for p in new))],
            )
        conn.execute("INSERT OR IGNORE INTO legacy_files (sha256) VALUES (?)", (digest,))
    return added


def _is_imported(conn: sqlite3.Connection, digest: str) -> bool:
    has_table = conn.execute("SELECT 1 FROM sqlite_master WHERE name = 'legacy_files'").fetchone()
    return bool(has_table) and conn.execute(
        "SELECT 1 FROM legacy_files WHERE sha256 = ?", (digest,)
    ).fetchone() is not None


def _add_publication(conn: sqlite3.Connection, slug: str, post: LegacyPublication) -> int:
    """Add a post unless the database has one. A failed attempt to repeat it is no post."""
    return conn.execute(
        "INSERT INTO publications "
        "(slug, platform, platform_id, url, published_at, deleted_at, rewritten, "
        "rewrite_author, posted_content, is_thread, thread_ids, thread_urls) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(slug, platform) DO UPDATE SET "
        "platform_id = excluded.platform_id, url = excluded.url, "
        "published_at = excluded.published_at, deleted_at = excluded.deleted_at, "
        "rewritten = excluded.rewritten, rewrite_author = excluded.rewrite_author, "
        "posted_content = excluded.posted_content, is_thread = excluded.is_thread, "
        "thread_ids = excluded.thread_ids, thread_urls = excluded.thread_urls, "
        "last_error = NULL, last_error_at = NULL "
        "WHERE publications.platform_id IS NULL AND publications.deleted_at IS NULL",
        (
            slug, post.platform, post.platform_id, post.url, post.published_at, post.deleted_at,
            post.rewritten, post.rewrite_author, post.posted_content, bool(post.thread_ids),
            json.dumps(post.thread_ids) if post.thread_ids else None,
            json.dumps(post.thread_urls) if post.thread_urls else None,
        ),
    ).rowcount


def _mapping(value: Any) -> dict[Any, Any]:
    if value is None:
        return {}
    if not isinstance(value, dict):
        raise ValueError(f"expected a mapping, found {type(value).__name__}")
    return value


def _text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, date):  # an unquoted timestamp; datetime is a date
        return value.isoformat()
    if not isinstance(value, (str, int, float)):
        raise ValueError(f"expected text, found {type(value).__name__}")
    return str(value)


def _texts(value: Any) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ValueError(f"expected a list, found {type(value).__name__}")
    return tuple(text for item in value if (text := _text(item)))
