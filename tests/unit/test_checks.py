"""Every rule from the brief, including the cases that should fail. No database needed."""
from app.domain.checks import DATA_CHECKS, JUDGEMENT_CHECKS, RawRow, failing, missing_columns, run_checks
from app.domain.models import Column


def col(name, meaning="other", typ="text", empty=False, pid=False, **kw):
    return Column(source_name=name, meaning=meaning, type=typ, can_be_empty=empty, part_of_id=pid, **kw)


def rows(*dicts, file="f.csv"):
    return [RawRow(file, i, d) for i, d in enumerate(dicts, start=1)]


def get(results, check, column=None):
    return next(r for r in results if r.check == check and r.column == column)


def test_column_exists_fails_when_no_row_has_it():
    res = run_checks([col("Missing", pid=True)], rows({"A": "1"}))
    c = get(res, "column_exists", "Missing")
    assert not c.passed and c.checked == 1 and c.failed == 1
    assert missing_columns(res)


def test_type_cast_threshold_is_one_in_a_thousand():
    data = [{"Id": str(i), "N": "x" if i == 1 else str(i)} for i in range(1, 1001)]
    res = run_checks([col("Id", pid=True), col("N", "marks", "integer", empty=True)], rows(*data))
    assert get(res, "type_cast", "N").passed  # 1 in 1,000 = exactly 0.1%: passes

    data[2]["N"] = "y"  # 2 in 1,000: over the limit
    res = run_checks([col("Id", pid=True), col("N", "marks", "integer", empty=True)], rows(*data))
    c = get(res, "type_cast", "N")
    assert not c.passed and c.failed == 2 and c.checked == 1000 and c.failure_rate == 0.002


def test_ab_values_fail_integer_until_they_count_as_empty():
    data = rows({"M": "78"}, {"M": "AB"})
    assert not get(run_checks([col("M", "marks", "integer", empty=True)], data), "type_cast", "M").passed
    fixed = run_checks([col("M", "marks", "integer", empty=True, empty_values=["AB"])], data)
    c = get(fixed, "type_cast", "M")
    assert c.passed and c.checked == 1  # "AB" is empty now, so it isn't checked


def test_leading_zeros_flag_ids_typed_as_numbers():
    res = run_checks([col("Roll", "student_id", "integer", pid=True)], rows({"Roll": "000123"}, {"Roll": "124"}))
    c = get(res, "leading_zeros", "Roll")
    assert not c.passed and c.failed == 1 and c.sample_rows == [("f.csv", 1)]
    assert get(res, "type_cast", "Roll").passed  # it converts, but would lose its zeros


def test_leading_zeros_not_checked_for_text():
    res = run_checks([col("Roll", "student_id", "text", pid=True)], rows({"Roll": "000123"}))
    assert not [r for r in res if r.check == "leading_zeros"]


def test_date_ambiguous_when_every_day_is_12_or_less():
    data = rows({"D": "06/07/2026"}, {"D": "10/10/2026"})
    c = get(run_checks([col("D", "exam_date", "date", format="DD/MM/YYYY")], data), "date_ambiguous", "D")
    assert not c.passed and c.checked == 2 and c.failed == 2


def test_one_unambiguous_date_settles_the_order():
    data = rows({"D": "06/07/2026"}, {"D": "25/07/2026"})
    c = get(run_checks([col("D", "exam_date", "date", format="DD/MM/YYYY")], data), "date_ambiguous", "D")
    assert c.passed and c.failed == 1


def test_date_format_that_fits_most_rows_passes_under_threshold():
    data = [{"D": "15/06/2026"}] * 2000 + [{"D": "2026-06-15"}]
    c = get(run_checks([col("D", "date", "date", format="DD/MM/YYYY")], rows(*data)), "type_cast", "D")
    assert c.passed and c.failed == 1


def test_not_empty():
    res = run_checks([col("S", "marks", "integer")], rows({"S": "4"}, {"S": " "}, {}))
    c = get(res, "not_empty", "S")
    assert not c.passed and c.failed == 2 and c.checked == 3


def test_id_present():
    res = run_checks([col("A")], rows({"A": "x"}))
    assert not get(res, "id_present").passed
    assert not [r for r in res if r.check in ("id_unique", "id_not_empty")]  # only reported with an ID


def test_id_must_be_unique_and_names_the_repeating_row():
    data = rows({"Roll": "1", "Sec": "A"}, {"Roll": "2", "Sec": "A"}, {"Roll": "1", "Sec": "C"})
    res = run_checks([col("Roll", "student_id", pid=True), col("Sec", "section")], data)
    c = get(res, "id_unique")
    assert not c.passed and c.failed == 1 and c.sample_rows == [("f.csv", 3)]
    res = run_checks([col("Roll", "student_id", pid=True), col("Sec", "section", pid=True)], data)
    assert get(res, "id_unique").passed  # roll number + section together is unique


def test_id_compares_trimmed_values():
    data = rows({"Roll": "1"}, {"Roll": " 1 "})
    assert get(run_checks([col("Roll", "student_id", pid=True)], data), "id_unique").failed == 1


def test_empty_id_is_counted_once_and_left_out_of_unique():
    data = rows({"Roll": ""}, {"Roll": ""}, {"Roll": "1"})
    res = run_checks([col("Roll", "student_id", pid=True)], data)
    assert get(res, "id_not_empty").failed == 2
    u = get(res, "id_unique")
    assert u.passed and u.checked == 1


def test_samples_are_lowest_first_and_capped_at_ten():
    data = [RawRow("b.csv", i, {"N": "x"}) for i in range(1, 20)] + [RawRow("a.csv", 5, {"N": "x"})]
    c = get(run_checks([col("N", "marks", "integer")], data), "type_cast", "N")
    assert c.sample_rows[0] == ("a.csv", 5) and len(c.sample_rows) == 10


def test_check_order_is_column_order_then_table():
    res = run_checks([col("B", "marks", "integer", pid=True), col("A", "date", "date", format="DD/MM/YYYY")],
                     rows({"A": "01/01/2026", "B": "1"}))
    assert [(r.check, r.column) for r in res] == [
        ("column_exists", "B"), ("type_cast", "B"), ("leading_zeros", "B"), ("not_empty", "B"),
        ("column_exists", "A"), ("type_cast", "A"), ("date_ambiguous", "A"), ("not_empty", "A"),
        ("id_present", None), ("id_not_empty", None), ("id_unique", None)]


def test_failure_rate_is_zero_when_nothing_was_checked():
    c = get(run_checks([col("N", "marks", "integer", empty=True)], rows({"N": ""})), "type_cast", "N")
    assert c.checked == 0 and c.failure_rate == 0.0 and c.passed


def test_judgement_and_data_checks_are_separate():
    assert not DATA_CHECKS & JUDGEMENT_CHECKS
    res = run_checks([col("Roll", "student_id", "integer", pid=True)], rows({"Roll": "007"}))
    assert {r.check for r in failing(res)} == {"leading_zeros"}
    assert not failing(res, DATA_CHECKS)
