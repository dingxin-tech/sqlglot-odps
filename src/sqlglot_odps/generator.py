from __future__ import annotations

from functools import partial

from sqlglot import exp
from sqlglot.dialects.dialect import rename_func, unit_to_str
from sqlglot.generators.hive import HiveGenerator
from sqlglot.transforms import (
    any_to_exists,
    eliminate_distinct_on,
    move_schema_columns_to_partitioned_by,
    preprocess,
    remove_unique_constraints,
    unnest_to_explode,
)

_AUTO_PARTITION_TYPES = (
    exp.DateTrunc,
    exp.TimestampTrunc,
    exp.DatetimeTrunc,
)


def _move_schema_columns_to_partitioned_by(expression: exp.Expr) -> exp.Expr:
    """Like the Hive transform, but skip AUTO PARTITIONED BY (where this is a DateTrunc/Alias)."""
    assert isinstance(expression, exp.Create)
    prop = expression.find(exp.PartitionedByProperty)
    if prop and prop.args.get("auto"):
        return expression
    return move_schema_columns_to_partitioned_by(expression)


class OdpsGenerator(HiveGenerator):
    TYPE_MAPPING = {
        **HiveGenerator.TYPE_MAPPING,
        exp.DType.DATETIME: "DATETIME",
        exp.DType.VARCHAR: "STRING",
        exp.DType.CHAR: "STRING",
        exp.DType.TEXT: "STRING",
    }

    TRANSFORMS = {
        **HiveGenerator.TRANSFORMS,
        exp.Select: preprocess(
            [
                eliminate_distinct_on,
                partial(unnest_to_explode, unnest_using_arrays_zip=False),
                any_to_exists,
            ]
        ),
        exp.Create: preprocess(
            [
                remove_unique_constraints,
                _move_schema_columns_to_partitioned_by,
            ]
        ),
        exp.PartitionedByProperty: lambda self, e: self._partitioned_by_sql(e),
        # Date/time transforms
        exp.TsOrDsAdd: lambda self, e: self._dateadd_sql(e),
        exp.DateAdd: lambda self, e: self._dateadd_sql(e),
        exp.TimestampAdd: lambda self, e: self._dateadd_sql(e),
        exp.DatetimeAdd: lambda self, e: self._dateadd_sql(e),
        exp.DateSub: lambda self, e: self._dateadd_sql(e),
        exp.DateDiff: lambda self, e: self._datediff_sql(e),
        exp.DateTrunc: lambda self, e: self._datetrunc_sql(e),
        exp.TimestampTrunc: lambda self, e: self._datetrunc_sql(e),
        exp.DatetimeTrunc: lambda self, e: self._datetrunc_sql(e),
        exp.CurrentTimestamp: lambda self, e: "GETDATE()",
        exp.CurrentDatetime: lambda self, e: "NOW()",
        # String transforms
        exp.Lower: rename_func("TOLOWER"),
        exp.Upper: rename_func("TOUPPER"),
        # JSON / misc
        exp.ParseJSON: rename_func("FROM_JSON"),
        exp.CurrentUser: lambda self, e: "GET_USER_ID()",
        exp.UnixMillis: rename_func("TO_MILLIS"),
        # Aggregate
        exp.ApproxDistinct: rename_func("APPROX_DISTINCT"),
        exp.ArgMax: lambda self, e: self.func("ARG_MAX", e.this, e.expression),
        exp.ArgMin: lambda self, e: self.func("ARG_MIN", e.this, e.expression),
        exp.LogicalAnd: rename_func("BOOL_AND"),
        exp.LogicalOr: rename_func("BOOL_OR"),
        # Statistical aggregate fixes (Hive emits wrong names)
        exp.Space: rename_func("SPACE"),
        exp.VariancePop: rename_func("VAR_POP"),
        exp.Variance: rename_func("VAR_SAMP"),
        # Numeric truncation: TRUNC(n, d)
        exp.Trunc: lambda self, e: self.func("TRUNC", e.this, e.args.get("decimals")),
        # String position: MaxCompute uses INSTR(str, substr), not LOCATE(substr, str)
        exp.StrPosition: lambda self, e: self.func(
            "INSTR", e.this, e.args.get("substr"), e.args.get("position")
        ),
        # TO_DATE(str, fmt) returns DATETIME — modeled as StrToTime; emit TO_DATE in MaxCompute
        exp.StrToTime: lambda self, e: self.func(
            "TO_DATE", e.this, e.args.get("format")
        ),
    }

    def _dateadd_sql(
        self,
        expression: (
            exp.TsOrDsAdd
            | exp.DateAdd
            | exp.DateSub
            | exp.TimestampAdd
            | exp.DatetimeAdd
        ),
    ) -> str:
        unit = unit_to_str(expression) if expression.args.get("unit") else "'DAY'"
        delta = expression.expression
        if isinstance(expression, exp.DateSub):
            # DateSub magnitude is positive; negate it so DATEADD subtracts.
            # Some dialects (e.g. BigQuery) store the magnitude as a string
            # literal — normalize to a number first so we emit -3 not -'3'.
            if isinstance(delta, exp.Literal) and delta.is_string:
                delta = exp.Literal.number(delta.this)
            delta = exp.Neg(this=delta)
        return self.func("DATEADD", expression.this, delta, unit)

    def _datediff_sql(self, expression: exp.DateDiff) -> str:
        unit = unit_to_str(expression) if expression.args.get("unit") else None
        return self.func("DATEDIFF", expression.this, expression.expression, unit)

    def _datetrunc_sql(
        self, expression: exp.DateTrunc | exp.TimestampTrunc | exp.DatetimeTrunc
    ) -> str:
        unit = expression.args.get("unit")
        # WeekStart units must be emitted as 'week(day)' string literals.
        # unit_to_str returns the raw node name which would produce DATETRUNC(dt, WEEK(MONDAY))
        # — invalid MaxCompute SQL. Reconstruct the canonical 'week(day)' form instead.
        if isinstance(unit, exp.WeekStart):
            day = unit.this.name.lower() if unit.args.get("this") else "monday"
            unit_sql = exp.Literal.string(f"week({day})")
        else:
            unit_sql = unit_to_str(expression)
        return self.func("DATETRUNC", expression.this, unit_sql)

    def groupconcat_sql(self, expression: exp.GroupConcat) -> str:
        sep = expression.args.get("separator") or exp.Literal.string(",")
        return self.func("WM_CONCAT", sep, expression.this)

    def tochar_sql(self, expression: exp.ToChar) -> str:
        return self.func("TO_CHAR", expression.this, expression.args.get("format"))

    def substring_sql(self, expression: exp.Substring) -> str:
        return self.func(
            "SUBSTR",
            expression.this,
            expression.args.get("start"),
            expression.args.get("length"),
        )

    def extract_sql(self, expression: exp.Extract) -> str:
        unit = expression.this
        return self.func(
            "DATEPART", expression.expression, exp.Literal.string(unit.name)
        )

    def mod_sql(self, expression: exp.Mod) -> str:
        # Reverse the WEEKDAY parser transform: (DAYOFWEEK(x) + 5) % 7 → WEEKDAY(x)
        rhs = expression.expression
        lhs = expression.this
        if (
            isinstance(rhs, exp.Literal)
            and rhs.this == "7"
            and isinstance(lhs, exp.Paren)
            and isinstance(lhs.this, exp.Add)
            and isinstance(lhs.this.this, exp.DayOfWeek)
            and isinstance(lhs.this.expression, exp.Literal)
            and lhs.this.expression.this == "5"
        ):
            return self.func("WEEKDAY", lhs.this.this.this)
        return super().mod_sql(expression)

    def _partitioned_by_sql(self, expression: exp.PartitionedByProperty) -> str:
        inner = expression.this
        if expression.args.get("auto"):
            value = inner.this if isinstance(inner, exp.Alias) else inner
            if isinstance(value, _AUTO_PARTITION_TYPES):
                unit = value.args.get("unit")
                trunc_sql = self.func(
                    "TRUNC_TIME", value.this, exp.Literal.string(unit.name.lower())
                )
                alias = (
                    f" AS {self.sql(inner, 'alias')}"
                    if isinstance(inner, exp.Alias)
                    else ""
                )
                return f"AUTO PARTITIONED BY ({trunc_sql}{alias})"
            return f"AUTO PARTITIONED BY ({self.sql(inner)})"
        return f"PARTITIONED BY {self.sql(inner)}"

    def block_sql(self, expression: exp.Block) -> str:
        sql = super().block_sql(expression)
        return sql if not sql or sql.endswith(";") else f"{sql};"

    def select_sql(self, expression: exp.Select) -> str:
        if not expression.args.get("read"):
            return super().select_sql(expression)
        table = expression.args["from_"].this
        columns = (
            ""
            if expression.is_star
            else f" ({self.expressions(expression, flat=True)})"
        )
        partition = self.sql(table, "partition")
        partition = f" {partition}" if partition else ""
        limit = expression.args.get("limit")
        count = f" {self.sql(limit, 'expression')}" if limit else ""
        return f"READ {self.table_parts(table)}{columns}{partition}{count}"

    def export_sql(self, expression: exp.Export) -> str:
        if expression.args.get("transfer") != "UNLOAD":
            return super().export_sql(expression)
        source = self.sql(expression, "this")
        direction = "OVERWRITE" if expression.args.get("overwrite") else "INTO"
        destination = self.expressions(expression, key="options", sep=" ", flat=True)
        return f"UNLOAD FROM {source} {direction} {destination}"

    def propertyeq_sql(self, expression: exp.PropertyEQ) -> str:
        if isinstance(expression.this, exp.Parameter) and expression.this.args.get(
            "native"
        ):
            return self.binary(expression, ":=")
        return super().propertyeq_sql(expression)

    def create_sql(self, expression: exp.Create) -> str:
        sql = super().create_sql(expression)
        if resources := expression.args.get("resources"):
            resources_sql = ", ".join(
                f"{self.sql(resource, 'this')} {self.sql(resource, 'value')}".lstrip()
                for resource in resources
            )
            return f"{sql} USING {resources_sql}"
        return sql

    def version_sql(self, expression: exp.Version) -> str:
        if expression.args.get("kind") == "BETWEEN":
            start, end = expression.expression.expressions
            return f"{expression.name} BETWEEN {self.sql(start)} AND {self.sql(end)}"
        return super().version_sql(expression)

    def offset_limit_modifiers(self, expression, fetch, limit):
        modifiers = super().offset_limit_modifiers(expression, fetch, limit)
        if not (zorder := expression.args.get("zorder")):
            return modifiers
        columns = self.expressions(zorder, flat=True)
        columns = f"({columns})" if zorder.args.get("wrapped") else columns
        return (
            self.seg("ZORDER BY") + f" {columns}",
            *modifiers,
        )

    def show_sql(self, expression: exp.Show) -> str:
        kind = self.sql(expression, "this")
        target = self.sql(expression, "target")
        scope = self.sql(expression, "scope")
        like = self.sql(expression, "like")
        property_name = self.sql(expression, "property_name")
        target = f" {target}" if target else ""
        scope = f" FROM {scope}" if scope else ""
        like = f" LIKE {like}" if like else ""
        property_name = f" ({property_name})" if property_name else ""
        return f"SHOW {kind}{target}{scope}{like}{property_name}"

    def describe_sql(self, expression: exp.Describe) -> str:
        if expression.args.get("kind") == "EXPLAIN":
            return f"EXPLAIN {self.sql(expression, 'this')}"
        if expression.args.get("kind"):
            kind = self.sql(expression, "kind").upper()
            return (
                super()
                .describe_sql(expression)
                .replace("DESCRIBE", f"DESCRIBE {kind}", 1)
            )
        return super().describe_sql(expression)

    def parameter_sql(self, expression: exp.Parameter) -> str:
        if expression.args.get("native"):
            return f"@{self.sql(expression, 'this')}"
        return super().parameter_sql(expression)

    def struct_sql(self, expression: exp.Struct) -> str:
        values = [
            f"{self.sql(value, 'expression')} AS {self.sql(value, 'this')}"
            if isinstance(value, exp.PropertyEQ)
            else self.sql(value)
            for value in expression.expressions
        ]
        return self.func("STRUCT", *values)

    def update_sql(self, expression: exp.Update) -> str:
        if expression.args.get("evolve"):
            target = self.sql(expression, "this")
            assignments = self.expressions(expression, flat=True)
            source = self.sql(expression, "from_")
            where = self.sql(expression, "where")
            return self.prepend_ctes(
                expression,
                f"UPDATE {target} EVOLVE COLUMNS SET {assignments}{source}{where}",
            )
        return super().update_sql(expression)

    def truncatetable_sql(self, expression: exp.TruncateTable) -> str:
        sql = super().truncatetable_sql(expression)
        partitions = self.expressions(expression, key="partitions", flat=True)
        columns = self.expressions(expression, key="columns", flat=True)
        if partitions:
            sql += f" {partitions}"
        if columns:
            sql += f" COLUMNS ({columns})"
        return sql

    def addpartition_sql(self, expression: exp.AddPartition) -> str:
        sql = super().addpartition_sql(expression)
        for extra in expression.args.get("additional_partitions") or []:
            location = self.sql(extra, "location")
            sql += f" {self.sql(extra, 'this')}"
            if location:
                sql += f" {location}"
        return sql

    def insert_sql(self, expression: exp.Insert) -> str:
        if expression.args.get("exists") and expression.args.get("overwrite"):
            hint = self.sql(expression, "hint")
            target = self.sql(expression, "this")
            stored = self.sql(expression, "stored")
            stored = f" {stored}" if stored else ""
            kind = "" if isinstance(expression.this, exp.Directory) else " TABLE"
            body = self.sql(expression, "expression")
            return self.prepend_ctes(
                expression,
                f"INSERT{hint} OVERWRITE{kind} {target}{stored} IF NOT EXISTS{self.sep()}{body}",
            )
        return super().insert_sql(expression)

    def multitableinserts_sql(self, expression: exp.MultitableInserts) -> str:
        if expression.args.get("kind") == "FROM":
            source = self.sql(expression, "source")
            branches = self.expressions(expression, sep=self.sep())
            return self.prepend_ctes(expression, f"{source}{self.sep()}{branches}")
        return super().multitableinserts_sql(expression)

    def clusteredbyproperty_sql(self, expression: exp.ClusteredByProperty) -> str:
        kind = "RANGE CLUSTERED BY" if expression.args.get("range") else "CLUSTERED BY"
        auto = " AUTO" if expression.args.get("auto") else ""
        columns = self.expressions(expression, flat=True)
        sorted_by = self.expressions(expression, key="sorted_by", flat=True)
        buckets = self.sql(expression, "buckets")
        columns = f" ({columns})" if columns else ""
        sorted_by = f" SORTED BY ({sorted_by})" if sorted_by else ""
        buckets = f" INTO {buckets} BUCKETS" if buckets else ""
        return f"{kind}{auto}{columns}{sorted_by}{buckets}"

    def datatype_sql(self, expression: exp.DataType) -> str:
        # VARCHAR and CHAR map to STRING in MaxCompute, with no length parameters
        if expression.this in (exp.DType.VARCHAR, exp.DType.CHAR):
            return self.TYPE_MAPPING.get(
                expression.this, super().datatype_sql(expression)
            )
        return super().datatype_sql(expression)

    def properties_sql(self, expression: exp.Properties) -> str:
        # Var-keyed exp.Property instances (e.g. LIFECYCLE 30) render as bare
        # KEY value after the schema. String-keyed ones stay in TBLPROPERTIES.
        var_keyed = [
            p
            for p in expression.expressions
            if type(p) is exp.Property and isinstance(p.this, exp.Var)
        ]
        other = [p for p in expression.expressions if p not in var_keyed]

        other_node = exp.Properties(expressions=other)
        other_node.parent = expression.parent
        base_sql = super().properties_sql(other_node) if other else ""

        bare_sql = " ".join(f"{p.name} {self.sql(p, 'value')}" for p in var_keyed)

        if base_sql and bare_sql:
            return f"{base_sql} {bare_sql}"
        return base_sql or bare_sql
