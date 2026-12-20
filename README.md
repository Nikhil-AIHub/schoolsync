# SchoolSync: schema registry and clean-table service

Schools send data in their own shapes. An AI model suggests what each column means and what type it is.
This service is the safety layer: it **checks each suggestion against the real rows**, **saves approved
designs as numbered versions**, and **builds clean, typed tables** that dashboards can trust. It also
checks whether two tables can be **joined without double-counting**.

Stack: Python 3.11+, FastAPI, PostgreSQL 16, Alembic. No Docker, no other services.

## Quick start

You need **Python 3.11 or later**, **PostgreSQL 16** and **GNU make**. On Windows, install make with
`winget install ezwinports.make` and run the commands in Git Bash or PowerShell.

1. Create a database user and two empty databases (one for the service, one for the tests):

   ```bash
   psql -U postgres -c "CREATE USER schoolsync WITH PASSWORD 'schoolsync' CREATEDB;"
   psql -U postgres -c "CREATE DATABASE schoolsync OWNER schoolsync;"
   psql -U postgres -c "CREATE DATABASE schoolsync_test OWNER schoolsync;"
   ```

2. Copy the settings file and adjust the URLs if your database is elsewhere:

   ```bash
   cp .env.example .env
   ```

3. Install, migrate, load the data and start the service on http://localhost:8000:

   ```bash
   make setup migrate seed run
   ```

4. In another terminal, run every test:

   ```bash
   make test
   ```

`make test` runs the unit tests, then the database tests (against `TEST_DATABASE_URL`, which it wipes and
migrates), then `tests/public` against the service at `BASE_URL`. If nothing is running there, it starts
the service itself for the public tests and stops it afterwards.

For term 2: `make seed-term2`, then `make test-public`.

## Settings

All settings come from environment variables, or from `.env` in the project folder. Nothing secret is
committed.

| Variable | Default | What it is |
| --- | --- | --- |
| `DATABASE_URL` | `postgresql://schoolsync:schoolsync@localhost:5432/schoolsync` | The service's database (also read by the seed script) |
| `TEST_DATABASE_URL` | `.../schoolsync_test` | Used by `tests/db`. **It is wiped on every run.** |
| `BASE_URL` | `http://localhost:8000` | Where `tests/public` finds the service |
| `TENANTS_FILE` | `seed/tenants.json` | API key → school group |
| `BUILD_WORKERS` | `2` | Builds that can run at the same time |
| `LOG_LEVEL` | `INFO` | |

## Using the API

Every request carries the school group's key in `X-Api-Key` (see `seed/tenants.json`). The full contract
is `openapi.yaml`.

```bash
KEY=gv_live_7f3a9c51e2; URL=http://localhost:8000/v1/tenants/green_valley

# 1. Check a suggestion. This one needs review: "AB" isn't a number and Roll_No alone repeats.
curl -s -X POST $URL/suggestions -H "X-Api-Key: $KEY" -H "Content-Type: application/json" \
     -d @suggestions/term_1/green_valley_exam_marks.json

# 2. A person approves it with fixes. It's checked again, then saved as version 1.
curl -s -X POST $URL/suggestions/<suggestion_id>/approve -H "X-Api-Key: $KEY" -H "Content-Type: application/json" \
     -d '{"approved_by": "me", "columns": [{"source_name": "Marks", "empty_values": ["AB"]},
          {"source_name": "Subject", "part_of_id": true}, {"source_name": "Exam", "part_of_id": true}]}'

# 3. Build the clean table (returns 202 and a job ID), then follow the job.
curl -s -X POST $URL/datasets/exam_marks/builds -H "X-Api-Key: $KEY" -H "Content-Type: application/json" -d '{"version": 1}'
curl -s $URL/jobs/<job_id> -H "X-Api-Key: $KEY"

# 4. Read clean rows and rejected values, page by page.
curl -s "$URL/datasets/exam_marks/rows?version=1&limit=5" -H "X-Api-Key: $KEY"
curl -s "$URL/datasets/exam_marks/rejected?version=1" -H "X-Api-Key: $KEY"
```

## How the code is organised

```
app/
  main.py            builds the FastAPI app: settings, logging, pool, worker, middleware, routes
  config.py          settings from the environment
  auth.py            X-Api-Key → school group. The one place tenants are enforced (middleware)
  errors.py          application/problem+json errors; no stack traces in responses
  logging_setup.py   JSON logs with request ID and school group
  db.py              psycopg connection pool
  api/routes.py      HTTP endpoints: validate input, call a service. No SQL, no rules
  services/          one module per feature: suggestions, builds, reading, joins, activation
  domain/            THE RULES. Pure functions, no database, unit tested
    casting.py         text → integer / decimal / date / boolean
    checks.py          every suggestion check (type_cast, leading_zeros, id_unique, ...)
    diff.py            what changed between versions, and whether it needs a person
    build.py           raw row → clean row or rejected, with reasons
    joins.py           kind of join and the safe/unsafe decision
  repo/              ALL THE SQL. Every query takes the tenant; every value is a parameter
migrations/          Alembic. `make migrate` works on an empty database
tests/unit/          the rules, without a database
tests/db/            the whole service against a real PostgreSQL (isolation, hostile names, builds, ...)
tests/public/        given by Zenalyst, unchanged
docs/ADR-001.md      main design choices and what was decided against
```

The same casting code is used by the checks and by the builds. A value that passes a check therefore
always loads the same way, and there is only one definition of "a valid date".

## Where the data goes

| Table | Holds |
| --- | --- |
| `raw_records` | rows exactly as received (created by the seed script; never changed) |
| `suggestions` | each suggestion, its design, its latest check results and decision |
| `dataset_versions` | approved designs: version 1, 2, 3, ... A trigger forbids UPDATE and DELETE |
| `build_jobs` | build progress and row counts |
| `clean_tables` | which versions have a completed build, and where their tables are |
| `clean.c_<hash>` | clean, typed rows of one version (one table per school group + dataset + version) |
| `clean.r_<hash>` | rejected values of that build, with reasons |
| `active_versions`, `clean.a_<hash>` | bonus: the active version and the stable view dashboards read |

## Troubleshooting

- **`password authentication failed`**: check the user and password in `DATABASE_URL`.
- **`make: command not found` on Windows**: `winget install ezwinports.make`, then open a new terminal.
- **Public tests can't connect**: the service isn't running at `BASE_URL`. Run `make run`, or let
  `make test` start it.
- **Term 1 tests are skipped**: term 2 data is loaded. That's expected; their numbers are term 1 only.
