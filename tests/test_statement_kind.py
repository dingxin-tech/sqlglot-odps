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


def test_script_keeps_typed_variables_and_nested_if_branches():
    sql = """
        SET odps.sql.submit.mode=script;
        SET odps.example.resources=a,b;
        @flag BOOLEAN := TRUE;
        @rows TABLE (id BIGINT, note STRING);
        IF (@flag) BEGIN
          @rows := SELECT 1, 'BEGIN; END';
          IF (@flag) @flag := FALSE; ELSE @flag := TRUE;
        END ELSE @rows := SELECT 2, 'other';
        SELECT * FROM @rows;
    """
    script = parse_script(sql)
    assert [statement_kind(node) for node in script.expressions] == ["OTHER"] * 5 + [
        "DQL"
    ]
    assert len(list(script.find_all(exp.IfBlock))) == 2
    assert script.expressions[1].expressions[0].this.expression.name == "a,b"
    assert parse_script(script.sql("odps")) == script


def test_set_empty_value_and_comments_keep_statement_boundaries():
    script = parse_script("SET odps.example.empty=; -- extra ;\nSELECT 'a;b';")
    assert len(script.expressions) == 2
    assert parse_script(script.sql("odps")) == script
    assert statement_kind(script) is StatementKind.DQL


def test_set_keeps_dotted_configuration_value():
    script = parse_script("SET odps.example.handler=demo.reader.Handler; SELECT 1;")
    assignment = script.expressions[0].expressions[0].this
    assert assignment.expression.name == "demo.reader.Handler"
    assert parse_script(script.sql("odps")) == script


def test_sql_function_body_and_following_query_are_distinct_statements():
    script = parse_script(
        "CREATE SQL FUNCTION add_one(@x BIGINT) RETURNS @result BIGINT AS BEGIN "
        "@result := @x + 1; END; SELECT add_one(3);"
    )
    assert [statement_kind(node) for node in script.expressions] == ["DDL", "DQL"]
    assert script.expressions[0].expression.find(exp.Add) is not None
    assert parse_script(script.sql("odps")) == script


@pytest.mark.parametrize(
    "sql", ["BEGIN SELECT 1;", "IF (TRUE)", "IF (TRUE) SELECT 1; ELSE"]
)
def test_incomplete_script_control_flow_raises(sql):
    with pytest.raises(ParseError):
        parse_script(sql)
