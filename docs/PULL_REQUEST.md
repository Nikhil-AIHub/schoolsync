# SchoolSync: schema registry and clean-table service

## What this does

Implements every endpoint in `openapi.yaml`, including the bonus (activate and rollback).

- **Checks AI suggestions** against the raw rows: `column_exists`, `type_cast` (0.1% rule),
  `leading_zeros`, `date_ambiguous`, `not_empty`, `id_present`, `id_not_empty`, `id_unique`. Each check
  reports counts and up to 10 sample rows. The decision is approved, needs_review or rejected.
- **Approval with fixes.** Data checks must pass (otherwise 409 with the new result, and nothing saved).
  Judgement checks and changes that need a person are accepted by the approval.
- **Versions** 1, 2, 3, never changed (also enforced by a trigger). The same design returns the same
  number. Change types: `first_version`, `column_added`, `column_removed`, `column_renamed`,
  `type_widened`, `other`.
- **Clean-table builds** in the background (202 plus a job). Every raw row is loaded or rejected with a
  reason. Rebuilds don't duplicate rows. Versions live side by side. Tables are built to the side and
  swapped in one transaction.
- **Join checks** decided from the data: uniqueness, match rate, kind, double counting.
- **School groups kept apart** in one middleware (401 / 404). Errors are `application/problem+json`.
  Logs are JSON with a request ID and the school group.

## How to test

```bash
cp .env.example .env          # adjust DATABASE_URL / TEST_DATABASE_URL if needed
make setup migrate seed       # then:
make test                     # unit + database tests, then tests/public (starts the service if needed)
make seed-term2 && make test-public
```

Results on a clean database: **102 unit tests + 27 database tests pass; public tests: 20 passed
(term 1), then 10 passed (term 2)**. Green Valley attendance (2,50,000 rows) builds in about **4.5 s**.

Worth trying by hand: a suggestion whose column is named `marks; DROP TABLE raw_records`
(`tests/db/test_service.py::test_hostile_names_do_no_harm`).

## Design

See `docs/ADR-001.md`. In short: rules are pure functions in `app/domain`, all SQL is in `app/repo`, and
one casting implementation serves both checks and builds. There is one clean table per (group, dataset,
version), named by a hash, built to the side and swapped in a transaction.

## Assumptions I made

- At build time, duplicate IDs are compared on typed values. The `id_unique` check compares trimmed
  text, as the spec says.
- `duplicate_id` rejections have `column` and `value` null.
- Renaming a required column isn't a "removal of a required column".
- Before anything is activated, readers get the highest built version. Activation pins it first, so
  readers never see an unchecked version.
- Rollback switches back one step.

## What I'd do next

- Stream rows through the checks as builds already do, so 10× bigger files don't need to fit in memory.
- Move builds to worker processes that claim jobs with `FOR UPDATE SKIP LOCKED`.
- A retention job for old clean tables, and partitioning `raw_records` by school group.

## What I'm unsure about

- Whether hidden tests expect a value (such as the ID) in `duplicate_id` rejections. I return null.
- Whether a `column_renamed` that also changes `can_be_empty` should count as a rename or as `other`.

## Notes on `openapi.yaml` (things I'd change)

- `POST /suggestions` returns **201** even for `rejected`. The suggestion is recorded, so that's
  defensible, but it is worth stating explicitly.
- `duplicate_id` items: say what `value` should hold. The repeated ID would help the person fixing it.
- `match_rate` when the left side has no non-empty values is undefined. I return 0.
- There's no way to list suggestions or jobs. Both would help a review screen.

AI tools were used while building this, as the brief allows.
