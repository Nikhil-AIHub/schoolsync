"""Building clean tables from a saved version, in a background worker.

How a build works:
1. Raw rows are streamed from raw_records in source_file, source_row order (a server-side cursor).
2. Each row is typed by the same casting code the checks use (app/domain/build.py).
3. Typed rows and rejected values are bulk-loaded with COPY into new tables to the side.
4. In the same transaction, the new tables replace the old ones for that version. Until it commits,
   readers keep seeing the previous complete build; a failed build leaves nothing behind.

The worker is a thread pool inside the service. Job state lives in the build_jobs table, so
GET /jobs/{id} works from any request. See the ADR for what production would use instead.
"""
from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from app.db import connection
from app.domain.build import BuildCounts, RowBuilder
from app.domain.models import Column
from app.errors import not_found
from app.repo import active as active_repo, clean, raw, versions as ver_repo

log = logging.getLogger("schoolsync.builds")
PROGRESS_EVERY = 50_000

_executor: ThreadPoolExecutor | None = None


def start_worker(workers: int) -> None:
    global _executor
    _executor = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="build")
    with connection() as conn:
        n = clean.fail_unfinished_jobs(conn)
    if n:
        log.warning("marked unfinished build jobs as failed", extra={"version": n})


def stop_worker() -> None:
    global _executor
    if _executor is not None:
        _executor.shutdown(wait=False, cancel_futures=True)
        _executor = None


def start_build(tenant: str, dataset: str, version: int) -> str:
    """Record a queued job and hand it to the worker. Returns the job ID at once."""
    with connection() as conn:
        if ver_repo.get(conn, tenant, dataset, version) is None:
            raise not_found(f"Version {version} of dataset '{dataset}'")
        job_id = "job_" + uuid.uuid4().hex
        clean.create_job(conn, job_id, tenant, dataset, version)
    if _executor is None:
        raise RuntimeError("build worker is not running")
    _executor.submit(run_job, job_id, tenant, dataset, version)
    return job_id


def build_now(tenant: str, dataset: str, version: int) -> dict[str, Any]:
    """Build in the calling thread (used by activation, which must wait for the build)."""
    with connection() as conn:
        job_id = "job_" + uuid.uuid4().hex
        clean.create_job(conn, job_id, tenant, dataset, version)
    run_job(job_id, tenant, dataset, version)
    return get_job(tenant, job_id)


def get_job(tenant: str, job_id: str) -> dict[str, Any]:
    with connection() as conn:
        job = clean.get_job(conn, tenant, job_id)
    if job is None:
        raise not_found(f"Job '{job_id}'")
    return {k: job[k] for k in ("dataset", "version", "status", "rows_received", "rows_loaded",
                                "rows_rejected", "error")} | {"job_id": job["id"]}


def run_job(job_id: str, tenant: str, dataset: str, version: int) -> None:
    extra = {"job_id": job_id, "tenant": tenant, "dataset": dataset, "version": version}
    try:
        with connection() as status_conn:
            status_conn.autocommit = True
            clean.set_job_running(status_conn, job_id)
            log.info("build started", extra=extra)
            c = _build(job_id, tenant, dataset, version, status_conn)
            log.info(f"build finished: {c.received} received, {c.loaded} loaded, {c.rejected} rejected",
                     extra=extra)
    except Exception as exc:  # the job records the failure; the worker keeps going
        log.exception("build failed", extra=extra)
        with connection() as conn:
            clean.set_job_failed(conn, job_id, f"{type(exc).__name__}: {exc}")


def _build(job_id: str, tenant: str, dataset: str, version: int, status_conn) -> BuildCounts:  # type: ignore[no-untyped-def]
    with connection() as conn:
        saved = ver_repo.get(conn, tenant, dataset, version)
    if saved is None:
        raise not_found(f"Version {version} of dataset '{dataset}'")
    col_dicts: list[dict[str, Any]] = saved["columns"]
    builder = RowBuilder([Column.model_validate(c) for c in col_dicts])

    final_rows = clean.rows_table_name(tenant, dataset, version)
    final_rej = clean.rejected_table_name(tenant, dataset, version)
    suffix = job_id[-10:]
    staging_rows, staging_rej = f"{final_rows}_{suffix}", f"{final_rej}_{suffix}"

    with connection() as reader, connection() as writer, writer.transaction():
        clean.lock_build(writer, tenant, dataset, version)
        clean.create_rows_table(writer, staging_rows, col_dicts)
        clean.create_rejected_table(writer, staging_rej)

        def numbered():
            for seq, (source_file, source_row, values) in enumerate(builder.run(
                    raw.stream_rows(reader, tenant, dataset)), start=1):
                if builder.counts.received % PROGRESS_EVERY == 0:
                    clean.set_job_progress(status_conn, job_id, builder.counts.received)
                yield (seq, source_file, source_row, *values)

        clean.copy_rows(writer, staging_rows, col_dicts, numbered())
        rejections = ((i, r.source_file, r.source_row, r.column, r.value, r.reason)
                      for i, r in enumerate(builder.sorted_rejections(), start=1))
        clean.copy_rejections(writer, staging_rej, rejections)
        clean.finish_tables(writer, staging_rows, staging_rej)

        # Swap: everything below becomes visible together, at commit.
        clean.swap_in(writer, staging_rows, final_rows)
        clean.swap_in(writer, staging_rej, final_rej)
        c = builder.counts
        clean.record_built(writer, tenant=tenant, dataset=dataset, version=version, rows_table=final_rows,
                           rejected_table=final_rej, job_id=job_id, received=c.received, loaded=c.loaded,
                           rejected=c.rejected)
        current = active_repo.get(writer, tenant, dataset)
        if current and current["version"] == version:  # the active view pointed at the table we replaced
            active_repo.point_view(writer, current["view_name"], final_rows)
        clean.set_job_succeeded(writer, job_id, c.received, c.loaded, c.rejected)
    return builder.counts
