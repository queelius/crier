"""Page addresses from Hugo itself, for sites that set ``hugo_permalinks: true``.

Crier's own inference reads only the path, ``slug`` and ``url``. Hugo also applies
``[permalinks]`` patterns, languages, letter case and section slugs, so the only
reliable source is Hugo. ``hugo list all`` prints one line per page.
"""

from __future__ import annotations

import csv
import io
import logging
import os
import shutil
import subprocess
import time
from dataclasses import dataclass, field
from pathlib import Path

logger = logging.getLogger(__name__)

# Bulk commands parse every file several times; a long-lived MCP server must
# still notice edits. A listing is reused briefly, and never for a page that
# changed after it was read.
_REUSE_SECONDS = 60
_TIMEOUT_SECONDS = 60


@dataclass(frozen=True)
class _Listing:
    read_at: float
    urls: dict[Path, set[str]] = field(default_factory=dict)
    error: str | None = None

    def is_current(self, page: Path) -> bool:
        now = time.time()
        if now - self.read_at > _REUSE_SECONDS:
            return False
        try:
            changed = page.stat().st_mtime
        except OSError:
            return True
        # A modification time in the future says nothing about this listing.
        return not self.read_at <= changed <= now


_listings: dict[tuple[Path, str], _Listing] = {}


def _hugo_command() -> str | None:
    """Absolute path of the installed Hugo.

    A bare name could run a program from the current directory, on Windows or
    with ``.`` on PATH.
    """
    found = shutil.which("hugo")
    return found if found and os.path.isabs(found) else None


def _read_listing(site_root: Path, base_url: str) -> _Listing:
    read_at = time.time()
    command = _hugo_command()
    if command is None:
        return _Listing(read_at, error="hugo is not installed")
    try:
        result = subprocess.run(
            [command, "list", "all", "--source", str(site_root), "--noBuildLock"],
            capture_output=True,
            encoding="utf-8",
            check=True,
            timeout=_TIMEOUT_SECONDS,
            env={**os.environ, "HUGO_BASEURL": base_url.rstrip("/") + "/"},
        )
        rows = csv.DictReader(io.StringIO(result.stdout))
        if not {"path", "permalink"}.issubset(rows.fieldnames or ()):
            raise ValueError("unexpected output from hugo list all")
        urls: dict[Path, set[str]] = {}
        for row in rows:
            if row["path"] and row["permalink"]:
                urls.setdefault((site_root / row["path"]).resolve(), set()).add(row["permalink"])
        return _Listing(read_at, urls)
    except subprocess.CalledProcessError as error:
        lines = (error.stderr or "").strip().splitlines()
        return _Listing(read_at, error=lines[-1] if lines else str(error))
    except (OSError, subprocess.SubprocessError, ValueError, csv.Error) as error:
        return _Listing(read_at, error=str(error))


def find_page_url(page: Path, site_root: Path, base_url: str) -> tuple[str | None, str | None]:
    """Return ``(url, None)``, or ``(None, reason)`` when Hugo gives no single address."""
    page, site_root = page.resolve(), site_root.resolve()
    key = (site_root, base_url)
    listing = _listings.get(key)
    if listing is None or not listing.is_current(page):
        listing = _listings[key] = _read_listing(site_root, base_url)
        if listing.error:
            logger.warning(
                "hugo_permalinks: %s. Posts have no address until this is fixed.", listing.error
            )
    if listing.error:
        return None, listing.error
    urls = listing.urls.get(page, set())
    if len(urls) != 1:
        return None, f"Hugo lists {len(urls)} addresses for this page"
    return next(iter(urls)), None
