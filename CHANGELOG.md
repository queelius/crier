# Changelog

## 2.2.0 — 2026-12-31

Existing settings, commands and files keep working. The two new settings are off by default.

- Record every post that goes out, and recognize it later. Posts with an empty or blank `canonical_url`, an unquoted title such as `2026` or `2026-01-02`, a title without letters, or no id returned by the platform were posted but not recorded, or looked unpublished. Manual mode said "Recorded" for posts without a canonical URL but did not record them. Reported by mdouchin in issue #4.
- Recognize a published post by its file and title when its canonical URL has changed or was never set, so an audit or campaign does not post it again. A post that an earlier version stored without an id counts as published if its address was stored.
- Import the posts and archived articles in the `.crier/registry.yaml` of crier 1.x when crier runs in that project. Earlier 2.x versions ignored the file, so posts made with 1.x looked unpublished. The file is only read, never changed. What crier 2 has already recorded stays as it is, posts that 1.x adds later are imported too, and posts you unregister do not come back.
- Leave room for the canonical URL when an LLM writes a short-form post. A rewrite that filled the limit was rejected once the link was added. Contributed by Kévin THÉRAGE in PR #3.
- Say in every preview when a supplied rewrite is too long with its link: `publish --dry-run`, `--schedule`, `schedule run --dry-run`, `campaign run` and the MCP tools.
- Add `drop_repeated_title`, which removes a first heading that repeats the title from posts to long-form platforms.
- Add `hugo_permalinks`, which asks an installed Hugo for page addresses, so `[permalinks]`, languages and other URL settings are respected.
- Before posting, warn about relative links that will not work because `site_base_url` is not set, and about repeated titles. Each notice names the setting that helps.
- Use an absolute `url` in the front matter as the page address when it is on your own site. It was appended to `site_base_url`, as in `https://example.com/https://example.com/post/`. For links to other sites, use the file's path.
- Print titles, addresses and error messages as they are when publishing, auditing, scheduling, running campaigns or deleting. An error message with text such as `[/x]` stopped the command, and in `schedule run` it left the remaining due posts waiting. A title such as `[draft] My post` lost its brackets.
- Find tracked posts by relative path in `status`, `stats` and `delete`, and allow `delete`, `stats`, `archive` and `unregister` for tracked posts without a canonical URL.
- Read UTF-8 files with a byte order mark, and read UTF-8 on Windows. Name page bundles by their folder in feeds.

Validation: 1,567 tests passed on Python 3.10, and 1,563 on Python 3.14 with 4 skipped because the Nostr extra does not install there. The unmodified 2.1.1 test suite passed on both. Registries created by 1.0.0, 2.0.2 and 2.1.1 opened without losing rows. Lint and distribution builds passed.

## 2.1.1 — 2026-10-25

- Restrict MCP SQL queries through a separate read-only SQLite connection and an authorizer that blocks writes, attachments, extension loading, and connection changes.
- Recover existing remote publications from receipts across publishing entry points instead of reposting after a registry failure. Corrupt receipts block publication.
- Bind MCP confirmation to prepared articles and campaign posts. Changed campaign manifests require a new preview.
- Exclude failure-only records from publication listings and reconciliation.
- Honor Hugo `slug` and `url` front matter when inferring canonical URLs and resolve bundle assets against the page URL.
- Resolve relative links even with explicit canonical URLs. Rewrite parsed Markdown destinations, reference definitions, and HTML attributes while preserving code examples and surrounding source formatting.
- Share YAML/TOML metadata parsing for date and tag filters, and offer all discovered platform adapters in setup.
- Add Marko, Tree-sitter, and the Tree-sitter HTML grammar as runtime dependencies. Python 3.10 and newer remain supported.

Validation: 1,490 tests passed with 83% line coverage; lint and distribution builds passed. Python 3.10 was checked with the minimum parser dependency versions. Independent code review was completed, and its HTML URL whitespace finding was corrected.
