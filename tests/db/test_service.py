"""End-to-end tests against a real PostgreSQL. Each one sets up its own small dataset."""
from __future__ import annotations

import threading

import psycopg
import pytest

from tests.db.conftest import GV, SR, col

PROBLEM = "application/problem+json"


# --------------------------------------------------------------------------- keeping school groups apart

@pytest.mark.parametrize("method, path", [
    ("get", "/datasets/{ds}/versions"), ("get", "/datasets/{ds}/versions/1"), ("get", "/datasets/{ds}/rows"),
    ("get", "/datasets/{ds}/rejected?version=1"), ("get", "/suggestions/{sid}"), ("get", "/jobs/{job}"),
    ("post", "/datasets/{ds}/builds"), ("post", "/suggestions/{sid}/approve"), ("post", "/joins/check"),
    ("post", "/datasets/{ds}/versions/1/activate"),
])
def test_another_groups_key_always_gets_404(gv, sr, add_rows, method, path):
    ds = add_rows(GV, [{"Code": "A"}])
    res = gv.suggest(ds, [col("Code", "student_id", pid=True)])
    job = gv.build(ds, res["version"])
    p = path.format(ds=ds, sid=res["suggestion_id"], job=job["job_id"])
    url = f"/v1/tenants/{GV}{p}"
    r = getattr(sr.c, method)(url, headers={"X-Api-Key": sr.key}, **({"json": {}} if method == "post" else {}))
    assert r.status_code == 404 and r.headers["content-type"].startswith(PROBLEM)
    assert ds not in r.text  # nothing about the other group's data leaks into the message


def test_same_dataset_name_in_two_groups_stays_separate(gv, sr, add_rows):
    ds = add_rows(GV, [{"Code": "G1"}, {"Code": "G2"}])
    add_rows(SR, [{"Code": "S1"}], name=ds)
    gv.build(ds, gv.suggest(ds, [col("Code", "student_id", pid=True)])["version"])
    sr.build(ds, sr.suggest(ds, [col("Code", "student_id", pid=True)])["version"])
    assert [r["student_id"] for r in gv.all(ds)] == ["G1", "G2"]
    assert [r["student_id"] for r in sr.all(ds)] == ["S1"]


def test_missing_key_is_401(gv):
    r = gv.c.get(f"/v1/tenants/{GV}/datasets/x/versions")
    assert r.status_code == 401 and r.headers["content-type"].startswith(PROBLEM)


# --------------------------------------------------------------------------- names from client data

def test_hostile_names_do_no_harm(gv, add_rows, db_url):
    evil_col = 'marks; DROP TABLE raw_records; --'
    evil_id = 'x"); DROP TABLE suggestions; --'
    ds = add_rows(GV, [("f'; DROP TABLE dataset_versions; --.csv", i, {evil_id: f"S{i}", evil_col: str(i)})
                       for i in range(1, 4)])
    res = gv.suggest(ds, [col(evil_id, "student_id", pid=True), col(evil_col, "marks", "integer")])
    assert res["decision"] == "approved"
    job = gv.build(ds, res["version"])
    assert job["status"] == "succeeded" and job["rows_loaded"] == 3
    assert [r["marks"] for r in gv.all(ds)] == [1, 2, 3]
    with psycopg.connect(db_url) as conn:
        for table in ("raw_records", "suggestions", "dataset_versions"):
            conn.execute(f"SELECT 1 FROM {table} LIMIT 1")  # all still there


def test_path_values_are_never_sql(gv):
    r = gv.get("/datasets/x';DROP TABLE raw_records;--/rows")
    assert r.status_code == 404


# --------------------------------------------------------------------------- suggestions and versions

def test_review_then_approve_flow(gv, add_rows):
    ds = add_rows(GV, [{"Roll": "001", "Sec": "A", "M": "40"}, {"Roll": "001", "Sec": "B", "M": "AB"},
                       {"Roll": "002", "Sec": "A", "M": "38"}])
    cols = [col("Roll", "student_id", "integer", pid=True), col("Sec", "section"),
            col("M", "marks", "integer", empty=True)]
    res = gv.suggest(ds, cols)
    assert res["decision"] == "needs_review" and res["version"] is None
    failing = {(c["check"], c["column"]) for c in res["checks"] if not c["passed"]}
    assert failing == {("leading_zeros", "Roll"), ("type_cast", "M"), ("id_unique", None)}

    # Fixing only the type: the ID still repeats, so nothing is saved.
    r = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"columns": [{"source_name": "Roll", "type": "text"}]})
    assert r.status_code == 409 and r.headers["content-type"].startswith(PROBLEM)
    assert r.json()["result"]["decision"] == "needs_review"
    assert gv.get(f"/datasets/{ds}/versions").status_code == 404

    done = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {"approved_by": "principal", "columns": [
        {"source_name": "Roll", "type": "text"}, {"source_name": "Sec", "part_of_id": True},
        {"source_name": "M", "empty_values": ["AB"]}]}).json()
    assert done["decision"] == "approved" and done["version"] == 1 and done["change_type"] == "first_version"
    assert gv.get(f"/suggestions/{res['suggestion_id']}").json()["version"] == 1
    again = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {})
    assert again.status_code == 409


