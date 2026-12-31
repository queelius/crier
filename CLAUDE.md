# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

Crier cross-posts Markdown content (YAML or TOML front matter) to platform APIs and tracks every publication in a SQLite registry. Two front ends share one core: a Click CLI (`crier ...`) and an MCP server (`crier mcp`) that Claude Code drives through the companion crier plugin.

User-facing usage (every command, flag, config key, and API-key format) lives in README.md and `crier <command> --help`. This file covers the architecture and the invariants that no single file makes obvious.

## Development Commands

```bash
pip install -e ".[dev,mcp,nostr]"   # mcp is required: tests/test_mcp.py imports the server
pytest                              # full suite; live HTTP is blocked by a fixture
pytest tests/test_publishing.py::test_name -v
pytest -k reconcile -v
pytest --cov=crier --cov-report=term-missing
ruff check src/ tests/              # rule set pinned in pyproject [tool.ruff.lint]
pip wheel . --no-deps -w dist/      # Hatchling build; src/crier/SKILL.md is force-included
```

Python >= 3.10 (`tomli` backfills `tomllib` on 3.10). Ruff line length is 100. `ruff format` has never been applied repo-wide, so `ruff format --check` reports many files; it is not an enforced gate, and running it would reformat unrelated code. Commit messages follow `feat(scope): ...`, `fix(scope): ...`, `refactor(scope): ...`.

## Architecture

```
  cli.py (Click)          mcp_server.py (FastMCP: 20 tools, 3 resources)
          \                    /
       publishing.py: prepare -> execute -> record
        /             |                \
  platforms/      registry.py        rewrite.py + llm/
  (adapters)      (SQLite)           (manual and LLM rewrites)
```

Supporting modules: `audit.py` (typed content audit matrix and archive policy), `dispatch.py` (failure retry and scheduled execution), `campaign.py` (manifest-driven bulk publish), `reconcile.py` (live vs registry diff), `scheduler.py` (deferred publish storage and claims), `checker.py` (pre-publish validation: pure `check_article`, I/O `check_file`), `threading.py` (thread splitting and formatting), `feed.py` (RSS/Atom via feedgen), `converters/markdown.py` (front matter parsing; rewrites relative links to absolute using `site_base_url`), `publication_receipts.py` (recovery receipts), `config.py`, `hugo.py` (opt-in page addresses from `hugo list all`), `utils.py`. `cli.py` is a single ~5200-line file.

### Application workflows

- `audit.audit_content(files, platforms)` returns an `AuditReport` with typed file rows and missing `AuditItem` values; `exclude_archived` owns archive selection policy. These functions never write publication state. Audit items represent new publications; update actions are not produced.
- `dispatch.retry_publication(FailedPublication, dry_run=False)` checks timestamp-matching receipts before source existence. Its `RetryAttempt` retains the actual `PublishOutcome` or a validation error; dry-run distinguishes `would_record` and `would_retry` without writes. An optional typed `on_retry` callback announces validated work before a fresh remote call.
- `dispatch.dispatch_due_posts()` claims once and yields a `ScheduledPublication` after each terminal schedule update, retaining the original outcome and thread metadata. Iteration performs writes: exhaust it to complete the claimed batch. Use `scheduler.get_due_posts()` for previews. A remote success remains terminal `published` even if registry recording failed.
- Services do not import Click, format output, or choose exit codes. CLI selection, JSON field names, Rich rendering and manual/import prompts remain boundary responsibilities. Publishing core still owns every automated publication registry effect.

### Publishing core (`publishing.py`)

All automated API publishing runs through one pipeline with typed inputs (`PublishRequest`, `RewriteOptions`, `ThreadOptions`):

1. `prepare_request(request, source_article=None)` (or `preview_rewrite(request)`, for previews of work that runs later) resolves mode and API key, parses the source (or uses a supplied snapshot), applies a supplied rewrite or calls the LLM, and splits threads. It never publishes or records; problems come back on `PublishPlan.error`.
2. `execute_plan(plan)` sends exactly the prepared article or thread and converts adapter exceptions into a failed result.
3. `record_outcome(outcome)` owns every registry effect (success, thread, or failure row) and is a no-op on terminal states, so an outcome is recorded at most once.

