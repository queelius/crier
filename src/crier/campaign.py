"""Manifest-driven bulk publishing campaigns.

A campaign is a reviewable YAML manifest of (post x platform) cells to publish.
`plan_campaign` generates the manifest from a content scan plus the registry
(only cells not already published). Short-form platform cells carry an empty
`rewrite` field for an agent or human to fill in before running.
`run_campaign` executes each pending cell through `publish_and_record`, records the
result, and writes status back into the manifest, so a crashed or partial run
resumes by skipping cells already marked published.

The manifest lives at `<site_root>/.crier/campaigns/<name>.yaml`. Cells are
keyed by canonical_url (stable). Dry-run by default; apply=True publishes.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING

import yaml

from .config import (
    get_api_key,
    get_platform_mode,
    get_site_root,
    is_short_form_platform,
)
from .converters import parse_markdown_file
from .platforms import PLATFORMS
from .registry import find_tracked_article, is_published
from .utils import find_content_files

if TYPE_CHECKING:
    from .publishing import PublishPlan


# --- manifest location and IO ----------------------------------------------


def campaigns_dir() -> Path:
    """Directory holding campaign manifests: <site_root>/.crier/campaigns."""
    root = get_site_root() or Path.cwd()
    return root / ".crier" / "campaigns"


def campaign_path(name: str) -> Path:
    return campaigns_dir() / f"{name}.yaml"


def save_manifest(name: str, manifest: dict) -> Path:
    path = campaign_path(name)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump(manifest, sort_keys=False), encoding="utf-8")
    return path


def load_manifest(name: str) -> dict | None:
    path = campaign_path(name)
    if not path.exists():
        return None
    return yaml.safe_load(path.read_text(encoding="utf-8"))


# --- planning ---------------------------------------------------------------


def _default_api_platforms() -> list[str]:
    return [
        name
        for name in sorted(PLATFORMS)
        if get_api_key(name) and get_platform_mode(name) == "api"
    ]


def build_plan(name: str, files: list, platforms: list[str]) -> dict:
    """Build a manifest dict: one targets cell per (post, missing-platform).

    A post is included only if it has a canonical_url and at least one platform
    it is not already published to. Short-form platform cells get an empty
    `rewrite` field; long-form cells do not.
    """
    posts = []
    for f in files:
        try:
            article = parse_markdown_file(str(f))
        except Exception:
            continue
        if not article.canonical_url:
            continue
        tracked = find_tracked_article(article, f)
        targets: dict[str, dict] = {}
        for platform in platforms:
            if is_published(article.canonical_url, platform) or (
                tracked is not None and is_published(tracked, platform)
            ):
                continue
            cell: dict = {"status": "pending"}
            if is_short_form_platform(platform):
                cell["rewrite"] = ""
            targets[platform] = cell
        if targets:
            posts.append(
                {
                    "canonical_url": article.canonical_url,
                    "file": str(f),
                    "title": article.title,
                    "targets": targets,
                }
            )
    return {
        "campaign": name,
        "created": datetime.now(timezone.utc).isoformat(),
        "platforms": list(platforms),
        "posts": posts,
    }


def plan_campaign(
    name: str,
    *,
    path: str | None = None,
    platforms: list[str] | None = None,
    write: bool = True,
) -> dict:
    """Generate (and by default write) a campaign manifest."""
    files = find_content_files(path)
    platforms = platforms or _default_api_platforms()
    manifest = build_plan(name, files, platforms)
    if write:
        save_manifest(name, manifest)
    return manifest


# --- running ----------------------------------------------------------------


@dataclass
class CampaignRunSummary:
    """Outcome counts for a campaign run."""

    name: str
    published: int = 0
    failed: int = 0
    skipped: int = 0          # already published (resume)
    needs_rewrite: int = 0    # short-form cell with empty rewrite
    pending: int = 0          # dry-run: cells that would publish
    applied: bool = False
    error: str | None = None
    problems: list[str] = field(default_factory=list)  # dry-run: rewrites that would fail


@dataclass(frozen=True)
class PreparedCampaign:
    """A reviewed manifest and its prepared publications, retained only in memory."""

    name: str
    manifest: dict
    plans: dict[tuple[int, str], PublishPlan]


def prepare_campaign(name: str) -> PreparedCampaign | None:
    """Capture content/configuration once for MCP preview and confirmation."""
    from .publishing import PublishRequest, RewriteOptions, prepare_request

    manifest = load_manifest(name)
    if manifest is None:
        return None
    plans = {}
    for index, post in enumerate(manifest.get("posts", [])):
        for platform, cell in post.get("targets", {}).items():
            if cell.get("status") in ("published", "published_unrecorded"):
                continue
            plans[index, platform] = prepare_request(PublishRequest(
                Path(post["file"]), platform,
                rewrite=RewriteOptions(content=cell.get("rewrite") or None),
            ))
    return PreparedCampaign(name, manifest, plans)


def _tracked_file(file: str) -> str | None:
    """Find the entry of the post as it would be sent now.

    A manifest from an earlier version may have another address for the same page.
    """
    try:
        article = parse_markdown_file(file)
    except Exception:  # noqa: BLE001 — publishing it will report the problem
        return None
    return find_tracked_article(article, file)


def run_campaign(
    name: str, *, apply: bool = False, max_cells: int | None = None,
    prepared: PreparedCampaign | None = None,
) -> CampaignRunSummary:
    """Execute (or preview) a campaign's pending cells.

    Resumable and idempotent: cells already marked `published` are skipped.
    Short-form cells with an empty `rewrite` become `needs_rewrite` and are not
    published. Dry-run (apply=False) makes no publishes and no manifest writes.
    The shared publishing service owns registry recording.

    ``max_cells`` caps how many cells are actually published in this run (only
    real publish attempts count, not skips or needs_rewrite). This is the drip
    primitive: a daily ``--max N`` run ships at most N posts and leaves the rest
    for the next run, so a large backlog rolls out gradually instead of
    flooding feeds. ``None`` means no cap.
    """
    if prepared is not None:
        if name != prepared.name or (apply and load_manifest(name) != prepared.manifest):
            return CampaignRunSummary(
                name=name, error="Campaign changed since preview. Request a new confirmation.",
            )
        manifest = deepcopy(prepared.manifest)
    else:
        manifest = load_manifest(name)
    if manifest is None:
        return CampaignRunSummary(name=name, error=f"Campaign not found: {name}")

    from .publication_receipts import UnreadableReceipt
    from .publishing import (
        PublishRequest,
        RewriteOptions,
        execute_or_recover,
        preview_problem,
        preview_rewrite,
        publish_and_record,
    )

    summary = CampaignRunSummary(name=name, applied=apply)
    attempted = 0  # real publish attempts this run (for max_cells)

    for index, post in enumerate(manifest.get("posts", [])):
        canonical = post.get("canonical_url")
        file = post.get("file")
        tracked = _tracked_file(file) if file else None
        for platform, cell in post.get("targets", {}).items():
            if apply and max_cells is not None and attempted >= max_cells:
                save_manifest(name, manifest)
                return summary
            if cell.get("status") in ("published", "published_unrecorded"):
                summary.skipped += 1
                continue

            # Resume/idempotency against the REGISTRY, not just the manifest.
            # record_publication runs per-cell during a run, so the registry is
            # the live source of truth: a cell already published (by a prior
            # interrupted run, by an out-of-band publish, or by another tool)
            # is skipped here even if the manifest still says pending. This is
            # what makes a run crash-resumable and duplicate-safe.
            if (canonical and is_published(canonical, platform)) or (
                tracked is not None and is_published(tracked, platform)
            ):
                summary.skipped += 1
                if apply:
                    cell["status"] = "published"
                continue

            rewrite = cell.get("rewrite")
            if is_short_form_platform(platform) and not rewrite:
                cell["status"] = "needs_rewrite"
                summary.needs_rewrite += 1
                continue

            if not apply:
                summary.pending += 1
                if rewrite and file:
                    problem = (
                        preview_problem(prepared.plans[index, platform])
                        if prepared is not None
                        else preview_rewrite(PublishRequest(
                            Path(file), platform, rewrite=RewriteOptions(content=rewrite)))
                    )
                    if problem:
                        title = post.get("title") or file
                        summary.problems.append(f"{title} → {platform}: {problem}")
                continue

            if prepared is not None:
                try:
                    outcome = execute_or_recover(prepared.plans[index, platform])
                except UnreadableReceipt as exc:
                    cell["status"] = "failed"
                    cell["error"] = f"Cannot read recovery receipt: {exc}"
                    summary.failed += 1
                    attempted += 1
                    continue
            else:
                outcome = publish_and_record(PublishRequest(
                    Path(file), platform, rewrite=RewriteOptions(content=rewrite or None)))
            attempted += 1
            if outcome.success:
                cell["status"] = "published"
                cell["url"] = outcome.url
                cell.pop("error", None)
                summary.published += 1
            else:
                cell["status"] = "published_unrecorded" if outcome.remote_success else "failed"
                cell["error"] = outcome.error
                if outcome.remote_success:
                    cell["url"] = outcome.url
                    cell["article_id"] = outcome.article_id
                summary.failed += 1

    if apply:
        save_manifest(name, manifest)

    return summary
