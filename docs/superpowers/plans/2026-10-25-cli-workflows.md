# CLI Workflows Implementation Plan

> **For agentic workers:** Use superpowers:executing-plans and test-driven-development for the service extraction, followed by a fresh whole-diff review.

**Goal:** Move automated workflow policy out of Click callbacks while preserving CLI behavior.

**Architecture:** Typed audit data in `audit.py`; retry and scheduled execution in `dispatch.py`. Preserve original `PublishOutcome` objects and keep all rendering/JSON at the CLI boundary.

**Tech Stack:** Existing Python >=3.10 dataclasses, enums, pytest, SQLite registry, YAML scheduler.

**Spec:** `docs/superpowers/specs/2026-10-25-cli-workflows-design.md`.

## Global constraints

- No dependencies, schema changes, live requests, or changes to confirmation/receipt ownership.
- Preserve CLI fields, status messages and exit codes; retain rewrite tuning and source-path semantics.
- Leave the untracked AGENTS.md untouched. Work on `refactor/cli-workflows`.

## Review focus

- Retry receipts with missing source files, corrupt receipts, and newer failure timestamps.
- Dry runs leave registry/schedule/receipts unchanged.
- Claimed scheduled posts reach terminal state after per-post errors and recording failures.
- Noncanonical or unreadable audit files keep matrix shape without becoming missing publications.
- Thread IDs, draft, rewrite attribution and tuning survive service extraction.

## Tasks

- [x] **1. Audit planning.** Add `AuditItem`, `AuditFile`, `AuditReport`, `audit_content(files, platforms)`, and `exclude_archived(files)` in `src/crier/audit.py`. New `tests/test_audit.py` proves the sorted matrix, missing items, archived policy, unreadable/noncanonical rows and no writes. Observe missing-service failures, implement, migrate audit rendering/selection to typed items, and remove unreachable update handling. Run audit/CLI/integration tests.
- [x] **2. Retry execution.** Add `FailedPublication.from_record`, `RetryAction`, `RetryAttempt`, and `retry_publication(failure, dry_run=False)` to `src/crier/dispatch.py`. Tests in `tests/test_dispatch.py` cover receipt-first recovery, stale/corrupt receipts, missing sources, preview action distinctions and unchanged state. Observe failures, implement, migrate the audit retry loop, and verify CLI output/exit compatibility.
- [x] **3. Scheduled dispatch.** Add `ScheduledPublication` and `dispatch_due_posts(silent=True, console=None)` to `dispatch.py`. Tests prove option propagation, terminal status, failure isolation, recorded/unrecorded success, and no second dispatch. Observe failures, implement, simplify `schedule run` to render yielded results, and run CLI/scheduler/integration tests.
- [x] **4. Verify and review.** Update CLAUDE architecture notes, run full suite with coverage, lint, Python 3.10 tests and wheel build. Review the diff independently, fix substantive findings with regression tests, and commit the completed extraction.

## Progress

- Baseline: release 2.1.1, commit d71617d; 1,490 tests pass with 83% line coverage. Repository formatting already differs in 23 files.
- Execution: inline in the existing checkout, as in the preceding authorized work.

- Task 1: four new service tests failed for the missing audit API; all 244 audit/CLI/integration tests passed after extraction.
- Task 2: eight new retry-service cases failed for the missing dispatch API; 248 focused tests passed after migration.
- Task 3: five scheduled-service cases failed before implementation; all 324 focused CLI/scheduler/integration tests passed afterward.
- First full run: 1,507 passed, 84% overall line coverage; audit/dispatch services each 100% line coverage. Lint passed.
- Added characterization tests for interactive typed audit selection and retry/schedule partial-failure JSON. Added a typed on_retry callback to preserve progress timing; both new callback cases failed before implementation and passed afterward.
- Independent review: no substantive correctness or design findings; reviewer independently ran 53 service/integration cases. Existing scheduler persistence-error and missing-source recovery limitations were unchanged and remain outside this behavior-preserving refactor.

- Final verification: 1,512 tests passed, 84% overall line coverage; both new services retain 100% line coverage. Python 3.10 focused suite: 333 passed. Ruff lint and formatting of the new modules/tests passed, and the wheel includes both services.
- Callback compatibility check: announcement precedes the remote write; dry-run emits no execution announcement. Both tests were observed failing before the optional callback was added.
- CLI audit callback reduced from 764 to 632 lines; scheduled callback from 124 to 95 lines. The services are callable independently and preserve original publication outcomes.
- Delivery: commit on refactor/cli-workflows. No version bump, publication, schema change, or content drift feature is included in this extraction.
