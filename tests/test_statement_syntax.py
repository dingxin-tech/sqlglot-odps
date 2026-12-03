import pytest
from sqlglot import exp, parse_one
from sqlglot.errors import ParseError

from sqlglot_odps import StatementKind, statement_kind


def round_trip(sql):
    node = parse_one(sql, read="odps")
    assert parse_one(node.sql("odps"), read="odps") == node
    return node


def test_shared_source_and_multiple_insert_targets_remain_in_one_statement():
    sql = """
        WITH q AS (SELECT id FROM raw_source)
        FROM q JOIN dim d ON q.id = d.id
        INSERT OVERWRITE TABLE positive PARTITION (ds = '20260101') IF NOT EXISTS
        SELECT q.id WHERE q.id > 0
        INSERT INTO TABLE nonpositive WHERE q.id <= 0 SELECT d.id
    """
    node = round_trip(sql)
    assert statement_kind(node) is StatementKind.DML
    assert isinstance(node, exp.MultitableInserts)
    assert [branch.this.name for branch in node.expressions] == [
        "positive",
        "nonpositive",
    ]
    assert isinstance(node.args["source"], exp.From)
    assert node.expressions[0].args["exists"]
    assert (
        node.expressions[0].this.args["partition"].expressions[0].right.this
        == "20260101"
    )
    assert node.expressions[1].expression.args["where"] is not None
    assert [table.name for table in node.find_all(exp.Table)] == [
        "positive",
        "nonpositive",
        "q",
        "dim",
        "raw_source",
    ]
    assert "IF NOT EXISTS" in node.sql("odps")


def test_from_first_query_preserves_filter_and_is_dql():
    node = round_trip("FROM src WHERE id > 0 SELECT id")
    assert node.sql("odps") == "SELECT id FROM src WHERE id > 0"
    assert statement_kind(node) is StatementKind.DQL


@pytest.mark.parametrize(
    "sql", ["FROM src", "FROM src INSERT INTO dst", "INSERT INTO dst"]
)
def test_rejects_missing_insert_or_query_body(sql):
    with pytest.raises(ParseError):
        parse_one(sql, read="odps")


@pytest.mark.parametrize("verb", ["UPDATE", "DELETE FROM"])
def test_partition_is_part_of_write_target(verb):
    body = " SET v = 3" if verb == "UPDATE" else ""
    node = round_trip(
        f"{verb} p.s.dst PARTITION (ds='20260101') AS a{body} WHERE a.id = 2"
    )
    assert isinstance(node.this.args["partition"], exp.Partition)
    assert node.this.alias == "a"
    assert statement_kind(node) is StatementKind.DML


def test_truncate_keeps_partition_and_selected_columns():
    node = round_trip("TRUNCATE TABLE dst PARTITION (ds='20260101') COLUMNS (v, w)")
    assert isinstance(node, exp.TruncateTable)
    assert statement_kind(node) is StatementKind.DDL
    assert (
        node.sql("odps")
        == "TRUNCATE TABLE dst PARTITION(ds = '20260101') COLUMNS (v, w)"
    )


def test_alter_add_partition_keeps_multiple_specs_under_one_add():
    node = round_trip(
        "ALTER TABLE dst ADD IF NOT EXISTS PARTITION (ds='20260101') PARTITION (ds='20260102')"
    )
    assert statement_kind(node) is StatementKind.DDL
    assert len(list(node.find_all(exp.Partition))) == 2
    assert node.sql("odps").count("ADD IF NOT EXISTS") == 1


@pytest.mark.parametrize("operation", ["ENABLE", "DISABLE"])
def test_alter_partition_lifecycle_is_ddl(operation):
    node = round_trip(
        f"ALTER TABLE dst PARTITION (ds='20260101') {operation} LIFECYCLE"
    )
    assert isinstance(node, exp.Alter)
    assert f"{operation} LIFECYCLE" in node.sql("odps")


def test_external_table_keeps_storage_format_before_table_properties():
    sql = "CREATE EXTERNAL TABLE dst (id BIGINT) STORED AS PARQUET LOCATION 'oss://example.invalid/data/' TBLPROPERTIES ('a'='b') LIFECYCLE 30"
    node = round_trip(sql)
    assert node.sql("odps") == sql


def test_auto_partition_keeps_plain_column_and_quoted_alias():
    sql = "CREATE TABLE dst (ds STRING) AUTO PARTITIONED BY (ds AS `date key`) LIFECYCLE 30"
    node = round_trip(sql)
    assert node.sql("odps") == sql


