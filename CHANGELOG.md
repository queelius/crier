# Changelog

## 2.2.0 — 2026-12-31

Existing settings, commands and files keep working. The two new settings are off by default.

After upgrading, run `crier audit` without `--publish` first. It shows what an audit would post. If you skipped 2.1, look for posts that have `slug` or `url` in the front matter: 2.0 ignored both and stored another address, so they are listed as missing, as they are in 2.1.

- Record every post that goes out, and recognize it later. Posts with an empty or blank `canonical_url`, an unquoted title such as `2026` or `2026-01-02`, a title without letters, or no id returned by the platform were posted but not recorded, or looked unpublished. Manual mode said "Recorded" for posts without a canonical URL but did not record them. Reported by mdouchin in issue #4.
- Recognize a published post that was recorded without a canonical URL by its file and title. When both addresses are known, the address alone decides, as before: a post whose `canonical_url` you change counts as a new post. A post that an earlier version stored without an id counts as published if its address was stored.
- Import the posts and archived articles in the `.crier/registry.yaml` of crier 1.x when crier runs in that project. Earlier 2.x versions ignored the file, so posts made with 1.x looked unpublished. The file is only read, never changed. What crier 2 has already recorded stays as it is, and posts that 1.x adds later are imported too. A post you unregister after the import stays removed. One you unregistered before upgrading comes back if the 1.x file still lists it.
- Leave room for the canonical URL when an LLM writes a short-form post. A rewrite that filled the limit was rejected once the link was added. Contributed by Kévin THÉRAGE in PR #3.
- Say in every preview when a supplied rewrite is too long with its link: `publish --dry-run`, `--schedule`, `schedule run --dry-run`, `campaign run` and the MCP tools. When publishing, the platform decides, as before.
- Add `drop_repeated_title`, which removes a first heading that repeats the title from posts to long-form platforms.
- Add `hugo_permalinks`, which asks an installed Hugo for page addresses, so `[permalinks]`, languages and other URL settings are respected. When Hugo gives no address for a page, the page has none, and audits skip it.
- Before posting, warn about relative links that will not work because `site_base_url` is not set, and about repeated titles. Each notice names the setting that helps.
- Correct three kinds of page addresses inferred from `url` in the front matter. They changed as follows, for a site at `https://example.com`:
  - `url: /a.html` gives `https://example.com/a.html`, without a slash at the end.
  - `url: /` gives `https://example.com/`, with one slash instead of two.
  - An absolute `url` on your own site is the address itself. It was appended to `site_base_url`, as in `https://example.com/https://example.com/post/`. An absolute `url` on another site is where a link post points, so the file's path is used.

  Posts already published under the earlier address are still recognized, and keep it in the registry.
- Print titles, addresses and error messages as they are when publishing, auditing, scheduling, running campaigns or deleting. An error message with text such as `[/x]` stopped the command, and in `schedule run` it left the remaining due posts waiting. A title such as `[draft] My post` lost its brackets.
- Find tracked posts by relative path in `status`, `stats` and `delete`, and allow `delete`, `stats`, `archive` and `unregister` for tracked posts without a canonical URL.
- Read UTF-8 files with a byte order mark, and read UTF-8 on Windows.
- Name posts such as `my-post/index.md` by their folder in feeds, when they have no canonical URL. All of them were called `index`. These posts get new feed ids, as do posts whose inferred address changed, so feed readers may show them once more.

Validation: 1,574 tests passed on Python 3.10, and 1,570 on Python 3.14 with 4 skipped because the Nostr extra does not install there. The unmodified 2.1.1 test suite passed on both. Registries created by 1.0.0, 2.0.2 and 2.1.1 opened without losing rows. Lint and distribution builds passed.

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