def test_judgement_checks_are_accepted_by_a_person(gv, add_rows):
    ds = add_rows(GV, [{"Roll": "007"}])
    res = gv.suggest(ds, [col("Roll", "student_id", "integer", pid=True)])
    assert res["decision"] == "needs_review"
    assert gv.post(f"/suggestions/{res['suggestion_id']}/approve", {}).json()["decision"] == "approved"


def test_versions_count_up_never_change_and_identical_designs_reuse_the_number(gv, add_rows, db_url):
    ds = add_rows(GV, [{"Code": f"S{i}", "M": str(i), "Score": str(i)} for i in range(1, 6)])
    base = [col("Code", "student_id", pid=True), col("M", "marks", "integer")]
    assert gv.suggest(ds, base)["version"] == 1
    assert gv.suggest(ds, base)["version"] == 1  # same design: no new version
    renamed = [col("Code", "student_id", pid=True), col("Score", "marks", "integer")]
    r = gv.suggest(ds, renamed)
    assert (r["version"], r["change_type"]) == (2, "column_renamed")
    detail = gv.get(f"/datasets/{ds}/versions/1").json()
    assert [c["source_name"] for c in detail["columns"]] == ["Code", "M"]
    with psycopg.connect(db_url) as conn, pytest.raises(psycopg.errors.RaiseException):
        conn.execute("UPDATE dataset_versions SET change_type = 'other' WHERE dataset = %s", (ds,))


def test_changing_the_id_needs_a_person(gv, add_rows):
    ds = add_rows(GV, [{"Code": f"S{i}", "Sec": "A"} for i in range(3)])
    gv.suggest(ds, [col("Code", "student_id", pid=True), col("Sec", "section")])
    r = gv.suggest(ds, [col("Code", "student_id", pid=True), col("Sec", "section", pid=True)])
    assert r["decision"] == "needs_review" and r["version"] is None


def test_suggestion_naming_a_column_no_row_has_is_rejected(gv, add_rows):
    ds = add_rows(GV, [{"Code": "A"}])
    r = gv.suggest(ds, [col("Code", "student_id", pid=True), col("Nope", "other", empty=True)])
    assert r["decision"] == "rejected"


