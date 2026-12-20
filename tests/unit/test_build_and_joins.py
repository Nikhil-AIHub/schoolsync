import datetime as dt
from decimal import Decimal

import pytest

from app.domain.build import RowBuilder
from app.domain.checks import RawRow
from app.domain.joins import JoinStats, decide, kind_of
from app.domain.models import Column, Suggestion, merge_overrides, ColumnOverride


def col(name, meaning, typ="text", empty=False, pid=False, **kw):
    return Column(source_name=name, meaning=meaning, type=typ, can_be_empty=empty, part_of_id=pid, **kw)


def run(columns, data):
    b = RowBuilder(columns)
    loaded = list(b.run([RawRow("f.csv", i, d) for i, d in enumerate(data, start=1)]))
    return b, loaded


def test_every_row_is_loaded_or_rejected():
    cols = [col("Id", "student_id", pid=True), col("M", "marks", "integer", empty=True, empty_values=["AB"])]
    b, loaded = run(cols, [{"Id": "1", "M": "5"}, {"Id": "2", "M": "AB"}, {"Id": "3", "M": "x"}, {"Id": "1", "M": "7"}])
    assert (b.counts.received, b.counts.loaded, b.counts.rejected) == (4, 2, 2)
    assert loaded == [("f.csv", 1, ("1", 5)), ("f.csv", 2, ("2", None))]
    assert [(r.source_row, r.column, r.reason) for r in b.sorted_rejections()] == [
        (3, "M", "cannot_convert"), (4, None, "duplicate_id")]


def test_empty_required_and_empty_id_are_rejected_and_every_value_recorded():
    cols = [col("Id", "student_id", pid=True), col("Name", "student_name")]
    b, loaded = run(cols, [{"Id": " ", "Name": ""}])
    assert loaded == [] and b.counts.rejected == 1
    assert {(r.column, r.reason) for r in b.rejections} == {("Id", "empty_not_allowed"), ("Name", "empty_not_allowed")}


def test_duplicate_check_ignores_rows_already_rejected():
    cols = [col("Id", "student_id", pid=True), col("M", "marks", "integer")]
    b, loaded = run(cols, [{"Id": "1", "M": "x"}, {"Id": "1", "M": "4"}])
    assert [r.reason for r in b.rejections] == ["cannot_convert"]
    assert loaded == [("f.csv", 2, ("1", 4))]  # the first row was rejected, so this one keeps the ID


def test_values_are_typed_and_text_is_trimmed():
    cols = [col("Id", "student_id", pid=True), col("D", "date", "date", format="DD-MM-YYYY"),
            col("P", "attendance_status", "boolean"), col("M", "marks", "decimal")]
    _, loaded = run(cols, [{"Id": " SA-1 ", "D": "15-06-2026", "P": "Y", "M": "78.5"}])
    assert loaded[0][2] == ("SA-1", dt.date(2026, 6, 15), True, Decimal("78.5"))


def test_leading_zeros_survive_in_text_ids():
    _, loaded = run([col("Roll", "student_id", pid=True)], [{"Roll": "000123"}])
    assert loaded[0][2] == ("000123",)


@pytest.mark.parametrize("lu, ru, kind", [(True, True, "one_to_one"), (False, True, "many_to_one"),
                                          (True, False, "one_to_many"), (False, False, "many_to_many")])
def test_join_kind(lu, ru, kind):
    assert kind_of(lu, ru) == kind


def test_join_that_double_counts_is_never_safe():
    s = JoinStats(left_rows=10, right_rows=5, left_unique=False, right_unique=False, left_with_value=10,
                  left_matched=10, left_multi_matched=2)
    out = decide(s)
    assert out["double_counts"] and out["decision"] == "unsafe" and out["match_rate"] == 1.0


def test_join_needs_95_percent_matches():
    ok = JoinStats(100, 50, False, True, 100, 95, 0)
    low = JoinStats(100, 50, False, True, 100, 94, 0)
    assert decide(ok)["decision"] == "safe" and decide(low)["decision"] == "unsafe"


def test_suggestion_rejects_duplicate_meanings_and_missing_date_format():
    with pytest.raises(ValueError):
        Suggestion(dataset="x", columns=[col("A", "other"), col("B", "other")])
    with pytest.raises(ValueError):
        Column(source_name="D", meaning="date", type="date", can_be_empty=False, part_of_id=False)


def test_approval_overrides_only_change_given_fields():
    merged = merge_overrides([col("M", "marks", "integer", empty=True)],
                             [ColumnOverride(source_name="M", empty_values=["AB"])])
    assert merged[0].type == "integer" and merged[0].empty_values == ["AB"] and merged[0].can_be_empty


def test_approval_of_unknown_column_is_an_error():
    with pytest.raises(ValueError):
        merge_overrides([col("M", "marks")], [ColumnOverride(source_name="Nope", type="text")])
