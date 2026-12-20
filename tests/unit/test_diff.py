from app.domain.diff import change_type, needs_person, same_design


def c(name, meaning="other", typ="text", empty=True, pid=False, **kw):
    return {"source_name": name, "meaning": meaning, "type": typ, "can_be_empty": empty, "part_of_id": pid, **kw}


BASE = [c("Code", "student_id", empty=False, pid=True), c("Marks", "marks", "integer")]


def test_first_version():
    assert change_type(None, BASE) == "first_version"
    assert needs_person(None, BASE) == []


def test_identical_design_is_no_change_even_if_confidence_differs():
    other = [dict(x, confidence=0.1) for x in BASE]
    assert change_type(BASE, other) is None and same_design(BASE, other)


def test_column_added():
    assert change_type(BASE, BASE + [c("House", "house")]) == "column_added"
    assert needs_person(BASE, BASE + [c("House", "house")]) == []


def test_type_widened_integer_to_decimal():
    new = [BASE[0], c("Marks", "marks", "decimal")]
    assert change_type(BASE, new) == "type_widened"
    assert needs_person(BASE, new) == []


def test_narrowing_is_other_and_needs_a_person():
    old = [BASE[0], c("Marks", "marks", "decimal")]
    assert change_type(old, BASE) == "other"
    assert needs_person(old, BASE)


def test_column_renamed():
    new = [BASE[0], c("Score", "marks", "integer")]
    assert change_type(BASE, new) == "column_renamed"
    assert needs_person(BASE, new) == []


def test_renamed_id_column_keeps_the_id():
    new = [c("Roll", "student_id", empty=False, pid=True), BASE[1]]
    assert change_type(BASE, new) == "column_renamed"
    assert needs_person(BASE, new) == []


def test_rename_with_different_type_is_other():
    assert change_type(BASE, [BASE[0], c("Score", "marks", "decimal")]) == "other"


def test_removing_an_optional_column_is_automatic():
    assert change_type(BASE, [BASE[0]]) == "column_removed"
    assert needs_person(BASE, [BASE[0]]) == []


def test_removing_a_required_column_needs_a_person():
    old = BASE + [c("DOB", "date_of_birth", "date", empty=False, format="DD-MM-YYYY")]
    assert change_type(old, BASE) == "column_removed"
    assert any("can't be empty" in r for r in needs_person(old, BASE))


def test_changing_the_id_needs_a_person():
    new = [BASE[0], c("Marks", "marks", "integer", pid=True)]
    assert change_type(BASE, new) == "other"
    assert any("ID" in r for r in needs_person(BASE, new))


def test_adding_an_id_column_needs_a_person_even_as_an_add():
    new = BASE + [c("Section", "section", empty=False, pid=True)]
    assert change_type(BASE, new) == "column_added"
    assert any("ID" in r for r in needs_person(BASE, new))


def test_empty_values_are_part_of_the_design():
    new = [BASE[0], c("Marks", "marks", "integer", empty_values=["AB"])]
    assert change_type(BASE, new) == "other"