`publish_and_record` prepares the request and delegates execution to `execute_or_recover`; CLI publish, audit publish and retry, scheduled dispatch, and ordinary campaigns all call it. MCP retains prepared plans in confirmation tokens and also executes through `execute_or_recover(plan)`, including prepared campaign cells. `prepare_publish`/`publish_one` are compatibility wrappers; `publish_one` executes WITHOUT recording and has no internal callers.

`PublishOutcome.state` is a `PublicationState` enum. Distinguish `remote_success` (the platform accepted the write) from `success` (remote write AND recording both succeeded). Do not convert outcomes into ad-hoc result classes, and do not record them again in a caller.

- **Recording failure after a remote success** writes a recovery receipt (`publication_receipts.py`, a JSON file under `.<db name>.recovery/` beside the registry DB; no credentials). `audit --retry` replays it to repair the registry without reposting. A corrupt receipt raises `UnreadableReceipt` (a `ValueError`) and blocks remote retry; a receipt older than a newer failure is ignored. MCP is fenced the same way: step 1 reports any receipt as `preview.unrecorded_publication`, and `execute_or_recover` records from it (`PublishOutcome.recovered`) instead of publishing again. MCP has no failure row to compare, so any receipt counts there. Campaign cells become `published_unrecorded` (skipped by later runs); schedules stay terminal `published` with the error attached.
- **`awaiting_confirmation`** (manual/import platforms) is not a successful write. Only the interactive CLI performs manual confirmation; automated callers report the required manual action.
- **Rewrite attribution precedence:** explicit author, then `llm:<model>` for an actual LLM rewrite, then the configured default for supplied rewrite text. A supplied rewrite over the platform limit, counting the link (`Platform.rewrite_length`), is rejected at preparation.

### Platforms (`platforms/`)

- `base.py` defines the abstract `Platform` (`publish`, `update`, `list_articles`, `get_article`; optional `delete`, `get_stats`, `publish_thread`), the result dataclasses, capability attributes (`is_short_form`, `max_content_length`, `appends_canonical_url`, `supports_delete`, `supports_stats`, `supports_threads`, `thread_max_posts`), and `retry_request()` (exponential backoff, `Retry-After`, retryable vs non-retryable status codes). HTTP adapters use `self.retry_request()`, never `requests.*` directly.
- Discovery: `_discover_package_platforms()` scans the package and `_discover_user_platforms()` loads `~/.config/crier/platforms/*.py` (user plugins override built-ins; broken plugins warn instead of crashing). Files starting with `_` are skipped, which is how shared bases stay unregistered. `PLATFORMS` maps name to class; there is no hardcoded registration list.
- `_fediverse.py`: `FediversePlatform` implements the Mastodon-compatible REST API; `mastodon.py` and `pleroma.py` are ~30-line subclasses. Akkoma or GoToSocial would be the same shape.
- `nostr.py`: Schnorr-signed kind-1 notes over websockets via the optional `[nostr]` extra (import deferred to publish/delete). No listing or update; delete is best-effort NIP-09. It does not use `retry_request`.
- `bluesky.py`: AT Protocol. `detect_facets` emits link and hashtag facets as non-overlapping UTF-8 byte ranges; `list_articles` paginates `getAuthorFeed` (100 per page cap) and skips reposts.
- Mode comes from the configured key, not the class: `get_platform_mode()` returns `api`, `manual` (`api_key: manual`, copy-paste), `import` (`api_key: import`, e.g. Medium), or `unconfigured`.

crier is API-only by design. A Playwright browser-automation base (Substack) was built and removed on 2026-06-21: Substack rejects automated note writes with HTTP 403, and the other candidates (X, Hacker News, Lobsters) are equally hardened or inappropriate for automated posting. The spec and plan remain in `docs/superpowers/` as a record; do not reintroduce browser automation without revisiting that finding.

### Registry (`registry.py`)

Global SQLite DB at `~/.config/crier/crier.db` (WAL mode, foreign keys on; tables `articles`, `publications`, `stats`, `schema_version`, and, once a 1.x registry was imported, `legacy_files` and `legacy_entries`). Articles are keyed by a title-derived slug (python-slugify) that stays stable if the title changes; `canonical_url` is optional, uniquely indexed metadata, so posts without one are still tracked. There are no content hashes. `get_or_create_slug()` runs wherever a publication is recorded; `update_article_metadata()` is the public metadata editor (do not import the private `_update_article_metadata`). Opening the default registry imports a crier 1.x `.crier/registry.yaml` found from the current directory upward or in `site_root` (`legacy_registry.py`). That file belongs to the user's project and is never written. `legacy_files` skips contents already read, and `legacy_entries` keeps removed posts from coming back. `migrate_yaml_to_sqlite()` is the older public function, which renames the file; crier itself no longer calls it.

