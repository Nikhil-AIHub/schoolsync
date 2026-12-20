"""(Bonus) Switching the version readers see, without downtime, and rolling back.

1. Pin what readers see now (the active version, or the highest built one) so it can't change
   underneath them while the new version builds.
2. Build the new version over the full history if it isn't built yet. Readers still see the old one.
3. Check it: no row the old version loaded may be rejected now, and the totals of every numeric column
   in both versions must match over the rows both loaded.
4. Switch in one transaction: replace the view and the active pointer together.
"""
from __future__ import annotations

from typing import Any

from app.db import connection
from app.errors import Problem, not_found
from app.repo import active as active_repo, clean, versions as ver_repo
from app.services import builds


def activate(tenant: str, dataset: str, version: int) -> dict[str, Any]:
    with connection() as conn, conn.transaction():
        if ver_repo.get(conn, tenant, dataset, version) is None:
            raise not_found(f"Version {version} of dataset '{dataset}'")
        active_repo.lock(conn, tenant, dataset)
        current = active_repo.get(conn, tenant, dataset)
        if current and current["version"] == version:
            return {"dataset": dataset, "active_version": version}
        if current is None:
            pinned = clean.highest_built(conn, tenant, dataset)
            if pinned is not None and pinned != version:
                view = clean.view_name(tenant, dataset)
                active_repo.point_view(conn, view, clean.rows_table_name(tenant, dataset, pinned))
                active_repo.set_active(conn, tenant=tenant, dataset=dataset, version=pinned, previous=None, view=view)

    with connection() as conn:
        built = clean.get_built(conn, tenant, dataset, version)
    if built is None:
        job = builds.build_now(tenant, dataset, version)
        if job["status"] != "succeeded":
            raise Problem(409, "build_failed", "Build failed", f"Building version {version} failed: {job['error']}")

    with connection() as conn, conn.transaction():
        active_repo.lock(conn, tenant, dataset)
        current = active_repo.get(conn, tenant, dataset)
        if current and current["version"] == version:
            return {"dataset": dataset, "active_version": version}
        new_saved = ver_repo.get(conn, tenant, dataset, version)
        new_built = clean.get_built(conn, tenant, dataset, version)
        assert new_saved and new_built
        if current:
            old_saved = ver_repo.get(conn, tenant, dataset, current["version"])
            old_built = clean.get_built(conn, tenant, dataset, current["version"])
            assert old_saved and old_built
            lost = active_repo.rows_lost(conn, old_built["rows_table"], new_built["rows_table"])
            totals = active_repo.changed_totals(
                conn, old_built["rows_table"], new_built["rows_table"],
                active_repo.numeric_meanings(old_saved["columns"], new_saved["columns"]))
            if lost or totals:
                parts = []
                if lost:
                    parts.append(f"{lost} rows loaded by version {current['version']} are rejected by version {version}")
                for t in totals:
                    parts.append(f"total of '{t['column']}' changes from {t['old_total']} to {t['new_total']}")
                raise Problem(409, "activation_refused", "Activation refused",
                              "Readers stay on version " f"{current['version']}: " + "; ".join(parts) + ".",
                              rows_lost=lost, changed_totals=totals)
        view = clean.view_name(tenant, dataset)
        active_repo.point_view(conn, view, new_built["rows_table"])
        active_repo.set_active(conn, tenant=tenant, dataset=dataset, version=version,
                               previous=current["version"] if current else None, view=view)
    return {"dataset": dataset, "active_version": version}


def rollback(tenant: str, dataset: str, version: int) -> dict[str, Any]:
    with connection() as conn, conn.transaction():
        if ver_repo.get(conn, tenant, dataset, version) is None:
            raise not_found(f"Version {version} of dataset '{dataset}'")
        active_repo.lock(conn, tenant, dataset)
        current = active_repo.get(conn, tenant, dataset)
        if not current or current["version"] != version:
            raise Problem(409, "not_active", "Version is not active",
                          f"Only the active version can be rolled back, and version {version} is not active.")
        previous = current["previous_version"]
        if previous is None:
            raise Problem(409, "nothing_to_roll_back_to", "Nothing to roll back to",
                          f"No version was active before version {version}.")
        built = clean.get_built(conn, tenant, dataset, previous)
        if built is None:
            raise Problem(409, "not_built", "Not built", f"Version {previous} no longer has a completed build.")
        active_repo.point_view(conn, current["view_name"], built["rows_table"])
        active_repo.set_active(conn, tenant=tenant, dataset=dataset, version=previous, previous=None,
                               view=current["view_name"])
    return {"dataset": dataset, "active_version": previous}