@pytest.mark.parametrize(
    "cluster", ["CLUSTERED BY AUTO", "RANGE CLUSTERED BY AUTO (id DESC) INTO 4 BUCKETS"]
)
def test_clustered_by_auto_is_preserved(cluster):
    sql = f"CREATE TABLE dst (id BIGINT) {cluster}"
    node = round_trip(sql)
    assert node.sql("odps") == sql


@pytest.mark.parametrize(
    "sql",
    [
        "SHOW TABLES FROM my_schema LIKE 'e*'",
        "SHOW PARTITIONS p.s.t PARTITION(ds = '20260101')",
        "SHOW CREATE MATERIALIZED VIEW p.s.mv",
        "SHOW TBLPROPERTIES p.s.t ('transactional')",
        "EXPLAIN WITH q AS (SELECT 1 AS id) SELECT id FROM q",
        "EXPLAIN SELECT id FROM src",
    ],
)
def test_metadata_queries_parse_and_classify(sql):
    node = round_trip(sql)
    assert statement_kind(node) is StatementKind.DQL
    assert node.sql("odps") == sql


def test_qualify_stays_in_maxcompute_query():
    sql = "SELECT id FROM t QUALIFY ROW_NUMBER() OVER (PARTITION BY k ORDER BY ts DESC) = 1"
    assert round_trip(sql).sql("odps") == sql


def test_named_struct_fields_are_retained():
    sql = "SELECT STRUCT(id AS `key id`, v AS value) FROM t"
    assert round_trip(sql).sql("odps") == sql


def test_native_at_variables_preserve_prefix():
    sql = "SELECT @x AS value FROM @input"
    assert round_trip(sql).sql("odps") == sql


def test_update_evolve_columns_is_dml():
    sql = "UPDATE p.s.t AS a EVOLVE COLUMNS SET v = '3' WHERE a.id = 2"
    node = round_trip(sql)
    assert node.sql("odps") == sql
    assert statement_kind(node) is StatementKind.DML


def test_grant_to_user_is_other():
    sql = "GRANT SELECT ON TABLE dst TO USER user1"
    assert statement_kind(round_trip(sql)) is StatementKind.OTHER


@pytest.mark.parametrize(
    "suffix", ["VERSION AS OF 42", "TIMESTAMP BETWEEN '2026-01-01' AND '2026-01-02'"]
)
def test_time_travel_follows_the_table_alias(suffix):
    sql = f"SELECT a.id FROM p.s.t AS a {suffix} WHERE a.id > 0"
    node = round_trip(sql)
    assert isinstance(node.find(exp.Table).args["version"], exp.Version)
    assert node.sql("odps") == sql


def test_zorder_sort_is_preserved_before_limit():
    sql = "SELECT * FROM src ZORDER BY (id, ds) LIMIT 10"
    assert round_trip(sql).sql("odps") == sql


def test_temporary_ctas_stays_a_table():
    sql = "CREATE TEMPORARY TABLE dst AS SELECT * FROM src"
    node = round_trip(sql)
    assert statement_kind(node) is StatementKind.DDL
    assert node.sql("odps") == sql


def test_create_java_function_preserves_resource_types():
    sql = "CREATE TEMPORARY FUNCTION f AS 'example.F' USING JAR 'f.jar', FILE 'a.txt'"
    node = round_trip(sql)
    assert isinstance(node, exp.Create)
    assert statement_kind(node) is StatementKind.DDL
    assert node.sql("odps") == sql


@pytest.mark.parametrize(
    "sql",
    [
        "SHOW TABLES FROM",
        "SHOW DATABASES LIKE",
        "SELECT * FROM t LOCAL ORDER BY id",
        "UPDATE t SET id",
        "SELECT FROM t",
        "BEGIN; SELECT 1; END",
        "FROM src INSERT INTO dst SELECT id FROM other",
    ],
)
def test_invalid_clauses_do_not_receive_a_successful_ast(sql):
    with pytest.raises(ParseError):
        parse_one(sql, read="odps")


@pytest.mark.parametrize(
    ("sql", "kind"),
    [
        ("READ p.s.t (id) PARTITION(ds = '20260101') 10", StatementKind.DQL),
        (
            "UNLOAD FROM src OVERWRITE LOCATION 'oss://example.invalid/out' STORED AS PARQUET",
            StatementKind.DML,
        ),
        ("@input := SELECT id FROM src", StatementKind.OTHER),
    ],
)
def test_data_transfer_and_sql_variable_assignment(sql, kind):
    node = round_trip(sql)
    assert statement_kind(node) is kind
    assert node.sql("odps") == sql


def test_show_tables_like_can_use_like_as_a_bare_pattern():
    node = round_trip("SHOW TABLES LIKE")
    assert node.sql("odps") == "SHOW TABLES LIKE LIKE"