An `Article` has two addresses. `identity` is the registry key, always the address that crier 2.1 computed for the file (`infer_canonical_url`, which must never change). `canonical_url` is the link for readers, which `infer_link` and `hugo_permalinks` may correct. Use `identity` for every decision about what was sent, archived or deleted, for the registry's `canonical_url` and in JSON output, and `canonical_url` for what goes to a platform. Mixing them up posts articles twice. `find_tracked_article(article, source_file)` finds an entry by identity, and only when the file or the entry has none, by the same full path and title. Pass resolved source paths to the recording functions; a stored relative path such as `index.md` is ambiguous. `typed_path` keeps the entry that 2.1 would have updated.

### Reconcile and campaigns

- `reconcile.py` diffs a platform's live listing against the registry into `in_both`, `untracked_live` (backfilled on `--apply`), `gone_from_platform`, and `unverified`. A registry row is only soft-deleted when the adapter's `list_articles_snapshot()` returns `ArticleListing(complete=True)`. The base implementation wraps `list_articles()` as incomplete and **no adapter currently overrides it**, so in practice `--apply` backfills but never deletes; unmatched rows are reported as `unverified`. A listing error, or an empty listing while the registry has rows, produces an error report rather than mass deletion. Raising `--limit` does not establish completeness.
- `campaign.py`: `plan_campaign` writes a YAML manifest of missing (post, platform) cells to `<site_root>/.crier/campaigns/<name>.yaml`; short-form cells carry an empty `rewrite` to fill in, so the manifest doubles as the rewrite cache. `run_campaign` publishes pending cells via `publish_and_record`, checks the registry per cell (an interrupted run never reposts), and supports `--max N` to drip a backlog over several runs.

### MCP server (`mcp_server.py`)

20 tools across registry queries, content search and check, actions (publish, delete, archive, campaign plan and run), and platform operations (remote list, doctor, stats), plus 3 resources (`crier://schema`, `crier://config` sanitized, `crier://platforms`). Tools return dicts (`{"error": ...}` on validation failure) and import their dependencies lazily so tool listing stays fast; keep top-level imports minimal.

### Config (`config.py`)

