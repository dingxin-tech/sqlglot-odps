# sqlglot-odps

A [SQLGlot](https://github.com/tobymao/sqlglot) dialect plugin for [Alibaba Cloud MaxCompute](https://www.alibabacloud.com/product/maxcompute) (formerly ODPS).

Registers the `odps` dialect via Python entry points so that SQLGlot can parse and generate MaxCompute SQL.

This is an independent community project.

## Installation

```bash
python -m pip install sqlglot-odps
```

Requires Python 3.9+ and SQLGlot 30.x starting at 30.1.0. The entry point `odps` lets this plugin coexist with the community `maxcompute` dialect.

## Usage

```python
import sqlglot

# Parse MaxCompute SQL
ast = sqlglot.parse_one("SELECT DATEADD(dt, 1, 'DAY')", read="odps")

# Transpile from another dialect to MaxCompute
sqlglot.transpile("SELECT DATE_ADD(dt, 1)", read="spark", write="odps")
# ["SELECT DATEADD(dt, 1, 'DAY')"]

# Transpile from MaxCompute to another dialect
sqlglot.transpile("SELECT DATETRUNC(dt, 'MONTH')", read="odps", write="spark")
# ["SELECT TRUNC(dt, 'MONTH')"]

# TO_DATE return type depends on args:
#   without format → DATE    (exp.TsOrDsToDate)
#   with format    → DATETIME (exp.StrToTime)
sqlglot.transpile("TO_DATE('20240101', 'yyyymmdd')", read="odps", write="spark")
# ["TO_TIMESTAMP('20240101', 'yyyymmdd')"]

# Round-trip MaxCompute DDL
sqlglot.transpile(
    "CREATE TABLE t (id BIGINT) LIFECYCLE 30",
    read="odps",
    write="odps",
)
# ["CREATE TABLE t (id BIGINT) LIFECYCLE 30"]
```

## Statement classification

`parse_script` returns one `sqlglot.exp.Block` for a submitted script and retains the statements in order. `classify_script` returns one kind for that block. `SET` statements stay in the block as configuration. A script containing only settings is `OTHER`, a script with multiple different operation kinds is `MIXED`, and any unrecognized statement makes the script `UNKNOWN`.

```python
from sqlglot_odps import classify_script, parse_script

sql = """
SET odps.sql.type.system.odps2=true;
SET odps.sql.submit.mode=script;
SELECT 1 AS id;
"""
script = parse_script(sql)
print(classify_script(sql).value)  # DQL
```

`classify` returns one `StatementKind` per parsed statement, in script order. For an existing SQLGlot statement or block, call `statement_kind(ast)`.

```python
from sqlglot import parse_one
from sqlglot_odps import classify, statement_kind

sql = """
SET odps.sql.type.system.odps2=true;
CREATE TABLE staging LIFECYCLE 7 AS SELECT id FROM events;
WITH src AS (SELECT id FROM staging) INSERT INTO target SELECT id FROM src;
SELECT id FROM target;
"""
print([kind.value for kind in classify(sql)])  # ['OTHER', 'DDL', 'DML', 'DQL']

ast = parse_one("SHOW PARTITIONS target", read="odps")
print(statement_kind(ast).value)  # DQL
```

| Kind | Examples |
|---|---|
| `DDL` | `CREATE` including CTAS, `ALTER`, `DROP`, `TRUNCATE TABLE` |
| `DML` | `INSERT`, `UPDATE`, `DELETE`, `MERGE`, data loading and transfer |
| `DQL` | Queries and set operations, supported `SHOW` variants, `DESCRIBE`, `EXPLAIN`, `READ` |
| `OTHER` | `SET`, `USE`, parsed `GRANT` and `REVOKE`, `ANALYZE`, native SQL variable assignments |
| `MIXED` | A script with multiple different operation kinds |
| `UNKNOWN` | Opaque or unrecognized statements, and empty scripts |

Empty statements and comments are skipped. SQLGlot parse and tokenizer errors propagate to the caller. Classification describes the outer operation. A query inside CTAS or `INSERT` supplies rows to that operation. An `EXPLAIN` that contains an `INSERT` is a DQL operation.

### Statement syntax

This checkout adds structured parsing and MaxCompute SQL generation for shared-source multi-insert, partition-targeted writes, `INSERT OVERWRITE ... IF NOT EXISTS`, auto partitioning and clustering, multi-partition alter, column-level truncate, temporary CTAS, Java function resources, and selected metadata and data-loading statements. Queries preserve `QUALIFY`, time travel, `ZORDER BY`, named struct fields, and `@` variables when rendered as MaxCompute SQL.

Coverage is partial. Compound `BEGIN ... END` scripts require a script parser, and less common administrative commands may produce `UNKNOWN` or a parse error. Compatibility tests exercise SQL syntax. Server-side feature flags, name resolution, and execution require MaxCompute. For MaxCompute-specific statement extensions, generate with `write="odps"`; migration to another engine requires checking the semantics of each clause.

## What's supported

### Parser — MaxCompute → canonical AST

| Category | Functions |
|---|---|
| Date arithmetic | `DATEADD`, `DATE_SUB`, `DATEDIFF`, `ADD_MONTHS`, `MONTHS_BETWEEN` |
| Date extraction | `DATEPART`, `DATETRUNC`, `TRUNC_TIME`, `DAY`, `MONTH`, `YEAR`, `HOUR`, `MINUTE`, `SECOND`, `QUARTER`, `DAYOFMONTH`, `DAYOFWEEK`, `DAYOFYEAR`, `WEEKDAY`, `WEEKOFYEAR` |
| Date conversion | `TO_DATE`, `DATE_FORMAT`, `TO_CHAR`, `FROM_UNIXTIME`, `FROM_UTC_TIMESTAMP`, `TO_MILLIS`, `ISDATE` |
| Current date/time | `GETDATE`, `NOW`, `CURRENT_TIMESTAMP`, `CURRENT_TIMEZONE` |
| Last/next day | `LAST_DAY`, `LASTDAY`, `NEXT_DAY` |
| String | `TOLOWER`, `TOUPPER`, `REGEXP_COUNT`, `SPLIT_PART`, `SUBSTR` |
| Aggregate | `WM_CONCAT`, `COUNT_IF`, `ARG_MAX`, `ARG_MIN`, `MAX_BY`, `MIN_BY`, `ANY_VALUE`, `APPROX_DISTINCT`, `STDDEV_SAMP`, `COVAR_POP`, `COVAR_SAMP`, `CORR`, `MEDIAN`, `PERCENTILE_APPROX`, `BITWISE_AND_AGG`, `BITWISE_OR_AGG`, `BITWISE_XOR_AGG` |
| Array | `ALL_MATCH`, `ANY_MATCH`, `ARRAY_SORT`, `ARRAY_DISTINCT`, `ARRAY_EXCEPT`, `ARRAY_JOIN`, `ARRAY_MAX`, `ARRAY_MIN`, `ARRAYS_OVERLAP`, `ARRAYS_ZIP`, `ARRAY_INTERSECT`, `ARRAY_POSITION`, `ARRAY_REMOVE`, `ARRAY_CONTAINS`, `SLICE` |
| Map | `MAP_CONCAT`, `MAP_FROM_ENTRIES` |
| JSON / misc | `FROM_JSON`, `GET_JSON_OBJECT`, `JSON_TUPLE`, `GET_USER_ID`, `REGEXP_SUBSTR`, `TO_MILLIS`, `ISDATE` |

Functions not listed are handled via Hive inheritance and work without explicit mapping (e.g. `SPLIT`, `REGEXP_EXTRACT`, `COLLECT_LIST`, `PERCENTILE`, all math/trig functions, window functions).

### Generator — canonical AST → MaxCompute SQL

Explicit transforms on top of Hive:

| Expression | MaxCompute output | Note |
|---|---|---|
| `DATEADD` / `DATE_SUB` | `DATEADD(dt, ±n, 'UNIT')` | Correct negation for `DATE_SUB` |
| `DATEDIFF` | `DATEDIFF(dt1, dt2[, unit])` | |
| `DATETRUNC` | `DATETRUNC(dt, 'unit')` | Week units: `'week(monday)'` etc. |
| `DATEPART` | `DATEPART(dt, 'UNIT')` | |
| `TO_DATE(str, fmt)` | `TO_DATE(str, fmt)` | Maps to `exp.StrToTime` (DATETIME) |
| `TO_DATE(str)` | `TO_DATE(str)` | Maps to `exp.TsOrDsToDate` (DATE) |
| `CurrentTimestamp` | `GETDATE()` | Covers `GETDATE`, `NOW`, `CURRENT_TIMESTAMP` |
| `CurrentDatetime` | `NOW()` | For BigQuery-origin `CURRENT_DATETIME` |
| `SPACE(n)` | `SPACE(n)` | Hive emits `REPEAT(' ', n)` |
| `VAR_POP(x)` | `VAR_POP(x)` | Hive emits `VARIANCE_POP` |
| `VAR_SAMP(x)` | `VAR_SAMP(x)` | Hive emits `VARIANCE` |
| `INSTR(str, sub)` | `INSTR(str, sub)` | Hive emits `LOCATE(sub, str)` |
| `SUBSTR(str, pos, len)` | `SUBSTR(...)` | Hive emits `SUBSTRING` |
| Type: `VARCHAR`/`CHAR`/`TEXT` | `STRING` | |
| Type: `DATETIME` | `DATETIME` | |

### DDL

- `LIFECYCLE n` — table retention in days
- `RANGE CLUSTERED BY (cols) [SORTED BY (cols)] INTO n BUCKETS`
- `AUTO PARTITIONED BY (TRUNC_TIME(col, 'unit') [AS alias])`
- `TBLPROPERTIES ('key'='value')` — coexists correctly with `LIFECYCLE`
- `COMMENT` on columns and tables

## Development

```bash
uv sync            # install dependencies
uv run pytest      # run all tests
```

## License

MIT

## License

MIT. This project builds on [azurechen97/sqlglot-maxcompute 0.4.0](https://github.com/azurechen97/sqlglot-maxcompute/tree/v0.4.0) and retains the original copyright notice. See [LICENSE](LICENSE).

## Contributing

Use Python 3.9 or newer. Run the regression suite with `uv run --locked pytest`. Use `python -m build` to build a wheel and source distribution.
