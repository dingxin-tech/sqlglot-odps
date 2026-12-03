import pytest
from sqlglot import exp, parse_one
from sqlglot.errors import ParseError

from sqlglot_odps import (
    StatementKind,
    classify,
    classify_script,
    parse_script,
    statement_kind,
)


def test_classifies_top_level_statements_in_script_order():
    assert classify("""
        -- The semicolon inside a string does not split a statement.
        SET odps.sql.type.system.odps2=true;;
        CREATE TABLE dst LIFECYCLE 30 AS SELECT ';' AS text;
        WITH q AS (SELECT 1 AS id) INSERT INTO dst SELECT id FROM q;
        (SELECT 1 UNION ALL SELECT 2);
        TRUNCATE TABLE dst;
        /* trailing comment */
    """) == ["OTHER", "DDL", "DML", "DQL", "DDL"]


@pytest.mark.parametrize(
    ("sql", "kind"),
    [
        ("DROP TABLE t", StatementKind.DDL),
        ("UPDATE t SET id = 1", StatementKind.DML),
        ("DELETE FROM t WHERE id = 1", StatementKind.DML),
        ("LOAD DATA INPATH '/tmp/a' INTO TABLE dst", StatementKind.DML),
        ("DESC EXTENDED t", StatementKind.DQL),
        ("USE p", StatementKind.OTHER),
        ("SHOW FROBNICATE", StatementKind.UNKNOWN),
        ("arbitrary_identifier", StatementKind.UNKNOWN),
    ],
)
def test_classifies_an_existing_ast(sql, kind):
    assert statement_kind(parse_one(sql, read="odps")) is kind


def test_empty_input_and_parse_errors_are_distinct():
    assert classify("; /* comment only */ ;") == []
    with pytest.raises(ParseError):
        classify("SELECT 1; INSERT INTO;")


def test_script_keeps_settings_with_the_query_and_has_one_kind():
    sql = """
        SET odps.sql.type.system.odps2=true;
        SET odps.sql.submit.mode=script;
        SELECT ';' AS id;
    """
    script = parse_script(sql)
    assert isinstance(script, exp.Block)
    assert [statement.key for statement in script.expressions] == [
        "set",
        "set",
        "select",
    ]
    rendered = script.sql("odps")
    assert rendered.endswith(";")
    assert parse_script(rendered) == script
    assert classify_script(sql) is StatementKind.DQL
    assert statement_kind(parse_one(sql, read="odps")) is StatementKind.DQL


@pytest.mark.parametrize(
    ("sql", "kind"),
    [
        ("SET odps.sql.submit.mode=script; INSERT INTO dst SELECT 1;", "DML"),
        ("SET odps.sql.submit.mode=script; CREATE TABLE dst (id BIGINT);", "DDL"),
        ("SET odps.sql.submit.mode=script; SELECT 1; SELECT 2;", "DQL"),
        (
            "SET odps.sql.submit.mode=script; SELECT 1; INSERT INTO dst SELECT 2;",
            "MIXED",
        ),
        ("SET odps.sql.submit.mode=script; SELECT 1; SHOW FROBNICATE;", "UNKNOWN"),
        ("SET odps.sql.submit.mode=script;", "OTHER"),
        ("; /* comment */ ;", "UNKNOWN"),
    ],
)
def test_classifies_one_script_by_its_statement_kinds(sql, kind):
    assert classify_script(sql).value == kind


def test_script_preserves_parse_errors():
    with pytest.raises(ParseError):
        classify_script("SET odps.sql.submit.mode=script; SELECT FROM t;")
