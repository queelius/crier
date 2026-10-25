# CLI workflow extraction

The user authorized proceeding with extraction of CLI orchestration into shared services after release 2.1.1. The first complete slice is automated audit planning, retry recovery, and scheduled dispatch. Immediate interactive publishing already delegates API writes to the shared publishing core; its prompts and manual/import handling remain boundary code.

## Approach

Extract application services, with typed audit items and retry/dispatch context retaining the original `PublishOutcome`. Merely moving Click callbacks into more files would leave the same coupling. Rewriting every CLI command at once would increase regression risk without strengthening these boundaries.

`audit.py` owns archive filtering and the published/missing matrix. The CLI renders it, samples/validates/selects missing items, and sends selected `AuditItem` values to the publishing core. Audit only produces new publications: remove the unreachable update branch and tuple action tags while preserving existing JSON `action: publish` and human-facing counts.

`dispatch.py` owns retry recovery and due-post execution. Retry receives a typed failure record, checks receipt timestamps before the source, and retains dry-run recording/retry distinctions. Scheduled dispatch claims once, isolates failures per post, translates stored options into `PublishRequest`, records terminal schedule state, and yields each result with its original outcome for rendering. Dry-run remains a read-only scheduler query.

The CLI retains Click options, prompts, Rich output, JSON schemas, counters and exit codes. Services do not import Click, render results, or exit the process. Forward the existing core's optional rewrite progress arguments for compatibility rather than redesigning that API here.

## Constraints and acceptance

- Python >=3.10; no dependencies or database/schema changes.
- Preserve receipt recovery, confirmation snapshots, schedule claiming, source-path resolution, rewrite/draft/thread options, partial results, and single-owner registry recording.
- Preserve the existing CLI output fields and exit codes, including the current JSON publish behavior.
- Keep errors isolated per scheduled post. No real platform or LLM calls in tests.
- Service tests use real isolated registry/schedule state and the recording adapter; existing CLI and cross-entry-point integration tests remain acceptance tests.
- Run the full unit/integration suite with coverage, lint, Python 3.10 focused tests, a wheel build, and an independent review. Keep the untracked AGENTS.md untouched.

Content drift detection, broad CLI module splitting, new command behavior, and another release are separate work.
