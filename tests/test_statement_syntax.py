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


def test_generated_column_keeps_expression_storage_and_type_length():
    sql = (
        "CREATE TABLE products (name VARCHAR(32), slug VARCHAR(32) "
        "GENERATED ALWAYS AS (TOLOWER(name)) STORED COMMENT 'search key')"
    )
    node = round_trip(sql)
    assert isinstance(node, exp.Create)
    assert isinstance(node.find(exp.ComputedColumnConstraint).this, exp.Lower)
    assert node.sql("odps") == sql


def test_object_table_keeps_storage_location():
    sql = (
        "CREATE OBJECT TABLE IF NOT EXISTS p.s.photos "
        "WITH SERDEPROPERTIES ('role'='reader') LOCATION 'oss://example.invalid/photos/'"
    )
    node = round_trip(sql)
    assert statement_kind(node) is StatementKind.DDL
    assert node.find(exp.LocationProperty).name == "oss://example.invalid/photos/"
    assert node.sql("odps") == sql


def test_managed_iceberg_keeps_connection_options_and_partition_transforms():
    sql = (
        "CREATE OR REPLACE ICEBERG TABLE p.s.events (id BIGINT, region STRING, ts TIMESTAMP) "
        "PARTITIONED BY (BUCKET(8, id), TRUNCATE(6, region) AS region_key, YEAR(ts)) "
        "WITH CONNECTION `sample_oss` "
        "OPTIONS (location = 'oss://example.invalid/events/', format_version = 1 + 1) LIFECYCLE 14"
    )
    node = round_trip(sql)
    assert isinstance(node, exp.Create) and node.args["replace"]
    assert node.find(exp.IcebergProperty) is not None
    assert (
        node.find(exp.PartitionedByProperty).this.expressions[1].alias == "region_key"
    )
    assert node.sql("odps") == sql


@pytest.mark.parametrize("sql", ["CREATE ICEBERG TABLE events", "CREATE ICEBERG TABLE events ()"])
def test_managed_iceberg_requires_column_definitions(sql):
    with pytest.raises(ParseError):
        parse_one(sql, read="odps")


@pytest.mark.parametrize(
    "action",
    [
        "ADD PARTITION FIELDS YEAR(ts) AS event_year, BUCKET(4, id)",
        "DROP PARTITION FIELDS event_year, BUCKET(4, id)",
        "REPLACE PARTITION FIELDS event_year WITH MONTH(ts) AS event_month",
        "SET OPTIONS (comment = 'new', keep_versions = 3 + 1)",
        "DROP OPTIONS (comment, keep_versions)",
        "PARTITION(ds = '20261203') SET PARTITIONPROPERTIES ('label'='current')",
        "CHANGE COLUMN payload.old_field new_field JSON",
        "CHANGE COLUMNS (old_id id BIGINT, old_name name STRING COMMENT 'name')",
        "ADD COLUMNS (payload.new_field JSON)",
        "PARTITION(ds = '20261203') REBUILD BLOOMFILTER INDEX idx AUTO",
        "CREATE OR REPLACE BRANCH audit AS OF VERSION 3 RETAIN 5 DAYS WITH SNAPSHOT RETENTION 10 SNAPSHOTS 2 DAYS",
        "DROP TAG IF EXISTS audit",
    ],
)
def test_alter_table_keeps_actions_and_arguments(action):
    sql = f"ALTER TABLE p.s.events {action}"
    node = round_trip(sql)
    assert isinstance(node, exp.Alter)
    assert statement_kind(node) is StatementKind.DDL
    assert node.sql("odps") == sql


@pytest.mark.parametrize(
    ("sql", "kind"),
    [
        (
            "CREATE TABLE events (id BIGINT) INTO 2 SHARDS HUBLIFECYCLE 5",
            StatementKind.DDL,
        ),
        (
            "CREATE BLOOMFILTER INDEX event_id ON TABLE events FOR COLUMNS (id) "
            "IDXPROPERTIES ('numitems'='2000')",
            StatementKind.DDL,
        ),
        (
            "CREATE MODEL ranking WITH VERSION v1 INPUT (item BIGINT) "
            "OPTIONS (location = 'oss://example.invalid/model/')",
            StatementKind.DDL,
        ),
        ("DROP MODEL IF EXISTS p.s.ranking", StatementKind.DDL),
        ("DESCRIBE MODEL p.s.ranking WITH VERSION v1", StatementKind.DQL),
        ("SHOW VERSIONS FOR MODEL p.s.ranking LIKE 'v*'", StatementKind.DQL),
        (
            "CREATE TASK nightly SCHEDULE = '0 0 * * *' WHEN 1 = 1 AS SELECT 1",
            StatementKind.DDL,
        ),
        (
            "CREATE VIEW region_events(@value ANY, @events TABLE (region STRING, * ANY)) "
            "AS SELECT * FROM @events WHERE region = @value",
            StatementKind.DDL,
        ),
        (
            "CREATE MATERIALIZED VIEW totals DISABLE REWRITE PARTITIONED BY (region) "
            "AS SELECT region FROM events",
            StatementKind.DDL,
        ),
    ],
)
def test_additional_ddl_and_metadata_statements_round_trip(sql, kind):
    node = round_trip(sql)
    assert statement_kind(node) is kind
    assert node.sql("odps") == sql


