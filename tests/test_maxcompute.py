from __future__ import annotations

import unittest

from sqlglot import ErrorLevel, exp, parse_one


class Validator(unittest.TestCase):
    dialect = "odps"

    def parse_one(self, sql: str) -> exp.Expression:
        return parse_one(sql, read=self.dialect)

    def validate_identity(self, sql: str, write_sql: str | None = None) -> exp.Expression:
        expr = self.parse_one(sql)
        self.assertEqual(write_sql or sql, expr.sql(dialect=self.dialect))
        return expr

    def validate_all(
        self, sql: str, read: dict | None = None, write: dict | None = None
    ) -> exp.Expression:
        # If read is provided, use the first dialect's SQL; otherwise use sql as-is
        if read:
            dialect, sql_to_read = next(iter(read.items()))
            expr = parse_one(sql_to_read, read=dialect)
        else:
            expr = self.parse_one(sql)
        for dialect, expected in (write or {}).items():
            with self.subTest(f"{sql!r} -> {dialect}"):
                actual = expr.sql(dialect, unsupported_level=ErrorLevel.IGNORE)
                if isinstance(expected, tuple):
                    self.assertIn(actual, expected)
                else:
                    self.assertEqual(actual, expected)
        return expr


class TestMaxCompute(Validator):
    # -------------------------------------------------------------------------
    # Date arithmetic
    # -------------------------------------------------------------------------

    def test_date_arithmetic(self):
        # DATEADD
        expr = self.parse_one("DATEADD(dt, 1, 'day')")
        self.assertIsInstance(expr, exp.TsOrDsAdd)
        self.validate_all(
            "DATEADD(dt, 1, 'day')",
            write={
                "spark": "DATE_ADD(dt, 1)",
                "duckdb": "CAST(dt AS DATE) + INTERVAL 1 DAY",
                "hive": "DATE_ADD(dt, 1)",
            },
        )

        # DATEDIFF
        expr = self.parse_one("DATEDIFF(dt1, dt2)")
        self.assertIsInstance(expr, exp.DateDiff)
        self.validate_all(
            "DATEDIFF(dt1, dt2)",
            write={
                "spark": "DATEDIFF(dt1, dt2)",
                "duckdb": "DATE_DIFF('DAY', dt2, dt1)",
                "hive": "DATEDIFF(dt1, dt2)",
            },
        )

        # ADD_MONTHS
        expr = self.parse_one("ADD_MONTHS(dt, 3)")
        self.assertIsInstance(expr, exp.AddMonths)
        self.validate_all(
            "ADD_MONTHS(dt, 3)",
            write={
                "spark": "ADD_MONTHS(dt, 3)",
                "duckdb": "dt + INTERVAL 3 MONTH",
            },
        )

        # MONTHS_BETWEEN
        expr = self.parse_one("MONTHS_BETWEEN(dt1, dt2)")
        self.assertIsInstance(expr, exp.MonthsBetween)
        self.validate_all(
            "MONTHS_BETWEEN(dt1, dt2)",
            write={"spark": "MONTHS_BETWEEN(dt1, dt2)"},
        )

    # -------------------------------------------------------------------------
    # Date extraction
    # -------------------------------------------------------------------------

    def test_date_extraction(self):
        # DATEPART
        expr = self.parse_one("DATEPART(dt, 'year')")
        self.assertIsInstance(expr, exp.Extract)
        self.validate_all(
            "DATEPART(dt, 'year')",
            write={
                "spark": "EXTRACT(YEAR FROM dt)",
                "duckdb": "EXTRACT(YEAR FROM dt)",
            },
        )

        # WEEKDAY → (DAYOFWEEK(dt) + 5) % 7 in other dialects, but round-trips as WEEKDAY in MaxCompute
        expr = self.parse_one("WEEKDAY(dt)")
        self.assertIsInstance(expr, exp.Mod)
        self.validate_all(
            "WEEKDAY(dt)",
            write={
                "spark": "(DAYOFWEEK(dt) + 5) % 7",
                "duckdb": ("(DAYOFWEEK(dt) + 5) % 7", "((DAYOFWEEK(dt) + 1) + 5) % 7"),
                "odps": "WEEKDAY(dt)",
            },
        )

        # DATETRUNC / TRUNC_TIME
        expr = self.parse_one("DATETRUNC(dt, 'year')")
        self.assertIsInstance(expr, exp.DateTrunc)
        self.validate_all(
            "DATETRUNC(dt, 'year')",
            write={
                "spark": "TRUNC(dt, 'YEAR')",
                "duckdb": "DATE_TRUNC('YEAR', dt)",
            },
        )

        expr = self.parse_one("TRUNC_TIME(dt, 'week')")
        self.assertIsInstance(expr, exp.DateTrunc)
        self.validate_all(
            "TRUNC_TIME(dt, 'week')",
            write={
                "spark": ("TRUNC(dt, WEEK(MONDAY))", "TRUNC(dt, 'WEEK')"),
                "duckdb": "DATE_TRUNC('WEEK', dt)",
            },
        )

        # Individual extractors — parse only
        extractors = [
            ("DAYOFMONTH(dt)", exp.DayOfMonth),
            ("DAYOFWEEK(dt)", exp.DayOfWeek),
            ("DAYOFYEAR(dt)", exp.DayOfYear),
            ("HOUR(dt)", exp.Hour),
            ("MINUTE(dt)", exp.Minute),
            ("SECOND(dt)", exp.Second),
            ("QUARTER(dt)", exp.Quarter),
            ("WEEKOFYEAR(dt)", exp.WeekOfYear),
        ]
        for sql, cls in extractors:
            with self.subTest(sql):
                self.assertIsInstance(self.parse_one(sql), cls)

        self.validate_all(
            "DAYOFMONTH(dt)",
            write={"spark": "DAYOFMONTH(dt)", "duckdb": "DAYOFMONTH(dt)"},
        )
        self.validate_all(
            "WEEKOFYEAR(dt)",
            write={"spark": "WEEKOFYEAR(dt)", "duckdb": "WEEKOFYEAR(dt)"},
        )

        # LAST_DAY / LASTDAY (alias)
        self.assertIsInstance(self.parse_one("LAST_DAY(dt)"), exp.LastDay)
        self.assertIsInstance(self.parse_one("LASTDAY(dt)"), exp.LastDay)
        self.validate_all(
            "LAST_DAY(dt)",
            write={"spark": "LAST_DAY(dt)", "duckdb": "LAST_DAY(dt)"},
        )

        # NEXT_DAY
        self.assertIsInstance(self.parse_one("NEXT_DAY(dt, 'monday')"), exp.NextDay)
        self.validate_all(
            "NEXT_DAY(dt, 'monday')",
            write={"spark": "NEXT_DAY(dt, 'monday')"},
        )

    # -------------------------------------------------------------------------
    # Current date/time
    # -------------------------------------------------------------------------

    def test_current_datetime(self):
        # GETDATE and CURRENT_TIMESTAMP → same node
        for sql in ("GETDATE()", "CURRENT_TIMESTAMP()"):
            with self.subTest(sql):
                self.assertIsInstance(self.parse_one(sql), exp.CurrentTimestamp)

        self.validate_all(
            "GETDATE()",
            write={"spark": "CURRENT_TIMESTAMP()", "duckdb": "CURRENT_TIMESTAMP"},
        )

        # NOW → CurrentTimestamp (not CurrentDatetime, which is BigQuery-specific)
        self.assertIsInstance(self.parse_one("NOW()"), exp.CurrentTimestamp)
        self.validate_all(
            "NOW()",
            write={"spark": "CURRENT_TIMESTAMP()", "duckdb": "CURRENT_TIMESTAMP"},
        )

        # CURRENT_TIMEZONE
        self.assertIsInstance(self.parse_one("CURRENT_TIMEZONE()"), exp.CurrentTimezone)
        self.validate_all(
            "CURRENT_TIMEZONE()",
            write={"spark": "CURRENT_TIMEZONE()", "duckdb": "CURRENT_TIMEZONE()"},
        )

    # -------------------------------------------------------------------------
    # Bug fixes
    # -------------------------------------------------------------------------

    def test_031_fixes(self):
        # NOW() should map to CurrentTimestamp so cross-dialect output is CURRENT_TIMESTAMP,
        # not CURRENT_DATETIME() which is BigQuery-specific.
        expr = self.parse_one("NOW()")
        self.assertIsInstance(expr, exp.CurrentTimestamp)
        self.validate_all(
            "NOW()",
            write={
                "odps": "GETDATE()",
                "spark": "CURRENT_TIMESTAMP()",
                "hive": "CURRENT_TIMESTAMP()",
                "duckdb": "CURRENT_TIMESTAMP",
            },
        )

        # DATE_SUB should emit DATEADD(date, -3, 'DAY'), not DATEADD(date, 3 * -1, 'DAY')
        expr = self.parse_one("DATE_SUB('2023-01-10', 3)")
        self.assertIsInstance(expr, exp.DateSub)
        self.validate_all(
            "DATE_SUB('2023-01-10', 3)",
            write={
                "odps": "DATEADD('2023-01-10', -3, 'DAY')",
                "spark": "DATE_ADD('2023-01-10', -3)",
            },
        )

    def test_032_fixes(self):
        # Bug 1: TRUNC(n, d) — numeric truncation, not date truncation
        expr = self.parse_one("TRUNC(3.14, 2)")
        self.assertIsInstance(expr, exp.Trunc)
        self.validate_all(
            "TRUNC(3.14, 2)",
            write={
                "odps": "TRUNC(3.14, 2)",
            },
        )
        # TRUNC with a string unit still routes to DATETRUNC
        expr2 = self.parse_one("TRUNC(dt, 'MONTH')")
        self.assertIsInstance(expr2, exp.DateTrunc)

        # Bug 2: BOOL_AND / BOOL_OR — aggregate, not infix AND/OR
        self.validate_all(
            "SELECT BOOL_AND(flag) FROM t",
            write={
                "odps": "SELECT BOOL_AND(flag) FROM t",
            },
        )
        self.validate_all(
            "SELECT BOOL_OR(flag) FROM t",
            write={
                "odps": "SELECT BOOL_OR(flag) FROM t",
            },
        )

        # Bug 3: LOCATE(sub, str, start) — start position must pass through to INSTR
        self.validate_all(
            "LOCATE('bc', 'abcd', 2)",
            read={"spark": "LOCATE('bc', 'abcd', 2)"},
            write={
                "odps": "INSTR('abcd', 'bc', 2)",
            },
        )
        # Without start position, INSTR(str, sub) is unchanged
        self.validate_all(
            "LOCATE('bc', 'abcd')",
            read={"spark": "LOCATE('bc', 'abcd')"},
            write={
                "odps": "INSTR('abcd', 'bc')",
            },
        )

    # -------------------------------------------------------------------------
    # Date/time conversion
    # -------------------------------------------------------------------------

    def test_date_conversion(self):
        # DATE_FORMAT
        self.assertIsInstance(self.parse_one("DATE_FORMAT(dt, 'yyyy-mm-dd')"), exp.TimeToStr)
        self.validate_all(
            "DATE_FORMAT(dt, 'yyyy-mm-dd')",
            write={
                "spark": "DATE_FORMAT(dt, 'yyyy-mm-dd')",
                "duckdb": "STRFTIME(dt, 'yyyy-mm-dd')",
            },
        )

        # FROM_UNIXTIME
        self.assertIsInstance(self.parse_one("FROM_UNIXTIME(1234567890)"), exp.UnixToTime)
        self.validate_all(
            "FROM_UNIXTIME(1234567890)",
            write={
                "spark": "CAST(FROM_UNIXTIME(1234567890) AS TIMESTAMP)",
                "duckdb": "TO_TIMESTAMP(1234567890)",
            },
        )

        # TO_MILLIS
        self.assertIsInstance(self.parse_one("TO_MILLIS(dt)"), exp.UnixMillis)
        self.validate_all(
            "TO_MILLIS(dt)",
            write={"spark": "UNIX_MILLIS(dt)", "duckdb": "EPOCH_MS(dt)"},
        )

        # FROM_UTC_TIMESTAMP
        expr = self.parse_one("FROM_UTC_TIMESTAMP(dt, 'Asia/Shanghai')")
        self.assertIsInstance(expr, exp.ConvertTimezone)
        self.validate_all(
            "FROM_UTC_TIMESTAMP(dt, 'Asia/Shanghai')",
            write={
                "spark": "CONVERT_TIMEZONE('UTC', 'Asia/Shanghai', dt)",
            },
        )

        # TO_DATE without format → DATE (TsOrDsToDate)
        expr = self.parse_one("TO_DATE('2024-01-01')")
        self.assertIsInstance(expr, exp.TsOrDsToDate)
        self.assertIsNone(expr.args.get("format"))
        self.validate_all(
            "TO_DATE('2024-01-01')",
            write={
                "odps": "TO_DATE('2024-01-01')",
                "spark": "TO_DATE('2024-01-01')",
            },
        )

        # TO_DATE with format → DATETIME (StrToTime); format stored as MaxCompute style, not strftime
        expr = self.parse_one("TO_DATE('20240101', 'yyyymmdd')")
        self.assertIsInstance(expr, exp.StrToTime)
        self.assertEqual(expr.args.get("format").this, "yyyymmdd")
        self.validate_all(
            "TO_DATE('20240101', 'yyyymmdd')",
            write={
                "odps": "TO_DATE('20240101', 'yyyymmdd')",
                "spark": "TO_TIMESTAMP('20240101', 'yyyymmdd')",
            },
        )

        # TO_CHAR (untyped arg → ToChar)
        self.assertIsInstance(self.parse_one("TO_CHAR(dt, 'yyyy-mm-dd')"), exp.ToChar)

        # ISDATE → NOT (TsOrDsToDate(...) IS NULL)
        expr = self.parse_one("ISDATE(s, 'yyyy-mm-dd')")
        self.assertIsInstance(expr, exp.Not)
        self.validate_all(
            "ISDATE(s, 'yyyy-mm-dd')",
            write={"spark": "NOT TO_DATE(s, 'yyyy-mm-dd') IS NULL"},
        )

    # -------------------------------------------------------------------------
    # String functions
    # -------------------------------------------------------------------------

    def test_string_functions(self):
        # TOLOWER / TOUPPER
        self.assertIsInstance(self.parse_one("TOLOWER(s)"), exp.Lower)
        self.assertIsInstance(self.parse_one("TOUPPER(s)"), exp.Upper)
        self.validate_all(
            "TOLOWER(s)",
            write={"spark": "LOWER(s)", "duckdb": "LOWER(s)"},
        )
        self.validate_all(
            "TOUPPER(s)",
            write={"spark": "UPPER(s)", "duckdb": "UPPER(s)"},
        )

        # REGEXP_COUNT
        self.assertIsInstance(self.parse_one("REGEXP_COUNT(s, '[0-9]+')"), exp.RegexpCount)
        self.validate_all(
            "REGEXP_COUNT(s, '[0-9]+')",
            write={"spark": "REGEXP_COUNT(s, '[0-9]+')"},
        )

        # SPLIT_PART
        self.assertIsInstance(self.parse_one("SPLIT_PART(s, ',', 1)"), exp.SplitPart)
        self.validate_all(
            "SPLIT_PART(s, ',', 1)",
            write={"spark": "SPLIT_PART(s, ',', 1)", "duckdb": "SPLIT_PART(s, ',', 1)"},
        )

    # -------------------------------------------------------------------------
    # Aggregate functions
    # -------------------------------------------------------------------------

    def test_aggregate_functions(self):
        # WM_CONCAT(sep, col) → GroupConcat
        expr = self.parse_one("WM_CONCAT(',', col)")
        self.assertIsInstance(expr, exp.GroupConcat)
        self.validate_all(
            "WM_CONCAT(',', col)",
            write={
                "spark": "LISTAGG(col, ',')",
                "duckdb": "LISTAGG(col, ',')",
            },
        )

        # COUNT_IF
        self.assertIsInstance(self.parse_one("COUNT_IF(x > 0)"), exp.CountIf)
        self.validate_all(
            "COUNT_IF(x > 0)",
            write={"spark": "COUNT_IF(x > 0)", "duckdb": "COUNT_IF(x > 0)"},
        )

        # ARG_MAX / ARG_MIN
        self.assertIsInstance(self.parse_one("ARG_MAX(x, y)"), exp.ArgMax)
        self.assertIsInstance(self.parse_one("ARG_MIN(x, y)"), exp.ArgMin)
        self.validate_all(
            "ARG_MAX(x, y)",
            write={"spark": "MAX_BY(x, y)", "duckdb": "ARG_MAX(x, y)"},
        )
        self.validate_all(
            "ARG_MIN(x, y)",
            write={"spark": "MIN_BY(x, y)", "duckdb": "ARG_MIN(x, y)"},
        )

        # ANY_VALUE
        self.assertIsInstance(self.parse_one("ANY_VALUE(x)"), exp.AnyValue)

        # APPROX_DISTINCT
        self.assertIsInstance(self.parse_one("APPROX_DISTINCT(x)"), exp.ApproxDistinct)
        self.validate_all(
            "APPROX_DISTINCT(x)",
            write={"spark": "APPROX_COUNT_DISTINCT(x)", "duckdb": "APPROX_COUNT_DISTINCT(x)"},
        )

        # Statistical aggregates
        self.assertIsInstance(self.parse_one("STDDEV_SAMP(x)"), exp.StddevSamp)
        self.assertIsInstance(self.parse_one("COVAR_POP(x, y)"), exp.CovarPop)
        self.assertIsInstance(self.parse_one("COVAR_SAMP(x, y)"), exp.CovarSamp)
        self.assertIsInstance(self.parse_one("CORR(x, y)"), exp.Corr)
        self.assertIsInstance(self.parse_one("MEDIAN(x)"), exp.Median)
        self.assertIsInstance(self.parse_one("PERCENTILE_APPROX(x, 0.5)"), exp.ApproxQuantile)
        self.assertIsInstance(self.parse_one("BITWISE_AND_AGG(x)"), exp.BitwiseAndAgg)
        self.assertIsInstance(self.parse_one("BITWISE_OR_AGG(x)"), exp.BitwiseOrAgg)
        self.assertIsInstance(self.parse_one("BITWISE_XOR_AGG(x)"), exp.BitwiseXorAgg)

    # -------------------------------------------------------------------------
    # Array functions
    # -------------------------------------------------------------------------

    def test_array_functions(self):
        # ALL_MATCH / ANY_MATCH
        self.assertIsInstance(self.parse_one("ALL_MATCH(arr, x -> x > 0)"), exp.ArrayAll)
        self.assertIsInstance(self.parse_one("ANY_MATCH(arr, x -> x > 0)"), exp.ArrayAny)
        self.validate_all(
            "ALL_MATCH(arr, x -> x > 0)",
            write={"spark": "ARRAY_ALL(arr, x -> x > 0)"},
        )

        # ARRAY_SORT
        self.assertIsInstance(self.parse_one("ARRAY_SORT(arr)"), exp.ArraySort)
        self.validate_all(
            "ARRAY_SORT(arr)",
            write={
                "spark": "ARRAY_SORT(arr)",
                "duckdb": ("ARRAY_SORT(arr)", "LIST_SORT(arr)"),
            },
        )

        # ARRAY_DISTINCT
        self.assertIsInstance(self.parse_one("ARRAY_DISTINCT(arr)"), exp.ArrayDistinct)
        self.validate_all(
            "ARRAY_DISTINCT(arr)",
            write={"spark": "ARRAY_DISTINCT(arr)", "duckdb": "LIST_DISTINCT(arr)"},
        )

        # ARRAY_EXCEPT
        self.assertIsInstance(self.parse_one("ARRAY_EXCEPT(arr1, arr2)"), exp.ArrayExcept)
        self.validate_all(
            "ARRAY_EXCEPT(arr1, arr2)",
            write={"spark": "ARRAY_EXCEPT(arr1, arr2)"},
        )

        # ARRAY_JOIN
        self.assertIsInstance(self.parse_one("ARRAY_JOIN(arr, ',')"), exp.ArrayToString)
        self.validate_all(
            "ARRAY_JOIN(arr, ',')",
            write={"spark": "ARRAY_JOIN(arr, ',')", "duckdb": "ARRAY_TO_STRING(arr, ',')"},
        )

        # ARRAY_MAX / ARRAY_MIN
        self.assertIsInstance(self.parse_one("ARRAY_MAX(arr)"), exp.ArrayMax)
        self.assertIsInstance(self.parse_one("ARRAY_MIN(arr)"), exp.ArrayMin)
        self.validate_all(
            "ARRAY_MAX(arr)",
            write={"spark": "ARRAY_MAX(arr)", "duckdb": "LIST_MAX(arr)"},
        )

        # ARRAYS_OVERLAP
        self.assertIsInstance(self.parse_one("ARRAYS_OVERLAP(arr1, arr2)"), exp.ArrayOverlaps)
        self.validate_all(
            "ARRAYS_OVERLAP(arr1, arr2)",
            write={"spark": "arr1 && arr2", "duckdb": "arr1 && arr2"},
        )

        # ARRAYS_ZIP
        self.assertIsInstance(self.parse_one("ARRAYS_ZIP(arr1, arr2)"), exp.ArraysZip)
        self.validate_all(
            "ARRAYS_ZIP(arr1, arr2)",
            write={"spark": "ARRAYS_ZIP(arr1, arr2)"},
        )

        # SLICE
        self.assertIsInstance(self.parse_one("SLICE(arr, 1, 3)"), exp.ArraySlice)
        self.validate_all(
            "SLICE(arr, 1, 3)",
            write={"spark": "SLICE(arr, 1, 3)", "duckdb": "ARRAY_SLICE(arr, 1, 3)"},
        )

    # -------------------------------------------------------------------------
    # Map functions
    # -------------------------------------------------------------------------

    def test_map_functions(self):
        self.assertIsInstance(self.parse_one("MAP_CONCAT(m1, m2)"), exp.MapCat)
        self.validate_all(
            "MAP_CONCAT(m1, m2)",
            write={"spark": "MAP_CAT(m1, m2)"},
        )

        self.assertIsInstance(self.parse_one("MAP_FROM_ENTRIES(arr)"), exp.MapFromEntries)
        self.validate_all(
            "MAP_FROM_ENTRIES(arr)",
            write={"spark": "MAP_FROM_ENTRIES(arr)", "duckdb": "MAP_FROM_ENTRIES(arr)"},
        )

    # -------------------------------------------------------------------------
    # Miscellaneous functions
    # -------------------------------------------------------------------------

    def test_misc_functions(self):
        # FROM_JSON
        self.assertIsInstance(self.parse_one("FROM_JSON(s, 'schema')"), exp.ParseJSON)

        # GET_USER_ID
        self.assertIsInstance(self.parse_one("GET_USER_ID()"), exp.CurrentUser)
        self.validate_all(
            "GET_USER_ID()",
            write={"spark": "CURRENT_USER()", "duckdb": "CURRENT_USER()"},
        )

        # REGEXP_SUBSTR
        self.assertIsInstance(self.parse_one("REGEXP_SUBSTR(s, '[0-9]+')"), exp.RegexpExtract)
        self.validate_all(
            "REGEXP_SUBSTR(s, '[0-9]+')",
            write={
                "spark": "REGEXP_EXTRACT(s, '[0-9]+')",
                "duckdb": "REGEXP_EXTRACT(s, '[0-9]+')",
            },
        )

        # DAY / MONTH / YEAR (Hive wraps these in TsOrDsToDate; MaxCompute does not)
        self.assertIsInstance(self.parse_one("DAY(dt)"), exp.Day)
        self.assertIsInstance(self.parse_one("MONTH(dt)"), exp.Month)
        self.assertIsInstance(self.parse_one("YEAR(dt)"), exp.Year)


    # -------------------------------------------------------------------------
    # DDL properties
    # -------------------------------------------------------------------------

    def test_lifecycle_property(self):
        # Parse: LIFECYCLE clause produces an exp.Property with Var("LIFECYCLE") as key
        expr = parse_one("CREATE TABLE t (id INT) LIFECYCLE 30", read="odps")
        props = expr.args["properties"].expressions
        lifecycle = next((p for p in props if isinstance(p, exp.Property) and p.name == "LIFECYCLE"), None)
        self.assertIsNotNone(lifecycle)
        self.assertEqual(lifecycle.args["value"].name, "30")

        # Round-trip: LIFECYCLE is preserved in MaxCompute output
        self.validate_identity("CREATE TABLE t (id INT) LIFECYCLE 30")

        # TBLPROPERTIES renders with wrapper
        self.validate_identity("CREATE TABLE t (id INT) TBLPROPERTIES ('transactional'='true')")

        # TBLPROPERTIES + LIFECYCLE together
        self.validate_identity(
            "CREATE TABLE t (id INT) TBLPROPERTIES ('transactional'='true') LIFECYCLE 7"
        )

        # Other dialects: LIFECYCLE ends up in TBLPROPERTIES (not an error)
        expr2 = parse_one("CREATE TABLE t (id INT) LIFECYCLE 30", read="odps")
        hive_out = expr2.sql("hive")
        self.assertIn("LIFECYCLE", hive_out)

    def test_range_clustered_by(self):
        # Parse: produces ClusteredByProperty with range flag
        expr = parse_one(
            "CREATE TABLE t (a INT) RANGE CLUSTERED BY (a) SORTED BY (a) INTO 1024 BUCKETS",
            read="odps",
        )
        prop = expr.args["properties"].expressions[0]
        self.assertIsInstance(prop, exp.ClusteredByProperty)
        self.assertTrue(prop.args.get("range"))

        # Round-trip: full syntax
        self.validate_identity(
            "CREATE TABLE t (a INT) RANGE CLUSTERED BY (a) SORTED BY (a) INTO 1024 BUCKETS"
        )

        # Round-trip: without SORTED BY
        self.validate_identity(
            "CREATE TABLE t (a INT) RANGE CLUSTERED BY (a) INTO 512 BUCKETS"
        )

        # Hash CLUSTERED BY still works (inherited from Hive)
        self.validate_identity(
            "CREATE TABLE t (a INT) CLUSTERED BY (a) SORTED BY (a) INTO 1024 BUCKETS"
        )


    def test_auto_partitioned_by(self):
        # Parse: produces PartitionedByProperty with DateTrunc child
        expr = parse_one(
            "CREATE TABLE t (a INT, dt DATETIME) AUTO PARTITIONED BY (TRUNC_TIME(dt, 'month'))",
            read="odps",
        )
        prop = next(
            p
            for p in expr.args["properties"].expressions
            if isinstance(p, exp.PartitionedByProperty)
        )
        self.assertIsInstance(prop.this, (exp.DateTrunc, exp.TimestampTrunc, exp.DatetimeTrunc))

        # Round-trip: without AS
        self.validate_identity(
            "CREATE TABLE t (a INT, dt DATETIME) AUTO PARTITIONED BY (TRUNC_TIME(dt, 'month'))"
        )

        # Round-trip: with AS alias
        self.validate_identity(
            "CREATE TABLE t (a INT, dt DATETIME) AUTO PARTITIONED BY (TRUNC_TIME(dt, 'month') AS pt)"
        )

        # Regular PARTITIONED BY still works (inherited from Hive)
        self.validate_identity(
            "CREATE TABLE t (a INT) PARTITIONED BY (dt STRING)"
        )


    def test_combined_properties(self):
        # LIFECYCLE + CLUSTERED BY
        self.validate_identity(
            "CREATE TABLE t (a INT) CLUSTERED BY (a) SORTED BY (a) INTO 64 BUCKETS LIFECYCLE 30"
        )

        # TBLPROPERTIES + LIFECYCLE + PARTITIONED BY
        self.validate_identity(
            "CREATE TABLE t (a INT) PARTITIONED BY (dt STRING) "
            "TBLPROPERTIES ('transactional'='true') LIFECYCLE 7"
        )

        # RANGE CLUSTERED BY + LIFECYCLE
        self.validate_identity(
            "CREATE TABLE t (a INT) RANGE CLUSTERED BY (a) SORTED BY (a) INTO 1024 BUCKETS LIFECYCLE 30"
        )

    # -------------------------------------------------------------------------
    # Date/time round-trip tests (Generator transforms)
    # -------------------------------------------------------------------------

    def test_datediff_roundtrip(self):
        # DATEDIFF round-trips without unit (default day diff)
        self.validate_identity("SELECT DATEDIFF(dt1, dt2)")

        # DATEDIFF with explicit unit round-trips natively (not via MONTHS_BETWEEN)
        self.validate_identity("SELECT DATEDIFF(dt1, dt2, 'MONTH')")
        self.validate_identity("SELECT DATEDIFF(dt1, dt2, 'YEAR')")

    def test_dateadd_roundtrip(self):
        # DATEADD round-trips with unit preserved
        self.validate_identity("SELECT DATEADD(dt, 1, 'DAY')")
        self.validate_identity("SELECT DATEADD(dt, 3, 'MONTH')")
        self.validate_identity("SELECT DATEADD(dt, 1, 'YEAR')")

        # Cross-dialect: Spark DateAdd → MaxCompute DATEADD
        self.validate_all(
            "SELECT DATE_ADD(dt, 1)",
            read={"spark": "SELECT DATE_ADD(dt, 1)"},
            write={"odps": "SELECT DATEADD(dt, 1, 'DAY')"},
        )

    def test_datetrunc_roundtrip(self):
        # DATETRUNC round-trips with MaxCompute arg order: DATETRUNC(dt, 'UNIT')
        self.validate_identity("SELECT DATETRUNC(dt, 'YEAR')")
        self.validate_identity("SELECT DATETRUNC(dt, 'MONTH')")

        # Week unit: 'week' normalizes to 'week(monday)' on round-trip (both mean the same)
        self.validate_all(
            "SELECT DATETRUNC(dt, 'week')",
            write={"odps": "SELECT DATETRUNC(dt, 'week(monday)')"},
        )
        self.validate_identity("SELECT DATETRUNC(dt, 'week(monday)')")

        # Cross-dialect: DuckDB DATE_TRUNC → MaxCompute DATETRUNC
        self.validate_all(
            "SELECT DATE_TRUNC('YEAR', dt)",
            read={"duckdb": "SELECT DATE_TRUNC('YEAR', dt)"},
            write={"odps": "SELECT DATETRUNC(dt, 'YEAR')"},
        )

    def test_datepart_roundtrip(self):
        # DATEPART round-trips: DATEPART(dt, 'UNIT')
        self.validate_identity("SELECT DATEPART(dt, 'YEAR')")
        self.validate_identity("SELECT DATEPART(dt, 'MONTH')")

        # Cross-dialect: EXTRACT → MaxCompute DATEPART
        self.validate_all(
            "SELECT EXTRACT(YEAR FROM dt)",
            read={"spark": "SELECT EXTRACT(YEAR FROM dt)"},
            write={"odps": "SELECT DATEPART(dt, 'YEAR')"},
        )

    def test_getdate_roundtrip(self):
        self.validate_identity("SELECT GETDATE()")

        # Cross-dialect: CURRENT_TIMESTAMP → GETDATE
        self.validate_all(
            "SELECT CURRENT_TIMESTAMP()",
            read={"spark": "SELECT CURRENT_TIMESTAMP()"},
            write={"odps": "SELECT GETDATE()"},
        )

        # NOW → GETDATE (both map to CurrentTimestamp; MaxCompute generator prefers GETDATE)
        self.validate_all(
            "SELECT NOW()",
            write={"odps": "SELECT GETDATE()"},
        )

    def test_string_roundtrip(self):
        self.validate_identity("SELECT TOLOWER(s)")
        self.validate_identity("SELECT TOUPPER(s)")

        # Cross-dialect: LOWER → TOLOWER
        self.validate_all(
            "SELECT LOWER(s)",
            read={"spark": "SELECT LOWER(s)"},
            write={"odps": "SELECT TOLOWER(s)"},
        )

        self.validate_all(
            "SELECT UPPER(s)",
            read={"spark": "SELECT UPPER(s)"},
            write={"odps": "SELECT TOUPPER(s)"},
        )

    def test_aggregate_roundtrip(self):
        # WM_CONCAT round-trip
        self.validate_identity("SELECT WM_CONCAT(',', col)")

        # ARG_MAX / ARG_MIN round-trip
        self.validate_identity("SELECT ARG_MAX(x, y)")
        self.validate_identity("SELECT ARG_MIN(x, y)")

        # APPROX_DISTINCT round-trip
        self.validate_identity("SELECT APPROX_DISTINCT(x)")

        # Cross-dialect: MAX_BY → ARG_MAX, MIN_BY → ARG_MIN (read from Spark)
        self.validate_all(
            "SELECT MAX_BY(x, y)",
            read={"spark": "SELECT MAX_BY(x, y)"},
            write={"odps": "SELECT ARG_MAX(x, y)"},
        )
        self.validate_all(
            "SELECT MIN_BY(x, y)",
            read={"spark": "SELECT MIN_BY(x, y)"},
            write={"odps": "SELECT ARG_MIN(x, y)"},
        )

        # Read MaxCompute MAX_BY/MIN_BY directly (aliases in MaxCompute parser)
        self.validate_all(
            "SELECT MAX_BY(x, y)",
            write={"odps": "SELECT ARG_MAX(x, y)"},
        )
        self.validate_all(
            "SELECT MIN_BY(x, y)",
            write={"odps": "SELECT ARG_MIN(x, y)"},
        )

    def test_misc_roundtrip(self):
        # FROM_JSON round-trip
        self.validate_identity("SELECT FROM_JSON(s, 'schema')")

        # Cross-dialect: PARSE_JSON → FROM_JSON
        self.validate_all(
            "SELECT PARSE_JSON(s)",
            read={"spark": "SELECT PARSE_JSON(s)"},
            write={"odps": "SELECT FROM_JSON(s)"},
        )

        # GET_USER_ID round-trip
        self.validate_identity("SELECT GET_USER_ID()")

        # TO_MILLIS round-trip
        self.validate_identity("SELECT TO_MILLIS(dt)")

    def test_tochar_roundtrip(self):
        # TO_CHAR round-trip (untyped column → ToChar node)
        self.validate_identity("SELECT TO_CHAR(dt, 'yyyy-mm-dd')")

        # DATE_FORMAT round-trip (preserved as-is)
        self.validate_identity("SELECT DATE_FORMAT(dt, 'yyyy-mm-dd')")

    def test_type_mappings(self):
        # Preserve bounded string types in MaxCompute.
        self.validate_all(
            "CREATE TABLE t (s VARCHAR(100))",
            read={"spark": "CREATE TABLE t (s VARCHAR(100))"},
            write={"odps": "CREATE TABLE t (s VARCHAR(100))"},
        )

        self.validate_all(
            "CREATE TABLE t (s CHAR(10))",
            read={"spark": "CREATE TABLE t (s CHAR(10))"},
            write={"odps": "CREATE TABLE t (s CHAR(10))"},
        )

        # TEXT → STRING
        self.validate_all(
            "CREATE TABLE t (s TEXT)",
            read={"spark": "CREATE TABLE t (s TEXT)"},
            write={"odps": "CREATE TABLE t (s STRING)"},
        )

        # DATETIME preserved (already works, regression check)
        self.validate_identity("CREATE TABLE t (dt DATETIME)")

    def test_additional_parser_functions(self):
        # Array functions with sqlglot equivalents
        self.assertIsInstance(self.parse_one("ARRAY_INTERSECT(arr1, arr2)"), exp.ArrayIntersect)
        self.validate_all(
            "ARRAY_INTERSECT(arr1, arr2)",
            write={"spark": "ARRAY_INTERSECT(arr1, arr2)"},
        )

        self.assertIsInstance(self.parse_one("ARRAY_POSITION(arr, 1)"), exp.ArrayPosition)
        self.validate_all(
            "ARRAY_POSITION(arr, 1)",
            write={"spark": "ARRAY_POSITION(arr, 1)"},
        )

        self.assertIsInstance(self.parse_one("ARRAY_REMOVE(arr, 1)"), exp.ArrayRemove)
        self.validate_all(
            "ARRAY_REMOVE(arr, 1)",
            write={"spark": "ARRAY_REMOVE(arr, 1)"},
        )

        self.assertIsInstance(self.parse_one("ARRAY_CONTAINS(arr, 1)"), exp.ArrayContains)
        self.validate_all(
            "ARRAY_CONTAINS(arr, 1)",
            write={"spark": "ARRAY_CONTAINS(arr, 1)"},
        )

    # -------------------------------------------------------------------------
    # Comprehensive round-trip integration test
    # -------------------------------------------------------------------------

    def test_full_roundtrip(self):
        """Comprehensive round-trip: parse as maxcompute, generate as maxcompute."""
        statements = [
            "SELECT DATEADD(dt, 1, 'DAY')",
            "SELECT DATETRUNC(dt, 'MONTH')",
            "SELECT DATEPART(dt, 'YEAR')",
            "SELECT GETDATE()",
            "SELECT TOLOWER(s)",
            "SELECT TOUPPER(s)",
            "SELECT WM_CONCAT(',', col)",
            "SELECT FROM_JSON(s, 'schema')",
            "SELECT GET_USER_ID()",
            "SELECT TO_MILLIS(dt)",
            "SELECT APPROX_DISTINCT(x)",
            "SELECT ARG_MAX(x, y)",
            "SELECT ARG_MIN(x, y)",
            "SELECT DATEDIFF(dt1, dt2)",
            "SELECT DATE_FORMAT(dt, 'yyyy-mm-dd')",
            "SELECT FROM_UNIXTIME(1234567890)",
        ]
        for sql in statements:
            with self.subTest(sql):
                self.validate_identity(sql)

        # NOW() round-trips to GETDATE() (both map to CurrentTimestamp)
        self.validate_all(
            "SELECT NOW()",
            write={"odps": "SELECT GETDATE()"},
        )


    def test_generator_correctness_fixes(self):
        # SPACE: MaxCompute has native SPACE(), not REPEAT(' ', n)
        self.validate_identity("SELECT SPACE(5)")
        self.validate_all(
            "SELECT SPACE(5)",
            read={"hive": "SELECT SPACE(5)"},
            write={"odps": "SELECT SPACE(5)"},
        )

        # VAR_POP: MaxCompute uses VAR_POP not VARIANCE_POP
        self.validate_identity("SELECT VAR_POP(x)")
        self.validate_all(
            "SELECT VAR_POP(x)",
            read={"spark": "SELECT VAR_POP(x)"},
            write={"odps": "SELECT VAR_POP(x)"},
        )

        # VAR_SAMP: MaxCompute uses VAR_SAMP not VARIANCE
        self.validate_identity("SELECT VAR_SAMP(x)")
        self.validate_all(
            "SELECT VARIANCE(x)",
            read={"spark": "SELECT VARIANCE(x)"},
            write={"odps": "SELECT VAR_SAMP(x)"},
        )

        # INSTR: MaxCompute uses INSTR(str, substr) not LOCATE(substr, str)
        self.validate_identity("SELECT INSTR(s, 'sub')")
        self.validate_all(
            "SELECT LOCATE('sub', s)",
            read={"hive": "SELECT LOCATE('sub', s)"},
            write={"odps": "SELECT INSTR(s, 'sub')"},
        )

        # SUBSTR: MaxCompute uses SUBSTR not SUBSTRING
        self.validate_identity("SELECT SUBSTR(s, 1, 3)")
        self.validate_all(
            "SELECT SUBSTRING(s, 1, 3)",
            read={"spark": "SELECT SUBSTRING(s, 1, 3)"},
            write={"odps": "SELECT SUBSTR(s, 1, 3)"},
        )


    def test_inherited_string_functions(self):
        """Functions that work via Hive inheritance — tested here for regression coverage."""
        # Case conversion
        self.validate_identity("SELECT INITCAP(s)")
        self.validate_identity("SELECT REVERSE(s)")
        self.validate_identity("SELECT REPEAT(s, 3)")
        self.validate_identity("SELECT SPACE(5)")  # after Task 1 fix

        # Padding
        self.validate_identity("SELECT LPAD(s, 5, '0')")
        self.validate_identity("SELECT RPAD(s, 5, '0')")

        # Trimming
        self.validate_identity("SELECT LTRIM(s)")
        self.validate_identity("SELECT RTRIM(s)")

        # Regex
        self.validate_identity("SELECT REGEXP_REPLACE(s, 'a', 'b')")
        self.validate_identity("SELECT REGEXP_EXTRACT_ALL(s, '[0-9]+')")

        # Lookup
        self.validate_identity("SELECT INSTR(s, 'sub')")  # after Task 2 fix
        self.validate_identity("SELECT FIND_IN_SET('a', 'a,b,c')")
        self.validate_identity("SELECT SUBSTR(s, 1, 3)")  # after Task 3 fix
        self.validate_identity("SELECT SUBSTRING_INDEX(s, ',', 2)")

        # Misc
        self.validate_identity("SELECT CONCAT_WS(',', s1, s2)")
        self.validate_identity("SELECT FORMAT_NUMBER(1234567, 2)")

        # Cross-dialect: Spark INITCAP → MaxCompute INITCAP
        self.validate_all(
            "SELECT INITCAP(s)",
            read={"spark": "SELECT INITCAP(s)"},
            write={"odps": "SELECT INITCAP(s)"},
        )


    def test_inherited_aggregate_functions(self):
        """Aggregate functions that work via Hive inheritance."""
        # Collection
        self.validate_identity("SELECT COLLECT_LIST(x)")
        self.validate_identity("SELECT COLLECT_SET(x)")

        # Variance / stddev family
        self.validate_identity("SELECT VAR_SAMP(x)")   # after Task 1 fix
        self.validate_identity("SELECT VAR_POP(x)")    # after Task 1 fix
        self.validate_identity("SELECT VARIANCE(x)", "SELECT VAR_SAMP(x)")  # VARIANCE is alias
        self.validate_identity("SELECT STDDEV(x)")

        # Percentile
        self.validate_identity("SELECT PERCENTILE(x, 0.5)")

        # Cross-dialect
        self.validate_all(
            "SELECT COLLECT_LIST(x)",
            read={"spark": "SELECT COLLECT_LIST(x)"},
            write={"odps": "SELECT COLLECT_LIST(x)"},
        )
        self.validate_all(
            "SELECT COLLECT_SET(x)",
            read={"spark": "SELECT COLLECT_SET(x)"},
            write={"odps": "SELECT COLLECT_SET(x)"},
        )

    def test_inherited_math_functions(self):
        """Math functions that work via Hive inheritance."""
        self.validate_identity("SELECT GREATEST(a, b)")
        self.validate_identity("SELECT LEAST(a, b)")
        self.validate_identity("SELECT CBRT(8)")
        self.validate_identity("SELECT FACTORIAL(5)")
        self.validate_all(
            "SELECT LOG2(8)",
            write={"odps": "SELECT LOG(2, 8)"},  # no exp.Log2 node; LOG(base, x) is valid MC
        )

    def test_inherited_json_functions(self):
        """JSON functions that work via Hive inheritance."""
        self.validate_identity("SELECT GET_JSON_OBJECT(s, '$.key')")
        self.validate_identity("SELECT JSON_TUPLE(s, 'k1', 'k2')")

    # -------------------------------------------------------------------------
    # Math functions (comprehensive)
    # -------------------------------------------------------------------------

    def test_math_functions(self):
        """Arithmetic, exponential, trigonometric, bitwise, and misc math."""
        # Basic arithmetic
        self.validate_identity("SELECT ABS(-5)")
        self.validate_identity("SELECT CEIL(1.5)")
        self.validate_identity("SELECT FLOOR(1.9)")
        self.validate_identity("SELECT ROUND(3.14)")
        self.validate_identity("SELECT ROUND(3.14159, 2)")
        self.validate_identity("SELECT SQRT(4)")
        # POW → POWER (SQL standard name; both valid in MaxCompute)
        self.validate_identity("SELECT POW(2, 10)", "SELECT POWER(2, 10)")
        # Exponential / logarithmic
        self.validate_identity("SELECT EXP(1)")
        self.validate_identity("SELECT LN(1.0)")
        # Single-arg LOG → LN (MaxCompute LOG requires 2 args: LOG(base, x))
        self.validate_identity("SELECT LOG(1.0)", "SELECT LN(1.0)")
        # LOG10 → LOG(10, x)
        self.validate_identity("SELECT LOG10(100)", "SELECT LOG(10, 100)")
        self.validate_all(
            "SELECT LOG10(100)",
            write={"odps": "SELECT LOG(10, 100)", "spark": "SELECT LOG(10, 100)", "hive": "SELECT LOG(10, 100)"},
        )
        # Trigonometric
        self.validate_identity("SELECT SIN(0)")
        self.validate_identity("SELECT COS(0)")
        self.validate_identity("SELECT TAN(0)")
        self.validate_identity("SELECT ASIN(0)")
        self.validate_identity("SELECT ACOS(1)")
        self.validate_identity("SELECT ATAN(1)")
        self.validate_identity("SELECT ATAN2(1, 1)")
        self.validate_identity("SELECT DEGREES(3.14159)")
        self.validate_identity("SELECT RADIANS(180)")
        # Constants
        self.validate_identity("SELECT PI()")
        self.validate_identity("SELECT E()")
        # Sign / polarity
        self.validate_identity("SELECT SIGN(-5)")
        self.validate_identity("SELECT NEGATIVE(-3)")
        self.validate_identity("SELECT POSITIVE(3)")
        # Number base / bitwise
        self.validate_identity("SELECT BIN(10)")
        self.validate_identity("SELECT HEX(255)")
        self.validate_identity("SELECT UNHEX('FF')")
        self.validate_identity("SELECT CONV('FF', 16, 10)")
        self.validate_identity("SELECT SHIFTLEFT(1, 3)")
        self.validate_identity("SELECT SHIFTRIGHT(8, 2)")
        # Misc
        self.validate_identity("SELECT RAND()")
        self.validate_identity("SELECT RAND(42)")
        self.validate_identity("SELECT ISNAN(1.0)")
        self.validate_identity("SELECT WIDTH_BUCKET(5, 0, 10, 5)")
        # Cross-dialect: GREATEST/LEAST are universal
        self.validate_all(
            "SELECT GREATEST(a, b, c)",
            write={"odps": "SELECT GREATEST(a, b, c)", "spark": "SELECT GREATEST(a, b, c)", "duckdb": "SELECT GREATEST(a, b, c)"},
        )
        self.validate_all(
            "SELECT LEAST(a, b, c)",
            write={"odps": "SELECT LEAST(a, b, c)", "spark": "SELECT LEAST(a, b, c)", "duckdb": "SELECT LEAST(a, b, c)"},
        )

    # -------------------------------------------------------------------------
    # String functions (extended)
    # -------------------------------------------------------------------------

    def test_string_functions_extended(self):
        """String functions not covered by test_inherited_string_functions."""
        # Length
        self.validate_identity("SELECT LENGTH('hello')")
        self.validate_identity("SELECT LENGTHB('hello')")
        # Character
        self.validate_identity("SELECT ASCII('A')")
        self.validate_identity("SELECT CHR(65)")
        # Trim (LTRIM/RTRIM covered in inherited; TRIM is the two-sided form)
        self.validate_identity("SELECT TRIM('  hello  ')")
        # Concatenation (CONCAT_WS covered in inherited)
        self.validate_identity("SELECT CONCAT('a', 'b', 'c')")
        # Manipulation
        self.validate_identity("SELECT REPLACE('hello world', 'world', 'there')")
        self.validate_identity("SELECT TRANSLATE('hello', 'el', 'ip')")
        self.validate_identity("SELECT SOUNDEX('hello')")
        # Hashing / encoding
        self.validate_identity("SELECT MD5('hello')")
        self.validate_identity("SELECT SHA2('hello', 256)")
        self.validate_identity("SELECT BASE64('hello')")
        self.validate_identity("SELECT URL_ENCODE('hello world')")
        self.validate_identity("SELECT URL_DECODE('hello+world')")
        self.validate_identity("SELECT CRC32('hello')")
        # LOCATE(substr, str) → INSTR(str, substr) — arg order swap
        self.validate_all(
            "LOCATE('lo', 'hello')",
            write={"odps": "INSTR('hello', 'lo')"},
        )
        # Regexp (REGEXP_REPLACE and REGEXP_EXTRACT_ALL in inherited; adding REGEXP_EXTRACT and COUNT)
        self.validate_identity("SELECT REGEXP_EXTRACT('hello123', '[0-9]+', 0)")
        self.validate_identity("SELECT REGEXP_COUNT('hello123world456', '[0-9]+')")
        self.validate_all(
            "SELECT REGEXP_EXTRACT('hello123', '[0-9]+', 0)",
            write={
                "odps": "SELECT REGEXP_EXTRACT('hello123', '[0-9]+', 0)",
                "spark": "SELECT REGEXP_EXTRACT('hello123', '[0-9]+', 0)",
                "hive": "SELECT REGEXP_EXTRACT('hello123', '[0-9]+', 0)",
            },
        )
        # NVL → COALESCE (both work in MaxCompute; normalized to COALESCE)
        self.validate_all(
            "NVL(a, 'default')",
            write={"odps": "COALESCE(a, 'default')", "spark": "COALESCE(a, 'default')"},
        )
        # DECODE → CASE WHEN (MaxCompute DECODE is an Oracle-style alias)
        self.validate_all(
            "DECODE(x, 1, 'one', 2, 'two', 'other')",
            write={
                "odps": "CASE WHEN x = 1 THEN 'one' WHEN x = 2 THEN 'two' ELSE 'other' END",
                "hive": "CASE WHEN x = 1 THEN 'one' WHEN x = 2 THEN 'two' ELSE 'other' END",
            },
        )

    # -------------------------------------------------------------------------
    # Window functions
    # -------------------------------------------------------------------------

    def test_window_functions(self):
        """Ranking, navigation, and aggregate window functions with frames."""
        # Ranking functions
        self.validate_identity("SELECT ROW_NUMBER() OVER (PARTITION BY a ORDER BY b) FROM t")
        self.validate_identity("SELECT RANK() OVER (ORDER BY b DESC) FROM t")
        self.validate_identity("SELECT DENSE_RANK() OVER (PARTITION BY a ORDER BY b) FROM t")
        self.validate_identity("SELECT NTILE(4) OVER (ORDER BY b) FROM t")
        self.validate_identity("SELECT PERCENT_RANK() OVER (ORDER BY b) FROM t")
        self.validate_identity("SELECT CUME_DIST() OVER (ORDER BY b) FROM t")
        # Navigation functions
        self.validate_identity("SELECT LAG(col, 1, 0) OVER (ORDER BY b) FROM t")
        self.validate_identity("SELECT LEAD(col, 1, NULL) OVER (ORDER BY b) FROM t")
        self.validate_identity("SELECT FIRST_VALUE(col) OVER (ORDER BY b) FROM t")
        self.validate_identity(
            "SELECT LAST_VALUE(col) OVER (ORDER BY b ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM t"
        )
        self.validate_identity("SELECT NTH_VALUE(col, 2) OVER (ORDER BY b) FROM t")
        # Aggregate windows with frame clauses
        self.validate_identity(
            "SELECT SUM(x) OVER (PARTITION BY a ORDER BY b ROWS BETWEEN 3 PRECEDING AND CURRENT ROW) FROM t"
        )
        self.validate_identity("SELECT AVG(x) OVER (PARTITION BY a) FROM t")
        self.validate_identity(
            "SELECT COUNT(*) OVER (PARTITION BY a ORDER BY b RANGE BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM t"
        )
        self.validate_identity("SELECT MAX(x) OVER (PARTITION BY a ORDER BY b) FROM t")
        self.validate_identity("SELECT MIN(x) OVER (PARTITION BY a ORDER BY b) FROM t")
        # Cross-dialect: standard window functions are portable
        self.validate_all(
            "SELECT ROW_NUMBER() OVER (PARTITION BY a ORDER BY b) FROM t",
            write={
                "odps": "SELECT ROW_NUMBER() OVER (PARTITION BY a ORDER BY b) FROM t",
                "spark": "SELECT ROW_NUMBER() OVER (PARTITION BY a ORDER BY b) FROM t",
                "hive": "SELECT ROW_NUMBER() OVER (PARTITION BY a ORDER BY b) FROM t",
            },
        )
        self.validate_all(
            "SELECT LAG(col, 1, 0) OVER (PARTITION BY a ORDER BY b) FROM t",
            write={
                "odps": "SELECT LAG(col, 1, 0) OVER (PARTITION BY a ORDER BY b) FROM t",
                "spark": "SELECT LAG(col, 1, 0) OVER (PARTITION BY a ORDER BY b) FROM t",
            },
        )
        self.validate_all(
            "SELECT SUM(x) OVER (PARTITION BY a ORDER BY b ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM t",
            write={
                "odps": "SELECT SUM(x) OVER (PARTITION BY a ORDER BY b ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM t",
                "spark": "SELECT SUM(x) OVER (PARTITION BY a ORDER BY b ROWS BETWEEN UNBOUNDED PRECEDING AND CURRENT ROW) FROM t",
            },
        )

    # -------------------------------------------------------------------------
    # Aggregate functions (extended)
    # -------------------------------------------------------------------------

    def test_aggregate_functions_extended(self):
        """Aggregate functions not covered by test_statistical_aggregates or test_inherited_aggregate_functions."""
        # PERCENTILE_CONT / PERCENTILE_DISC (WITHIN GROUP syntax)
        self.validate_identity("SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY x)")
        self.validate_identity("SELECT PERCENTILE_DISC(0.5) WITHIN GROUP (ORDER BY x)")
        self.validate_all(
            "SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY salary)",
            write={
                "odps": "SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY salary)",
                "spark": (
                    "SELECT PERCENTILE_APPROX(salary, 0.5)",
                    "SELECT PERCENTILE_CONT(0.5) WITHIN GROUP (ORDER BY salary)",
                ),
            },
        )
        # Map aggregation
        self.validate_identity("SELECT MAP_AGG(k, v)")
        self.validate_all(
            "SELECT MAP_AGG(k, v)",
            write={"odps": "SELECT MAP_AGG(k, v)", "spark": "SELECT MAP_AGG(k, v)"},
        )
        # STR_TO_MAP
        self.validate_identity("SELECT STR_TO_MAP('a:1,b:2', ',', ':')")

    # -------------------------------------------------------------------------
    # Conditional and misc functions
    # -------------------------------------------------------------------------

    def test_conditional_and_misc(self):
        """IF, NULLIF, COALESCE, HASH, UUID, and related functions."""
        # IF round-trips in MaxCompute; transpiles to CASE WHEN in dialects that lack it
        self.validate_identity("IF(a > 1, 'yes', 'no')")
        self.validate_all(
            "IF(a > 1, 1, 0)",
            write={
                "odps": "IF(a > 1, 1, 0)",
                "spark": "IF(a > 1, 1, 0)",
                "postgres": "CASE WHEN a > 1 THEN 1 ELSE 0 END",
            },
        )
        # NULLIF / COALESCE
        self.validate_identity("NULLIF(a, 0)")
        self.validate_identity("COALESCE(a, b, 'default')")
        self.validate_all(
            "COALESCE(a, b)",
            write={"odps": "COALESCE(a, b)", "spark": "COALESCE(a, b)", "postgres": "COALESCE(a, b)"},
        )
        # Misc
        self.validate_identity("HASH(a)")
        self.validate_identity("UUID()")
        self.validate_identity("GET_USER_ID()")

    # -------------------------------------------------------------------------
    # Type casting
    # -------------------------------------------------------------------------

    def test_type_casting(self):
        """CAST to all MaxCompute data types including complex types."""
        # Numeric
        self.validate_identity("CAST(x AS BIGINT)")
        self.validate_identity("CAST(x AS INT)")
        self.validate_identity("CAST(x AS SMALLINT)")
        self.validate_identity("CAST(x AS TINYINT)")
        self.validate_identity("CAST(x AS FLOAT)")
        self.validate_identity("CAST(x AS DOUBLE)")
        self.validate_identity("CAST(x AS DECIMAL(10, 2))")
        self.validate_identity("CAST(x AS BOOLEAN)")
        self.validate_identity("CAST(x AS BINARY)")
        # The Hive parser normalizes bounded string casts to STRING.
        self.validate_identity("CAST(x AS STRING)")
        self.validate_identity("CAST(x AS VARCHAR(100))", "CAST(x AS STRING)")
        self.validate_identity("CAST(x AS CHAR(10))", "CAST(x AS STRING)")
        # Date/time
        self.validate_identity("CAST(x AS DATE)")
        self.validate_identity("CAST(x AS DATETIME)")
        self.validate_identity("CAST(x AS TIMESTAMP)")
        # Complex types
        self.validate_identity("CAST(x AS ARRAY<STRING>)")
        self.validate_identity("CAST(x AS MAP<STRING, BIGINT>)")
        # Cross-dialect: STRING is the canonical string type in Hive-family dialects
        self.validate_all(
            "CAST(x AS STRING)",
            write={"odps": "CAST(x AS STRING)", "spark": "CAST(x AS STRING)", "hive": "CAST(x AS STRING)"},
        )

    # -------------------------------------------------------------------------
    # DDL (extended)
    # -------------------------------------------------------------------------

    def test_ddl_extended(self):
        """DDL: column/table comments, IF NOT EXISTS, STORED AS."""
        # Column and table-level COMMENT
        self.validate_identity(
            "CREATE TABLE t (id BIGINT COMMENT 'primary key', name STRING) COMMENT 'user table'"
        )
        # IF NOT EXISTS
        self.validate_identity("CREATE TABLE IF NOT EXISTS t (id BIGINT)")
        self.validate_identity("CREATE TABLE t (id BIGINT) STORED AS PARQUET")
        self.validate_identity("CREATE TABLE t (id BIGINT) STORED AS ORC")


    # -------------------------------------------------------------------------
    # DML patterns
    # -------------------------------------------------------------------------

    def test_dml(self):
        """Core DML: SELECT, JOIN, subquery, set operations."""
        # Basic clauses
        self.validate_identity("SELECT a, b FROM t WHERE a > 1")
        self.validate_identity("SELECT a, COUNT(*) FROM t GROUP BY a HAVING COUNT(*) > 1")
        self.validate_identity("SELECT a FROM t ORDER BY a DESC LIMIT 10")
        self.validate_identity("SELECT DISTINCT a FROM t")
        # Joins
        self.validate_identity("SELECT a FROM t1 JOIN t2 ON t1.id = t2.id")
        self.validate_identity("SELECT a FROM t1 LEFT JOIN t2 ON t1.id = t2.id")
        self.validate_identity("SELECT a FROM t1 RIGHT JOIN t2 ON t1.id = t2.id")
        self.validate_identity("SELECT a FROM t1 CROSS JOIN t2")
        # Subquery
        self.validate_identity("SELECT * FROM (SELECT a FROM t) AS sub")
        self.validate_identity("SELECT a FROM t WHERE a IN (SELECT b FROM t2)")
        # Set operations
        self.validate_identity("SELECT a FROM t1 UNION ALL SELECT a FROM t2")
        self.validate_identity("SELECT a FROM t1 UNION SELECT a FROM t2")
        self.validate_identity("SELECT a FROM t1 INTERSECT SELECT a FROM t2")
        self.validate_identity("SELECT a FROM t1 EXCEPT SELECT a FROM t2")
        # Expressions
        self.validate_identity("SELECT a IS NULL FROM t")
        # Hive/MaxCompute normalizes IS NOT NULL → NOT ... IS NULL
        self.validate_identity("SELECT a IS NOT NULL FROM t", "SELECT NOT a IS NULL FROM t")
        self.validate_identity("SELECT CASE WHEN a > 0 THEN 'pos' WHEN a < 0 THEN 'neg' ELSE 'zero' END FROM t")
        self.validate_identity("SELECT a BETWEEN 1 AND 10 FROM t")
        # Hive/MaxCompute normalizes NOT BETWEEN → NOT ... BETWEEN
        self.validate_identity("SELECT a NOT BETWEEN 1 AND 10 FROM t", "SELECT NOT a BETWEEN 1 AND 10 FROM t")
        self.validate_identity("SELECT a LIKE '%hello%' FROM t")
        self.validate_identity("SELECT a RLIKE '^[0-9]+$' FROM t")


if __name__ == "__main__":
    unittest.main()