def test_saving_the_same_design_at_the_same_time_makes_one_version(gv, add_rows):
    ds = add_rows(GV, [{"Code": f"S{i}"} for i in range(50)])
    versions = []

    def go():
        versions.append(gv.suggest(ds, [col("Code", "student_id", pid=True)])["version"])

    threads = [threading.Thread(target=go) for _ in range(6)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert set(versions) == {1}
    assert len(gv.get(f"/datasets/{ds}/versions").json()["versions"]) == 1


# --------------------------------------------------------------------------- builds

def test_build_counts_reasons_and_rebuild(gv, add_rows):
    # The design is approved on clean data; then a new file arrives with problems in it.
    ds = add_rows(GV, [{"Code": f"T{i}", "M": str(i)} for i in range(1, 101)])
    v = gv.suggest(ds, [col("Code", "student_id", pid=True), col("M", "marks", "integer")])["version"]
    add_rows(GV, [("z_later.csv", 1, {"Code": "S1", "M": "5"}), ("z_later.csv", 2, {"Code": "S2", "M": "x"}),
                  ("z_later.csv", 3, {"Code": " ", "M": "3"}), ("z_later.csv", 4, {"Code": "T1", "M": "4"})], name=ds)
    first = gv.build(ds, v)
    second = gv.build(ds, v)
    for job in (first, second):
        assert (job["rows_received"], job["rows_loaded"], job["rows_rejected"]) == (104, 101, 3)
    rejected = gv.all(ds, "rejected", version=v)
    assert [(i["source_file"], i["source_row"], i["column"], i["value"], i["reason"]) for i in rejected] == [
        ("z_later.csv", 2, "M", "x", "cannot_convert"), ("z_later.csv", 3, "Code", "", "empty_not_allowed"),
        ("z_later.csv", 4, None, None, "duplicate_id")]
    assert len(gv.all(ds, version=v)) == 101  # rebuilding twice did not duplicate anything


def test_versions_live_side_by_side(gv, add_rows):
    ds = add_rows(GV, [{"Code": "S1", "M": "5", "House": "Red"}])
    v1 = gv.suggest(ds, [col("Code", "student_id", pid=True), col("M", "marks", "integer")])["version"]
    v2 = gv.suggest(ds, [col("Code", "student_id", pid=True), col("M", "marks", "integer"),
                         col("House", "house", empty=True)])["version"]
    gv.build(ds, v1)
    gv.build(ds, v2)
    assert "house" not in gv.all(ds, version=v1)[0]
    assert gv.all(ds, version=v2)[0]["house"] == "Red"
    assert gv.get(f"/datasets/{ds}/rows").json()["version"] == v2  # default: highest built


def test_unbuilt_version_is_409_not_built(gv, add_rows):
    ds = add_rows(GV, [{"Code": "A"}])
    v = gv.suggest(ds, [col("Code", "student_id", pid=True)])["version"]
    for path in (f"/datasets/{ds}/rows?version={v}", f"/datasets/{ds}/rejected?version={v}"):
        r = gv.get(path)
        assert r.status_code == 409 and r.json()["type"].endswith("not_built")


# --------------------------------------------------------------------------- joins

def test_join_decided_from_data_not_names(gv, add_rows):
    # Both columns are called "ID"; only the data shows the right side repeats.
    left = add_rows(GV, [{"ID": "a"}, {"ID": "b"}])
    right = add_rows(GV, [{"ID": "a", "X": "1"}, {"ID": "a", "X": "2"}, {"ID": "b", "X": "3"}])
    gv.build(left, gv.suggest(left, [col("ID", "student_id", pid=True)])["version"])
    gv.build(right, gv.suggest(right, [col("ID", "student_id", pid=True), col("X", "exam", pid=True)])["version"])
    body = gv.post("/joins/check", {"left": {"dataset": left, "column": "student_id"},
                                    "right": {"dataset": right, "column": "student_id"}}).json()
    assert body["kind"] == "one_to_many" and body["double_counts"] and body["decision"] == "unsafe"
    back = gv.post("/joins/check", {"left": {"dataset": right, "column": "student_id"},
                                    "right": {"dataset": left, "column": "student_id"}}).json()
    assert back["kind"] == "many_to_one" and not back["double_counts"] and back["decision"] == "safe"


def test_join_with_too_few_matches_is_unsafe(gv, add_rows):
    left = add_rows(GV, [{"ID": f"s{i}"} for i in range(10)])
    right = add_rows(GV, [{"ID": f"s{i}"} for i in range(9)])
    for ds in (left, right):
        gv.build(ds, gv.suggest(ds, [col("ID", "student_id", pid=True)])["version"])
    body = gv.post("/joins/check", {"left": {"dataset": left, "column": "student_id"},
                                    "right": {"dataset": right, "column": "student_id"}}).json()
    assert body["match_rate"] == pytest.approx(0.9) and body["decision"] == "unsafe"


# --------------------------------------------------------------------------- bonus: activation

def test_activation_switches_and_rolls_back(gv, add_rows):
    ds = add_rows(GV, [{"Code": f"S{i}", "M": str(i)} for i in range(1, 6)])
    v1 = gv.suggest(ds, [col("Code", "student_id", pid=True), col("M", "marks", "integer")])["version"]
    v2 = gv.suggest(ds, [col("Code", "student_id", pid=True), col("M", "marks", "decimal")])["version"]
    assert gv.post(f"/datasets/{ds}/versions/{v1}/activate").json()["active_version"] == v1
    assert gv.post(f"/datasets/{ds}/versions/{v2}/activate").json()["active_version"] == v2  # builds v2 too
    assert gv.get(f"/datasets/{ds}/rows").json()["version"] == v2
    assert gv.post(f"/datasets/{ds}/versions/{v2}/rollback").json()["active_version"] == v1
    assert gv.get(f"/datasets/{ds}/rows").json()["version"] == v1
    assert gv.post(f"/datasets/{ds}/versions/{v2}/rollback").status_code == 409  # v2 isn't active now


def test_activation_refused_when_rows_would_be_lost(gv, add_rows):
    # 1 bad value in 1,000 passes the check (0.1%), but that row can't load under the new design.
    ds = add_rows(GV, [{"Code": f"S{i}", "M": "x" if i == 7 else str(i)} for i in range(1, 1001)])
    v1 = gv.suggest(ds, [col("Code", "student_id", pid=True), col("M", "marks")])["version"]
    res = gv.suggest(ds, [col("Code", "student_id", pid=True), col("M", "marks", "integer")])
    assert res["decision"] == "needs_review" and res["change_type"] == "other"
    v2 = gv.post(f"/suggestions/{res['suggestion_id']}/approve", {}).json()["version"]
    gv.post(f"/datasets/{ds}/versions/{v1}/activate")
    r = gv.post(f"/datasets/{ds}/versions/{v2}/activate")
    assert r.status_code == 409 and r.json()["rows_lost"] == 1
    assert gv.get(f"/datasets/{ds}/rows").json()["version"] == v1  # readers stay on v1