def test_external_table_resource_stays_a_resource_literal():
    node = round_trip(
        "CREATE EXTERNAL TABLE events (id BIGINT) STORED BY 'demo.Reader' "
        "LOCATION 'oss://example.invalid/events/' USING 'reader-demo.jar'"
    )
    assert "USING 'reader-demo.jar'" in node.sql("odps")


@pytest.mark.parametrize(
    "opening, closing", [("/*+", "*/"), ("/* +", "*/"), ("/ * +", "* /")]
)
def test_query_hints_keep_their_position_and_join_target(opening, closing):
    node = round_trip(
        f"SELECT {opening} MAPJOIN(d) {closing} f.id FROM events f JOIN dim d ON f.id = d.id"
    )
    assert node.args["hint"].expressions[0].name == "MAPJOIN"
    assert node.sql("odps").startswith("SELECT /*+ MAPJOIN(d) */")


def test_hint_like_text_inside_strings_stays_literal():
    node = round_trip("SELECT '/ * + demo * /' AS text")
    assert node.expressions[0].this.name == "/ * + demo * /"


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


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT p:f(1)",
        "SELECT p:s:f(1)",
        "SELECT x FROM t LATERAL VIEW `p`:`f`(a) v AS x",
    ],
)
def test_colon_qualified_functions_keep_qualifiers(sql):
    node = round_trip(sql)
    function = node.find(exp.Anonymous)
    assert function.name == "f"
    assert [part.name for part in function.args["qualifiers"]] == (
        ["p", "s"] if ":s:" in sql else ["p"]
    )
    assert node.sql("odps") == sql


def test_cluster_by_keeps_unparenthesized_expression():
    sql = "INSERT OVERWRITE TABLE t SELECT a FROM s CLUSTER BY HASH(a) % 8"
    node = round_trip(sql)
    assert isinstance(node.expression.args["cluster"].expressions[0].this, exp.Mod)
    assert node.sql("odps") == sql


def test_native_at_variables_preserve_prefix():
    sql = "SELECT @x AS value FROM @input"
    assert round_trip(sql).sql("odps") == sql


def test_update_evolve_columns_is_dml():
    sql = "UPDATE p.s.t AS a EVOLVE COLUMNS SET v = '3' WHERE a.id = 2"
    node = round_trip(sql)
    assert node.sql("odps") == sql
    assert statement_kind(node) is StatementKind.DML


def test_update_from_keeps_target_source_assignments_and_predicate():
    node = round_trip(
        "UPDATE p.s.dst PARTITION (ds='20261203') AS d SET "
        "v = COALESCE(s.v, d.v), updated = TRUE FROM staging AS s "
        "WHERE s.id = d.id AND d.active = TRUE"
    )
    assert isinstance(node, exp.Update) and statement_kind(node) is StatementKind.DML
    assert node.this.alias == "d"
    assert node.this.args["partition"].expressions[0].right.name == "20261203"
    assert node.args["from_"].this.name == "staging"
    assert [assignment.left.name for assignment in node.expressions] == ["v", "updated"]
    assert isinstance(node.args["where"].this, exp.And)


def test_delete_keeps_partition_alias_and_subquery_predicate():
    node = round_trip(
        "DELETE FROM p.s.dst PARTITION (ds='20261203') AS d "
        "WHERE d.id IN (SELECT id FROM staging WHERE expired = TRUE)"
    )
    assert isinstance(node, exp.Delete) and statement_kind(node) is StatementKind.DML
    assert node.this.alias == "d"
    assert node.this.args["partition"].expressions[0].right.name == "20261203"
    assert isinstance(node.args["where"].this, exp.In)
    assert node.find(exp.Select).args["from_"].this.name == "staging"


@pytest.mark.parametrize(
    "sql", ["UPDATE t SET", "UPDATE t SET column_name", "DELETE t WHERE id = 1"]
)
def test_rejects_incomplete_update_and_delete(sql):
    with pytest.raises(ParseError):
        parse_one(sql, read="odps")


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
