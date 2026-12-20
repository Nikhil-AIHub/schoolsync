"""What changed between two table designs, and whether that change needs a person.

Rules from openapi.yaml (ChangeType). Columns are matched by source_name. `confidence` is the
model's opinion, not part of the design, so it is ignored when comparing.
"""
from __future__ import annotations

from typing import Any

DESIGN_FIELDS = ("meaning", "type", "format", "can_be_empty", "part_of_id", "empty_values")


def design_of(columns: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """The comparable design: source_name -> the fields that matter."""
    out: dict[str, dict[str, Any]] = {}
    for c in columns:
        out[c["source_name"]] = {
            "meaning": c["meaning"],
            "type": c["type"],
            "format": c.get("format"),
            "can_be_empty": bool(c["can_be_empty"]),
            "part_of_id": bool(c["part_of_id"]),
            "empty_values": sorted({v.strip() for v in c.get("empty_values") or []}),
        }
    return out


def same_design(a: list[dict[str, Any]], b: list[dict[str, Any]]) -> bool:
    return design_of(a) == design_of(b)


def change_type(previous: list[dict[str, Any]] | None, new: list[dict[str, Any]]) -> str | None:
    """first_version, column_added, column_removed, column_renamed, type_widened, other, or None."""
    if previous is None:
        return "first_version"
    old, cur = design_of(previous), design_of(new)
    if old == cur:
        return None
    added = cur.keys() - old.keys()
    removed = old.keys() - cur.keys()
    common = old.keys() & cur.keys()
    changed = [n for n in common if old[n] != cur[n]]

    if added and not removed and not changed:
        return "column_added"
    if removed and not added and not changed:
        return "column_removed"
    if len(added) == 1 and len(removed) == 1 and not changed:
        a, r = cur[next(iter(added))], old[next(iter(removed))]
        if a["meaning"] == r["meaning"] and a["type"] == r["type"]:
            return "column_renamed"
        return "other"
    if not added and not removed and changed:
        if all(_only_widened(old[n], cur[n]) for n in changed):
            return "type_widened"
    return "other"


def _only_widened(old: dict[str, Any], new: dict[str, Any]) -> bool:
    if (old["type"], new["type"]) != ("integer", "decimal"):
        return False
    rest_old = {k: v for k, v in old.items() if k != "type"}
    rest_new = {k: v for k, v in new.items() if k != "type"}
    return rest_old == rest_new


def needs_person(previous: list[dict[str, Any]] | None, new: list[dict[str, Any]]) -> list[str]:
    """Reasons this change needs a person. Empty list means it can be approved automatically."""
    if previous is None:
        return []
    kind = change_type(previous, new)
    if kind is None:
        return []
    reasons: list[str] = []
    old, cur = design_of(previous), design_of(new)
    if kind == "other":
        reasons.append("the change is not a simple add, remove, rename or widening")
    for name in sorted(old.keys() - cur.keys()):
        if not old[name]["can_be_empty"] and not _renamed_and_still_required(kind, old, cur):
            reasons.append(f"removes column '{name}', which can't be empty")
    if _old_ids_after_rename(old, kind, cur) != _id_names(cur):
        reasons.append("changes which columns make up the ID")
    return reasons


def _renamed_and_still_required(kind: str | None, old: dict[str, dict[str, Any]],
                                cur: dict[str, dict[str, Any]]) -> bool:
    """A rename moves a column rather than removing it, as long as the new name is still required."""
    if kind != "column_renamed":
        return False
    added = next(iter(cur.keys() - old.keys()))
    return not cur[added]["can_be_empty"]


def _id_names(design: dict[str, dict[str, Any]]) -> set[str]:
    return {n for n, c in design.items() if c["part_of_id"]}


def _old_ids_after_rename(old: dict[str, dict[str, Any]], kind: str | None, cur: dict[str, dict[str, Any]]) -> set[str]:
    """The old ID columns, with a renamed ID column given its new name (a rename keeps the ID)."""
    ids = _id_names(old)
    if kind == "column_renamed":
        removed = next(iter(old.keys() - cur.keys()))
        added = next(iter(cur.keys() - old.keys()))
        if removed in ids and cur[added]["part_of_id"]:
            ids = (ids - {removed}) | {added}
    return ids
