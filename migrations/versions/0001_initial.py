"""Service tables: suggestions, versions, build jobs, built clean tables, active versions.

raw_records is created by seed/load_seed.py and is not ours to change. We create it here too, with the
same definition, only so that `make migrate` works on an empty database before the seed has run.

Revision ID: 0001
Revises:
"""
from alembic import op

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""
    CREATE TABLE IF NOT EXISTS raw_records (
        id           BIGSERIAL PRIMARY KEY,
        tenant_id    TEXT        NOT NULL,
        dataset      TEXT        NOT NULL,
        source_file  TEXT        NOT NULL,
        source_row   INTEGER     NOT NULL,
        row_data     JSONB       NOT NULL,
        received_at  TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX IF NOT EXISTS raw_records_tenant_dataset_idx
        ON raw_records (tenant_id, dataset, source_file, source_row);

    -- Clean tables live in their own schema, apart from the service's own tables.
    CREATE SCHEMA IF NOT EXISTS clean;

    CREATE TABLE suggestions (
        id           TEXT        PRIMARY KEY,
        tenant_id    TEXT        NOT NULL,
        dataset      TEXT        NOT NULL,
        columns      JSONB       NOT NULL,   -- the design as last checked (after any approval changes)
        decision     TEXT        NOT NULL CHECK (decision IN ('approved', 'needs_review', 'rejected')),
        version      INTEGER,
        change_type  TEXT,
        checks       JSONB       NOT NULL,
        approved_by  TEXT,
        created_at   TIMESTAMPTZ NOT NULL DEFAULT now(),
        updated_at   TIMESTAMPTZ NOT NULL DEFAULT now()
    );
    CREATE INDEX suggestions_tenant_idx ON suggestions (tenant_id, dataset, created_at);

    CREATE TABLE dataset_versions (
        tenant_id     TEXT        NOT NULL,
        dataset       TEXT        NOT NULL,
        version       INTEGER     NOT NULL CHECK (version > 0),
        columns       JSONB       NOT NULL,
        change_type   TEXT        NOT NULL,
        suggestion_id TEXT        REFERENCES suggestions (id),
        created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, dataset, version)
    );

    -- A saved version can never be changed or removed, whatever code runs against the database.
    CREATE FUNCTION dataset_versions_are_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
        RAISE EXCEPTION 'dataset versions can never be changed or deleted';
    END $$;
    CREATE TRIGGER dataset_versions_immutable
        BEFORE UPDATE OR DELETE ON dataset_versions
        FOR EACH ROW EXECUTE FUNCTION dataset_versions_are_immutable();

    CREATE TABLE build_jobs (
        id            TEXT        PRIMARY KEY,
        tenant_id     TEXT        NOT NULL,
        dataset       TEXT        NOT NULL,
        version       INTEGER     NOT NULL,
        status        TEXT        NOT NULL CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
        rows_received INTEGER,
        rows_loaded   INTEGER,
        rows_rejected INTEGER,
        error         TEXT,
        created_at    TIMESTAMPTZ NOT NULL DEFAULT now(),
        started_at    TIMESTAMPTZ,
        finished_at   TIMESTAMPTZ,
        FOREIGN KEY (tenant_id, dataset, version) REFERENCES dataset_versions (tenant_id, dataset, version)
    );
    CREATE INDEX build_jobs_tenant_idx ON build_jobs (tenant_id, id);
    CREATE INDEX build_jobs_status_idx ON build_jobs (status) WHERE status IN ('queued', 'running');

    -- One row per version with a completed build: where its clean rows and rejected values are.
    CREATE TABLE clean_tables (
        tenant_id      TEXT        NOT NULL,
        dataset        TEXT        NOT NULL,
        version        INTEGER     NOT NULL,
        rows_table     TEXT        NOT NULL,
        rejected_table TEXT        NOT NULL,
        job_id         TEXT        NOT NULL REFERENCES build_jobs (id),
        rows_received  INTEGER     NOT NULL,
        rows_loaded    INTEGER     NOT NULL,
        rows_rejected  INTEGER     NOT NULL,
        built_at       TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, dataset, version),
        FOREIGN KEY (tenant_id, dataset, version) REFERENCES dataset_versions (tenant_id, dataset, version),
        CHECK (rows_received = rows_loaded + rows_rejected)
    );

    -- Bonus: the version readers see by default, and the one before it (for rollback).
    CREATE TABLE active_versions (
        tenant_id        TEXT        NOT NULL,
        dataset          TEXT        NOT NULL,
        version          INTEGER     NOT NULL,
        previous_version INTEGER,
        view_name        TEXT        NOT NULL,
        activated_at     TIMESTAMPTZ NOT NULL DEFAULT now(),
        PRIMARY KEY (tenant_id, dataset)
    );
    """)


def downgrade() -> None:
    op.execute("""
    DROP TABLE IF EXISTS active_versions;
    DROP TABLE IF EXISTS clean_tables;
    DROP TABLE IF EXISTS build_jobs;
    DROP TRIGGER IF EXISTS dataset_versions_immutable ON dataset_versions;
    DROP TABLE IF EXISTS dataset_versions;
    DROP FUNCTION IF EXISTS dataset_versions_are_immutable();
    DROP TABLE IF EXISTS suggestions;
    DROP SCHEMA IF EXISTS clean CASCADE;
    """)
