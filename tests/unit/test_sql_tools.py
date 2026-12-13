import pytest

from burrow.query.engine import QueryError, run_query
from burrow.query.sql_tools import explain_sql, format_sql, query_target


def test_target_picks_statement_with_literals_and_comment_delimiters():
    sql = "SELECT ';';\r\n-- semicolon ;\r\nSELECT 42;"
    first = query_target(sql, 8, (8, 8))
    assert first and first.sql == "SELECT ';'"
    second = query_target(sql, sql.index("42"), (0, 0))
    assert second and second.sql == "-- semicolon ;\r\nSELECT 42"
    assert second.describe(sql, "\r\n") == "Statement · lines 2–3"
    mark = sql.index("SELECT 42")
    selected = query_target(sql, 0, (len(sql), mark))
    assert selected and selected.selected and selected.sql == "SELECT 42;"
    assert selected.describe(sql, "\r\n") == "Selection · line 3, cols 1–10"
    one_line = "SELECT 1; SELECT 2"
    assert query_target(one_line, 13, (0, 0)).describe(one_line, "\n") == (
        "Statement · line 1, cols 11–18"
    )


def test_formatter_is_idempotent_and_preserves_comments_literals_and_results():
    sql = (
        "select ' FROM x ; -- ' as \"where\" /* Keep this comment */ "
        'from (select 1) where true order by "where"; -- select\r\n'
    )
    formatted = format_sql(sql, "\r\n")
    assert formatted.startswith("select ")
    assert "\r\nwhere" in formatted
    assert "/* Keep this comment */" in formatted
    assert "' FROM x ; -- '" in formatted
    assert formatted.endswith("; -- select\r\n")
    assert format_sql(formatted, "\r\n") == formatted
    assert run_query([], sql).rows == run_query([], formatted).rows
    assert run_query([], format_sql("select 1 as timestamp", "\n")).columns == ("timestamp",)


def test_formatter_rejects_invalid_sql_without_returning_partial_edits():
    with pytest.raises(QueryError, match="syntax"):
        format_sql("select 1; select (", "\n")
    assert format_sql("-- untouched", "\n") == "-- untouched"


def test_explain_plans_queries_that_would_fail_at_runtime():
    plan = explain_sql("SELECT error('must not run')")
    assert "Projection" in plan
    assert "Dummy Scan" in plan


@pytest.mark.parametrize(
    "sql", ["EXPLAIN ANALYZE SELECT 1", "SELECT 1; SELECT 2", "CREATE TABLE sample (n INT)"]
)
def test_explain_rejects_nonselect_and_multiple_statements(sql):
    with pytest.raises(QueryError, match="one SELECT"):
        explain_sql(sql)