One global file, `~/.config/crier/config.yaml` (override the path with `CRIER_CONFIG`); there is no per-project config and no merge logic. Precedence: config file < environment (`CRIER_<PLATFORM>_API_KEY`, `CRIER_DB`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`) < CLI args. `site_root` locates the content project; `content_paths` resolve against `site_root` (never CWD), while the registry path is global. Profiles can reference other profiles. Schedules live in `<site_root>/.crier/schedule.yaml` and store absolute source paths (legacy relative paths resolve from `site_root`).

`drop_repeated_title` and `hugo_permalinks` are off by default because they change what gets posted; keep that rule for new settings. `hugo.py` runs only the `hugo` found on PATH, and only in the configured `site_root`.

New checks in `checker.py` must have severity `info`: `--strict` turns warnings into errors, so a new warning would block posts that passed before. `publish_notices(report)` picks the findings that are shown before posting.

## Non-Obvious Conventions

Violating these causes regressions that are not visible from any single file.

- **Token-as-source-of-truth for MCP destructive ops.** `crier_publish`, `crier_delete`, and `crier_campaign_run` are two-step: step 1 returns a preview plus a token (5-minute TTL); step 2 executes with every parameter read from the consumed token, ignoring caller args. This blocks a token-substitution bypass. A new step-1 parameter must go into the token `details` and be read back in step 2 (see `_create_token`/`_consume_token` and the `test_*_step2_token_overrides_caller_args` tests).
- **Confirmation binds prepared content.** Publish tokens retain their `PublishPlan`; step 2 must not re-read the source or re-prepare with changed configuration. Campaign tokens retain a `PreparedCampaign` and reject changed manifests before executing captured plans. Tokens are in-memory only and never serialize adapter credentials.
- **`crier_sql` is sandboxed** by `registry.query_readonly` on a separate `mode=ro` connection with `query_only` and a SQLite authorizer allowing only reads, SELECT, recursive CTEs, and functions other than extension loading. Do not use SQL prefix parsing or rollback as the security boundary; ATTACH is not rolled back.
- **Link rewriting uses syntax spans.** `converters/_links.py` uses Marko's CommonMark/GFM parser and the Tree-sitter HTML grammar, replacing only URL ranges. Marko normalizes newlines, so retain the offset mapping back to original input. Date/tag helpers reuse `parse_front_matter` for YAML/TOML parity.
- **Dual-key registry API.** Public registry functions whose key parameter is named `canonical_url` accept a slug or a canonical URL, dispatched by `_resolve_slug(conn, key)` (slug lookup first). Treat the key as opaque.
- **Failure rows live in `publications`** with `platform_id IS NULL`. A post that went out without an id is stored with an empty string. Rows from 2.0 may have neither id nor error although nothing was posted (an unconfirmed tweet), so `_repair_missing_ids()` counts only rows with a `url`. Queries for real publications must filter `WHERE platform_id IS NOT NULL AND deleted_at IS NULL`, or failed attempts count as successes.
- **UPSERT, never `INSERT OR REPLACE`,** in `record_publication`, `record_thread_publication`, `save_stats`, and `record_failure`. `INSERT OR REPLACE` cascade-deletes stats and silently resets unlisted columns; the UPSERTs explicitly reset `deleted_at`, `last_error`, `is_thread`, `thread_ids`, and `posted_content` so re-publishing resurrects a soft-deleted row cleanly. Locked in by `TestDeletionPreservesHistory`.
- **Rewrites go through `rewrite.apply_rewrite()`**, a `dataclasses.replace` that sets `body` and `is_rewrite=True`. Never rebuild an `Article(...)` by hand; it silently drops fields when `Article` grows.
- **Short-form is a class attribute.** `is_short_form_platform(name)` reads `PLATFORMS[name].is_short_form`; the `--long-form` filter and campaign rewrite cells derive from it. Never add a hardcoded platform set.
- **Derive behavior from structure.** Discovery, short-form detection, and modes all read capability attributes or config structure. Prefer that over parallel lookup tables or string parsing when extending crier.

## Adding a Platform

1. Create `platforms/<name>.py` subclassing `Platform`, or `FediversePlatform` for a Mastodon-compatible server (override only `name`, `description`, `max_content_length`, `default_instance`).
2. Set the capability attributes (`appends_canonical_url = True` if a rewrite gets the link appended, so automatic rewrites leave room for it) and implement `publish`, `update`, `list_articles`, `get_article`, plus any of `delete`, `get_stats`, `publish_thread`.
3. Use `self.retry_request()` for HTTP and return result objects.
4. Override `list_articles_snapshot()` to return `complete=True` only if the adapter genuinely exhausted pagination; that is what enables reconcile deletions for it.
5. Add the API-key format to README.md and update the expected count and name set in `tests/test_plugin_discovery.py`. No registration code is needed.

## Testing

- The autouse `prevent_live_http` fixture replaces `requests.sessions.Session.request` with a failure, so every remote call must be mocked. Platform tests patch `crier.platforms.base.requests.<method>` (the module `retry_request` calls through) and set `platform.max_retries = 0` when asserting on error responses.
- `recording_platform` registers an in-memory `test_platform` adapter (thread-capable) with its API-key env var, for driving the real publishing pipeline end to end.
- Anything touching the registry must isolate it: set `CRIER_DB` to a temp path, call `reset_connection()` (the module caches its connection), then `init_db()`. The `tmp_registry` fixture does this; `test_stats.py` and `test_threading.py` define local variants. `tmp_config` isolates the config file, `configured_platforms` provides devto, bluesky, manual-mode twitter, and profiles, and `mock_env_api_key` sets per-platform env keys.
- Nostr signing tests `importorskip("pynostr")`; the rest of `tests/test_nostr.py` runs without the extra.

## Related

The user-facing Claude Code integration (skill, `/crier` command, cross-poster and auditor agents, `.mcp.json`) lives in a separate repo at `~/github/alex-claude-plugins/crier/`. The in-repo `crier skill` command and `src/crier/SKILL.md` are deprecated in its favor.
