import pytest

from burrow.query.sql_completion import JsonField
from burrow.query.sql_diagnostics import diagnose_sql

misspelled_messages = "messages".replace("ss", "s", 1)


@pytest.mark.parametrize(
    ("sql", "reported", "replacement"),
    [
        ("SELECT routng_key FROM messages", "routng_key", "routing_key"),
        ("SELECT m.routng_key FROM messages AS m", "routng_key", "routing_key"),
        ("SELECT * FROM " + misspelled_messages, misspelled_messages, "messages"),  # noqa: S608
        ("SELECT counnt(*) FROM messages", "counnt", "count"),
        ('SELECT "routng_key" FROM messages', '"routng_key"', '"routing_key"'),
        ("SELECT 'é 😀', routng_key FROM messages", "routng_key", "routing_key"),
        ("-- first\r\nSELECT\r\n   routng_key FROM messages", "routng_key", "routing_key"),
    ],
)
def test_reports_precise_binding_ranges(sql, reported, replacement):
    (issue,) = diagnose_sql(sql)
    assert sql[issue.start : issue.end] == reported
    assert issue.replacement == replacement
    assert not issue.warning


def test_comments_and_literals_do_not_split_statements():
    sql = "-- ; ignored\nSELECT ';'; /* ; */ SELECT bad FROM messages; SELECT"
    issues = diagnose_sql(sql)
    assert [sql[issue.start : issue.end] for issue in issues] == ["bad", "SELECT"]
    assert not any(issue.replacement for issue in issues)
    (unfinished,) = diagnose_sql("/* unfinished")
    assert unfinished.start == 0


def test_prepare_checks_runtime_failures_without_running_them():
    assert diagnose_sql("SELECT error('execution would fail')") == ()
    assert diagnose_sql("SELECT CAST('execution would fail' AS INTEGER)") == ()
    assert diagnose_sql("SELECT sum(i) FROM range(10000000000) t(i)") == ()


def test_diagnostics_block_external_io_and_redact_engine_details(tmp_path):
    input_path = tmp_path / "private_input.csv"
    input_path.write_text("value\nprivate contents\n")
    target = tmp_path / "output.csv"
    checks = diagnose_sql(
        f"SELECT * FROM read_csv('{input_path}'); COPY (SELECT 1) TO '{target}'"  # noqa: S608 - test inputs
    )
    assert len(checks) == 2
    assert "blocked" in checks[0].message
    assert "SELECT statements only" in checks[1].message
    assert str(input_path) not in str(checks)
    assert "private contents" not in str(checks)
    assert not target.exists()


def test_missing_literal_paths_warn_against_the_matching_masked_sample():
    fields = (JsonField("payload_json", ("items", "0", "seen")),)
    sql = (
        "SELECT payload_json->>'$.items[0].seen', payload_json->>'$.items[0].missing', "
        "json_extract(payload_json, '/items/0/missing'), headers->>'/unknown', "
        "payload_json->>'$.items[*].unknown' FROM messages"
    )
    issues = diagnose_sql(sql, fields)
    assert [sql[issue.start : issue.end] for issue in issues] == [
        "'$.items[0].missing'",
        "'/items/0/missing'",
    ]
    assert all(issue.warning and issue.replacement is None for issue in issues)
    assert not diagnose_sql(sql)
