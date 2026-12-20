"""Checking suggestions, approving them, and saving approved designs as versions."""
from __future__ import annotations

import uuid
from typing import Any

from app.db import connection
from app.domain.checks import DATA_CHECKS, CheckResult, failing, missing_columns, run_checks
from app.domain.diff import change_type, needs_person, same_design
from app.domain.models import Approval, Column, Suggestion, column_to_dict, merge_overrides
from app.errors import Problem, not_found
from app.repo import raw, suggestions as sug_repo, versions as ver_repo


def _result(sid: str, dataset: str, decision: str, version: int | None, ct: str | None,
            checks: list[dict[str, Any]], reasons: list[str] | None = None) -> dict[str, Any]:
    out: dict[str, Any] = {"suggestion_id": sid, "dataset": dataset, "decision": decision, "version": version,
                           "change_type": ct, "checks": checks}
    if reasons:
        out["review_reasons"] = reasons
    return out


def _review_reasons(results: list[CheckResult], person: list[str]) -> list[str]:
    reasons = [f"{r.check} failed" + (f" for column '{r.column}'" if r.column else "") +
               f" ({r.failed} of {r.checked})" for r in failing(results)]
    return reasons + person


def _check(tenant: str, dataset: str, columns: list[Column]) -> list[CheckResult]:
    with connection() as conn:
        rows = raw.load_rows(conn, tenant, dataset)
    return run_checks(columns, rows)


def _save_version(conn, tenant: str, dataset: str, cols: list[dict[str, Any]], sid: str) -> tuple[int, str | None]:  # type: ignore[no-untyped-def]
    """Save the design as the next version, in the caller's transaction. Saving the same design as
    the latest version again creates nothing and returns the existing number."""
    ver_repo.lock_dataset(conn, tenant, dataset)
    latest = ver_repo.latest(conn, tenant, dataset)
    if latest and same_design(latest["columns"], cols):
        return latest["version"], None
    ct = change_type(latest["columns"] if latest else None, cols)
    assert ct is not None
    number = latest["version"] + 1 if latest else 1
    ver_repo.insert(conn, tenant=tenant, dataset=dataset, version=number, columns=cols, change_type=ct,
                    suggestion_id=sid)
    return number, ct


def submit(tenant: str, suggestion: Suggestion) -> dict[str, Any]:
    if suggestion.tenant_id is not None and suggestion.tenant_id != tenant:
        raise Problem(422, "tenant_mismatch", "Wrong school group",
                      f"The suggestion is for '{suggestion.tenant_id}' but was sent to '{tenant}'.")
    dataset = suggestion.dataset
    with connection() as conn:
        if not raw.dataset_exists(conn, tenant, dataset):
            raise Problem(404, "dataset_not_found", "Dataset not found",
                          f"There are no raw rows for dataset '{dataset}'. Load its file first.")
    results = _check(tenant, dataset, suggestion.columns)
    cols = [column_to_dict(c) for c in suggestion.columns]
    checks = [r.to_dict() for r in results]
    sid = "sug_" + uuid.uuid4().hex

    with connection() as conn, conn.transaction():
        ver_repo.lock_dataset(conn, tenant, dataset)
        latest = ver_repo.latest(conn, tenant, dataset)
        previous = latest["columns"] if latest else None
        ct = change_type(previous, cols)
        person = needs_person(previous, cols)

        if missing_columns(results):
            decision = "rejected"
        elif failing(results) or person:
            decision = "needs_review"
        else:
            decision = "approved"

        version = None
        sug_repo.insert(conn, id=sid, tenant=tenant, dataset=dataset, columns=cols, decision=decision,
                        version=None, change_type=ct, checks=checks)
        if decision == "approved":
            version, ct = _save_version(conn, tenant, dataset, cols, sid)
            sug_repo.update_result(conn, tenant, sid, columns=cols, decision=decision, version=version,
                                   change_type=ct, checks=checks, approved_by=None)
    reasons = _review_reasons(results, person) if decision != "approved" else None
    return _result(sid, dataset, decision, version, ct, checks, reasons)


def get(tenant: str, sid: str) -> dict[str, Any]:
    with connection() as conn:
        row = sug_repo.get(conn, tenant, sid)
    if row is None:
        raise not_found(f"Suggestion '{sid}'")
    return _result(row["id"], row["dataset"], row["decision"], row["version"], row["change_type"], row["checks"])


def approve(tenant: str, sid: str, approval: Approval) -> dict[str, Any]:
    with connection() as conn:
        row = sug_repo.get(conn, tenant, sid)
    if row is None:
        raise not_found(f"Suggestion '{sid}'")
    if row["decision"] == "approved":
        raise Problem(409, "already_approved", "Already approved",
                      f"Suggestion '{sid}' is already approved as version {row['version']}.")
    try:
        columns = merge_overrides([Column.model_validate(c) for c in row["columns"]], approval.columns)
    except ValueError as exc:
        raise Problem(422, "invalid_approval", "The approval is not valid", str(exc)) from None

    dataset = row["dataset"]
    results = _check(tenant, dataset, columns)
    cols = [column_to_dict(c) for c in columns]
    checks = [r.to_dict() for r in results]

    data_failures = failing(results, DATA_CHECKS)
    if data_failures:
        decision = "rejected" if missing_columns(results) else "needs_review"
        result = _result(sid, dataset, decision, None, None, checks, _review_reasons(data_failures, []))
        names = ", ".join(f"{r.check}" + (f" ({r.column})" if r.column else "") for r in data_failures)
        raise Problem(409, "checks_failed", "Data checks still fail",
                      f"These checks must pass before the design can be saved: {names}. "
                      "Fix the columns in the approval and try again. Nothing was saved.", result=result)

    with connection() as conn, conn.transaction():
        current = sug_repo.get(conn, tenant, sid, lock=True)
        if current is None or current["decision"] == "approved":
            raise Problem(409, "already_approved", "Already approved", f"Suggestion '{sid}' is already approved.")
        version, ct = _save_version(conn, tenant, dataset, cols, sid)
        sug_repo.update_result(conn, tenant, sid, columns=cols, decision="approved", version=version,
                               change_type=ct, checks=checks, approved_by=approval.approved_by)
    return _result(sid, dataset, "approved", version, ct, checks)
