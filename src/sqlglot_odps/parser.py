from __future__ import annotations

import re
import typing as t

from sqlglot import exp
from sqlglot.dialects.dialect import build_timetostr_or_tochar
from sqlglot.helper import seq_get
from sqlglot.parsers.hive import HiveParser
from sqlglot.tokens import TokenType
from sqlglot.trie import new_trie

from sqlglot_odps.expressions import (
    ChangeColumns,
    CompoundStatement,
    DescribeModel,
    DisableViewRewrite,
    DropOptions,
    ExternalTableResource,
    IcebergConnection,
    OdpsCreate,
    PartitionFields,
    PartitionProperties,
    RebuildIndex,
    SnapshotReference,
    TableOptions,
    TableShards,
    VariableDeclaration,
    ViewResources,
)

WEEKDAYS = [
    "monday",
    "tuesday",
    "wednesday",
    "thursday",
    "friday",
    "saturday",
    "sunday",
]


def _build_dateadd(
    args: t.List,
) -> exp.DateAdd | exp.TimestampAdd | exp.DatetimeAdd | exp.TsOrDsAdd:
    this = seq_get(args, 0)
    expression = seq_get(args, 1)
    unit = seq_get(args, 2)

    if this.is_type("date"):
        return exp.DateAdd(this=this, expression=expression, unit=unit)
    if this.is_type("timestamp_ntz"):
        return exp.TimestampAdd(this=this, expression=expression, unit=unit)
    if this.is_type("datetime"):
        return exp.DatetimeAdd(this=this, expression=expression, unit=unit)
    return exp.TsOrDsAdd(this=this, expression=expression, unit=unit)


def _build_datetrunc(
    args: t.List,
) -> exp.DateTrunc | exp.TimestampTrunc | exp.DatetimeTrunc:
    this = seq_get(args, 0)
    unit = seq_get(args, 1)

    if unit.name in [f"week({weekday})" for weekday in WEEKDAYS]:
        unit = exp.WeekStart(
            this=exp.var(re.sub(r"week\((.*)\)", r"\1", unit.name).upper())
        )
    elif unit.name == "week":
        unit = exp.WeekStart(this=exp.var("MONDAY"))
    else:
        unit = exp.Var(this=unit.name.upper())

    if this.is_type("date"):
        return exp.DateTrunc(unit=unit, this=this)
    if this.is_type("timestamp_ntz"):
        return exp.TimestampTrunc(unit=unit, this=this)
    if this.is_type("datetime"):
        return exp.DatetimeTrunc(unit=unit, this=this)
    return exp.DateTrunc(unit=unit, this=this)


class OdpsParser(HiveParser):
    ADD_JOIN_ON_TRUE = False
    FUNCTIONS = {
        **HiveParser.FUNCTIONS,
        # Hive overrides: MaxCompute accepts date/datetime/timestamp/string directly
        # without needing TsOrDsToDate wrapping
        "DAY": exp.Day.from_arg_list,
        "MONTH": exp.Month.from_arg_list,
        "YEAR": exp.Year.from_arg_list,
        # Hive override: MaxCompute DATE_FORMAT accepts date types directly (no TimeStrToTime)
        "DATE_FORMAT": lambda args: exp.TimeToStr(
            this=seq_get(args, 0), format=seq_get(args, 1)
        ),
        # Hive override: TO_DATE return type depends on args:
        #   TO_DATE(str)       → DATE   → TsOrDsToDate (no format)
        #   TO_DATE(str, fmt)  → DATETIME → StrToTime (format present)
        "TO_DATE": lambda args: (
            exp.StrToTime(this=seq_get(args, 0), format=seq_get(args, 1))
            if seq_get(args, 1) is not None
            else exp.TsOrDsToDate(this=seq_get(args, 0))
        ),
        # Hive override: MaxCompute FROM_UNIXTIME takes 1 arg and returns DATETIME, not STRING
        "FROM_UNIXTIME": lambda args: exp.UnixToTime(this=seq_get(args, 0)),
        # Hive override: produce exp.DateSub so _dateadd_sql emits DATEADD(date, -n, unit)
        # cleanly. Hive maps DATE_SUB to TsOrDsAdd(expression=Mul(n, -1)) which generates
        # "3 * -1" in the output.
        "DATE_SUB": lambda args: exp.DateSub(
            this=seq_get(args, 0), expression=seq_get(args, 1)
        ),
        # Date arithmetic
        "DATEADD": _build_dateadd,
        "DATEDIFF": lambda args: exp.DateDiff(
            this=seq_get(args, 0),
            expression=seq_get(args, 1),
            unit=seq_get(args, 2),
            big_int=True,
        ),
        "ADD_MONTHS": exp.AddMonths.from_arg_list,
        "MONTHS_BETWEEN": exp.MonthsBetween.from_arg_list,
        # Date extraction
        "DATEPART": lambda args: exp.Extract(
            this=exp.Var(this=seq_get(args, 1).name.upper()),
            expression=seq_get(args, 0),
        ),
        "DATETRUNC": _build_datetrunc,
        "TRUNC_TIME": _build_datetrunc,
        # TRUNC(n, d)    → exp.Trunc  (numeric truncation)
        # TRUNC(dt, 'u') → _build_datetrunc (date truncation, same as TRUNC_TIME)
        "TRUNC": lambda args: (
            _build_datetrunc(args)
            if seq_get(args, 1) is not None and seq_get(args, 1).is_string
            else exp.Trunc(this=seq_get(args, 0), decimals=seq_get(args, 1))
        ),
        "DAYOFMONTH": exp.DayOfMonth.from_arg_list,
        "DAYOFWEEK": exp.DayOfWeek.from_arg_list,
        "DAYOFYEAR": exp.DayOfYear.from_arg_list,
        "HOUR": exp.Hour.from_arg_list,
        "MINUTE": exp.Minute.from_arg_list,
        "SECOND": exp.Second.from_arg_list,
        "QUARTER": exp.Quarter.from_arg_list,
        "WEEKDAY": lambda args: (
            exp.paren(exp.DayOfWeek(this=seq_get(args, 0)) + 5, copy=False) % 7
        ),
        "WEEKOFYEAR": exp.WeekOfYear.from_arg_list,
        # Last/next day
        "LAST_DAY": exp.LastDay.from_arg_list,
        "LASTDAY": exp.LastDay.from_arg_list,
        "NEXT_DAY": exp.NextDay.from_arg_list,
        # Current date/time
        "GETDATE": lambda args: exp.CurrentTimestamp(),
        "CURRENT_TIMESTAMP": lambda args: exp.CurrentTimestamp(),
        # Hive override: NOW() returns DATETIME (≈ TIMESTAMP) — map to CurrentTimestamp
        # so cross-dialect output is CURRENT_TIMESTAMP, not CURRENT_DATETIME (BigQuery-specific).
        "NOW": lambda args: exp.CurrentTimestamp(),
        "CURRENT_TIMEZONE": lambda args: exp.CurrentTimezone(),
        # Conversion
        "TO_CHAR": build_timetostr_or_tochar,
        "TO_MILLIS": exp.UnixMillis.from_arg_list,
        "FROM_UTC_TIMESTAMP": lambda args: exp.ConvertTimezone(
            source_tz=exp.Literal.string("UTC"),
            target_tz=seq_get(args, 1),
            timestamp=seq_get(args, 0),
        ),
        "ISDATE": lambda args: exp.not_(
            exp.Is(
                this=exp.TsOrDsToDate(
                    this=seq_get(args, 0), format=seq_get(args, 1), safe=True
                ),
                expression=exp.Null(),
            )
        ),
        # String functions
        "TOLOWER": exp.Lower.from_arg_list,
        "TOUPPER": exp.Upper.from_arg_list,
        "REGEXP_COUNT": exp.RegexpCount.from_arg_list,
        "SPLIT_PART": exp.SplitPart.from_arg_list,
        # SUBSTR is the preferred MaxCompute alias for SUBSTRING
        "SUBSTR": exp.Substring.from_arg_list,
        # Aggregate
        "WM_CONCAT": lambda args: exp.GroupConcat(
            this=seq_get(args, 1), separator=seq_get(args, 0)
        ),
        "COUNT_IF": exp.CountIf.from_arg_list,
        "ARG_MAX": exp.ArgMax.from_arg_list,
        "ARG_MIN": exp.ArgMin.from_arg_list,
        "MAX_BY": exp.ArgMax.from_arg_list,
        "MIN_BY": exp.ArgMin.from_arg_list,
        "ANY_VALUE": exp.AnyValue.from_arg_list,
        "APPROX_DISTINCT": exp.ApproxDistinct.from_arg_list,
        "STDDEV_SAMP": exp.StddevSamp.from_arg_list,
        "COVAR_POP": exp.CovarPop.from_arg_list,
        "COVAR_SAMP": exp.CovarSamp.from_arg_list,
        "CORR": exp.Corr.from_arg_list,
        "MEDIAN": exp.Median.from_arg_list,
        "PERCENTILE_APPROX": exp.ApproxQuantile.from_arg_list,
        "BITWISE_AND_AGG": exp.BitwiseAndAgg.from_arg_list,
        "BITWISE_OR_AGG": exp.BitwiseOrAgg.from_arg_list,
        "BITWISE_XOR_AGG": exp.BitwiseXorAgg.from_arg_list,
        # Array functions
        "ALL_MATCH": exp.ArrayAll.from_arg_list,
        "ANY_MATCH": exp.ArrayAny.from_arg_list,
        "ARRAY_SORT": exp.ArraySort.from_arg_list,
        "ARRAY_DISTINCT": exp.ArrayDistinct.from_arg_list,
        "ARRAY_EXCEPT": exp.ArrayExcept.from_arg_list,
        "ARRAY_JOIN": exp.ArrayToString.from_arg_list,
        "ARRAY_MAX": exp.ArrayMax.from_arg_list,
        "ARRAY_MIN": exp.ArrayMin.from_arg_list,
        "ARRAYS_OVERLAP": exp.ArrayOverlaps.from_arg_list,
        "ARRAYS_ZIP": lambda args: exp.ArraysZip(expressions=args),
        "ARRAY_INTERSECT": exp.ArrayIntersect.from_arg_list,
        "ARRAY_POSITION": exp.ArrayPosition.from_arg_list,
        "ARRAY_REMOVE": exp.ArrayRemove.from_arg_list,
        "ARRAY_CONTAINS": exp.ArrayContains.from_arg_list,
        # Map functions
        "MAP_CONCAT": exp.MapCat.from_arg_list,
        "MAP_FROM_ENTRIES": exp.MapFromEntries.from_arg_list,
        # JSON / misc
        "FROM_JSON": exp.ParseJSON.from_arg_list,
        "GET_USER_ID": lambda args: exp.CurrentUser(),
        "REGEXP_SUBSTR": exp.RegexpExtract.from_arg_list,
        "SLICE": exp.ArraySlice.from_arg_list,
    }

    PROPERTY_PARSERS = {
        **HiveParser.PROPERTY_PARSERS,
        # LIFECYCLE n — MaxCompute table retention in days. Stored as a generic
        # exp.Property with a Var key so no custom expression class is needed and
        # sqlglot's PROPERTIES_LOCATION contract is not broken.
        "LIFECYCLE": lambda self: self.expression(
            exp.Property(this=exp.var("LIFECYCLE"), value=self._parse_number())
        ),
        "RANGE": lambda self: self._parse_range_clustered_by(),
        "AUTO": lambda self: self._parse_auto_partition(),
        "INTO": lambda self: self._parse_shards(),
        "USING": lambda self: self._parse_external_resource(),
        "RESOURCES": lambda self: self.expression(
            ViewResources(expressions=self._parse_csv(self._parse_string))
        ),
        "DISABLE": lambda self: self._parse_disable_rewrite(),
        "BUILD": lambda self: self._parse_view_build(),
    }

    STATEMENT_PARSERS = {
        **HiveParser.STATEMENT_PARSERS,
        TokenType.SHOW: lambda self: self._parse_show(),
    }

    QUERY_MODIFIER_PARSERS = {
        **HiveParser.QUERY_MODIFIER_PARSERS,
        TokenType.CLUSTER_BY: lambda self: (
            "cluster",
            self._parse_sort(exp.Cluster, TokenType.CLUSTER_BY),
        ),
        TokenType.SORT_BY: lambda self: self._parse_sort_modifier(),
    }

    SHOW_PARSERS = {
        "TABLES": lambda self: self._parse_show_listing("TABLES", scoped=True),
        "SCHEMAS": lambda self: self._parse_show_listing("SCHEMAS", scoped=True),
        "DATABASES": lambda self: self._parse_show_listing("DATABASES"),
        "FUNCTIONS": lambda self: self._parse_show_listing("FUNCTIONS"),
        "BUILTIN FUNCTIONS": lambda self: self._parse_show_listing("BUILTIN FUNCTIONS"),
        "PARTITIONS": lambda self: self._parse_show_target(
            "PARTITIONS", partition=True
        ),
        "TBLPROPERTIES": lambda self: self._parse_show_target(
            "TBLPROPERTIES", property_name=True
        ),
        "VERSIONS FOR MODEL": lambda self: self._parse_show_model_versions(),
        "SECURITYCONFIGURATION": lambda self: exp.Show(this="SECURITYCONFIGURATION"),
        "CREATE TABLE": lambda self: self._parse_show_target("CREATE TABLE"),
        "CREATE VIEW": lambda self: self._parse_show_target("CREATE VIEW"),
        "CREATE MATERIALIZED VIEW": lambda self: self._parse_show_target(
            "CREATE MATERIALIZED VIEW"
        ),
        "CREATE TASK": lambda self: self._parse_show_target("CREATE TASK"),
    }

    SHOW_TRIE = new_trie(key.split(" ") for key in SHOW_PARSERS)

    TRANSFER_PARSERS = {
        "READ": lambda self: self._parse_read(),
        "UNLOAD": lambda self: self._parse_unload(),
    }

    def parse(self, raw_tokens, sql):
        # Ordinary SQLGlot statements are parsed in semicolon-delimited chunks.
        # A script IF or BEGIN owns the delimiters of its child statements.
        boundary = True
        for index, token in enumerate(raw_tokens):
            if boundary and token.token_type not in (
                TokenType.STRING,
                TokenType.IDENTIFIER,
            ):
                if token.text.upper() in {
                    "BEGIN",
                    "IF",
                } or self._compound_definition_ahead(raw_tokens, index):
                    return self._parse_script_tokens(raw_tokens, sql)
            boundary = token.token_type == TokenType.SEMICOLON
        return super().parse(raw_tokens, sql)

    @staticmethod
    def _compound_definition_ahead(tokens, start):
        if tokens[start].token_type != TokenType.CREATE:
            return False
        if not any(
            token.token_type in {TokenType.FUNCTION, TokenType.VIEW}
            for token in tokens[start + 1 : start + 6]
        ):
            return False
        for index in range(start + 1, len(tokens) - 1):
            kind = tokens[index].token_type
            if kind == TokenType.SEMICOLON:
                break
            if (
                kind == TokenType.ALIAS
                and tokens[index + 1].token_type == TokenType.BEGIN
            ):
                return True
        return False

    def _parse_script_tokens(self, tokens, sql):
        self.reset()
        self.sql = sql
        self._tokens = tokens
        self._tokens_size = len(tokens)
        self._advance(0)
        statements = []
        while self._curr:
            if not self._match(TokenType.SEMICOLON):
                statements.append(self._parse_script_statement())
        self.check_errors()
        return statements

    def _parse_script_statement(self):
        if not self._curr or self._match(TokenType.SEMICOLON, advance=False):
            self.raise_error("Expected a script statement")
            return None
        start = self._index
        if self._compound_definition_ahead(self._tokens, start):
            return self._parse_statement()
        if self._match(TokenType.BEGIN):
            statements = []
            while self._curr and not self._match(TokenType.END, advance=False):
                if not self._match(TokenType.SEMICOLON):
                    statements.append(self._parse_script_statement())
            if not self._match(TokenType.END):
                self.raise_error("Expected END for the BEGIN block")
            return CompoundStatement(expressions=statements)
        if self._match_text_seq("IF"):
            condition = self._parse_disjunction()
            if condition is None:
                self.raise_error("Expected an IF condition")
            if isinstance(condition, exp.Tuple) and (
                not self._curr or self._match(TokenType.SEMICOLON, advance=False)
            ):
                self._retreat(start)
            else:
                true = self._parse_script_statement()
                false = (
                    self._parse_script_statement()
                    if self._match(TokenType.ELSE)
                    else None
                )
                return self.expression(
                    exp.IfBlock(this=condition, true=true, false=false)
                )

        while self._curr and not self._match(TokenType.SEMICOLON, advance=False):
            self._advance()
        tokens = self._tokens[start : self._index]
        self._match(TokenType.SEMICOLON)
        parser = type(self)(
            dialect=self.dialect,
            error_level=self.error_level,
            error_message_context=self.error_message_context,
            max_errors=self.max_errors,
        )
        return super(OdpsParser, parser).parse(tokens, self.sql)[0]

    def _parse_statement(self):
        if self._curr.token_type == TokenType.VAR:
            parse_command = self.TRANSFER_PARSERS.get(self._curr.text.upper())
            if parse_command:
                comments = self._curr.comments
                self._advance()
                statement = parse_command(self)
                statement.add_comments(comments, prepend=True)
                return statement
        if self._curr.token_type == TokenType.PARAMETER and self._curr.text == "@":
            self._advance()
            variable = self._parse_parameter()
            kind = None
            if self._match(TokenType.TABLE):
                if not self._match(TokenType.L_PAREN, advance=False):
                    self.raise_error("Expected a schema for a TABLE variable")
                kind = self._parse_schema(this=exp.var("TABLE"))
            elif not self._match(TokenType.COLON_EQ, advance=False):
                kind = self._parse_types(schema=True)
            value = None
            if self._match(TokenType.COLON_EQ):
                value = self._try_parse(self._parse_select) or self._parse_disjunction()
                if value is None:
                    self.raise_error("Expected a value after :=")
                if kind is None:
                    return self.expression(
                        exp.PropertyEQ(this=variable, expression=value)
                    )
            return self.expression(
                VariableDeclaration(this=variable, kind=kind, expression=value)
            )
        return super()._parse_statement()

    def _parse_set(self, unset=False, tag=False):
        if unset or tag:
            return super()._parse_set(unset=unset, tag=tag)
        item = self._try_parse(self._parse_complete_set_item)
        if item is not None:
            return exp.Set(expressions=[item])

        index = self._index
        start = self._curr
        while self._curr and not self._match(TokenType.EQ, advance=False):
            self._advance()
        if not self._curr or self._curr is start:
            self._retreat(index)
            return super()._parse_set(unset=unset, tag=tag)
        key = self._find_sql(start, self._prev)
        self._advance()
        value = self._find_sql(self._curr, self._tokens[-1]) if self._curr else ""
        self._advance(self._tokens_size - self._index)
        assignment = exp.EQ(this=exp.var(key), expression=exp.Var(this=value))
        return exp.Set(expressions=[exp.SetItem(this=assignment)])

    def _parse_complete_set_item(self):
        start = self._index
        item = self._parse_set_item()
        if self._curr or item is None:
            return None
        assignment = item.this
        if isinstance(assignment, exp.EQ) and isinstance(
            assignment.expression, exp.Var
        ):
            for index in range(start, self._index - 1):
                if self._tokens[index].token_type == TokenType.EQ:
                    value = self._find_sql(self._tokens[index + 1], self._prev)
                    assignment.set("expression", exp.Var(this=value))
                    break
        return item

    def _parse_transfer_table(self):
        table = self._parse_table_parts(schema=True)
        table.set("partition", self._parse_partition())
        return table

    def _parse_read(self):
        table = self._parse_table_parts(schema=True)
        columns = None
        if self._match(TokenType.L_PAREN, advance=False):
            columns = self._parse_wrapped_csv(self._parse_column)
            if not columns:
                self.raise_error("Expected column names in READ")
        table.set("partition", self._parse_partition())
        count = self._parse_number()
        node = self.expression(
            exp.Select(
                expressions=columns or [exp.Star()],
                from_=exp.From(this=table),
                limit=exp.Limit(expression=count) if count is not None else None,
            )
        )
        node.set("read", True)
        return node

    def _parse_unload(self):
        if not self._match(TokenType.FROM):
            self.raise_error("Expected FROM after UNLOAD")
        source = (
            self._parse_select(nested=True)
            if self._match(TokenType.L_PAREN, advance=False)
            else self._parse_transfer_table()
        )
        overwrite = self._match(TokenType.OVERWRITE)
        if not overwrite and not self._match(TokenType.INTO):
            self.raise_error("Expected INTO or OVERWRITE in UNLOAD")
        options = []
        while self._match_texts({"LOCATION", "ROW", "STORED", "WITH"}, advance=False):
            prop = self._parse_property()
            if not prop:
                break
            options.append(prop)
        if not any(isinstance(prop, exp.LocationProperty) for prop in options):
            self.raise_error("Expected a LOCATION in UNLOAD")
        node = exp.Export(this=source, options=options)
        node.set("transfer", "UNLOAD")
        node.set("overwrite", overwrite)
        return node

    def _parse_show_listing(self, kind, scoped=False):
        scope = None
        if scoped and self._match_set((TokenType.FROM, TokenType.IN)):
            scope = self._parse_id_var()
            if scope is None:
                self.raise_error("Expected a schema or project after FROM or IN")
        explicit_like = self._match(TokenType.LIKE)
        like = None
        if explicit_like or self._curr:
            like = self._parse_string() or self._parse_id_var()
        if explicit_like and like is None:
            if kind == "DATABASES" or self._curr:
                self.raise_error("Expected a pattern after LIKE")
            else:
                like = exp.to_identifier("LIKE")
        return self.expression(exp.Show(this=kind, scope=scope, like=like))

    def _parse_show_target(self, kind, partition=False, property_name=False):
        target = self._parse_table_parts(schema=True)
        if partition:
            target.set("partition", self._parse_partition())
        prop = None
        if property_name and self._match(TokenType.L_PAREN):
            prop = self._parse_string()
            if prop is None:
                self.raise_error("Expected property name in SHOW TBLPROPERTIES")
            self._match_r_paren()
        node = self.expression(exp.Show(this=kind, target=target))
        node.set("property_name", prop)
        return node

    def _parse_show_model_versions(self):
        node = self._parse_show_target("VERSIONS FOR MODEL")
        if self._match(TokenType.LIKE):
            node.set("like", self._parse_string() or self._parse_id_var())
        return node

    def _parse_describe(self):
        if self._match_text_seq("MODEL"):
            extended = self._match_text_seq("EXTENDED")
            node = DescribeModel(
                this=self._parse_table_parts(schema=True), kind="MODEL"
            )
            node.set("style", "EXTENDED" if extended else None)
            if self._match_text_seq("WITH", "VERSION"):
                node.set("version", self._parse_id_var())
            return self.expression(node)
        if self._prev.text.upper() != "EXPLAIN":
            return super()._parse_describe()

        subject = self._parse_select(nested=True)
        if not isinstance(subject, exp.Query):
            self.raise_error("Expected a query after EXPLAIN")
        return self.expression(exp.Describe(this=subject, kind="EXPLAIN"))

    def _parse_create(self):
        index = self._index
        replace = self._match_text_seq("OR", "REPLACE")
        if self._match_text_seq("MODEL"):
            return self._parse_create_model()
        if self._match_text_seq("TASK"):
            return self._parse_create_task(replace)
        if self._match_texts({"BLOOMFILTER", "BITMAP"}) and self._match(
            TokenType.INDEX
        ):
            return self._parse_create_typed_index(
                self._tokens[self._index - 2].text.upper()
            )
        if self._match_text_seq("ICEBERG", "TABLE"):
            return self._parse_iceberg_table(replace)
        if self._match_text_seq("OBJECT", "TABLE"):
            exists = self._parse_exists(not_=True)
            table = self._parse_table_parts(schema=True)
            return self.expression(
                exp.Create(
                    this=self._parse_schema(this=table),
                    kind="OBJECT TABLE",
                    replace=replace,
                    exists=exists,
                    properties=self._parse_properties(),
                )
            )
        secure = self._match_text_seq("SECURE")
        sql_function = self._match_text_seq("SQL", "FUNCTION")
        if sql_function or self._match(TokenType.VIEW):
            exists = self._parse_exists(not_=True)
            target = self._parse_table_parts(schema=True)
            if sql_function or (
                self._curr.token_type == TokenType.L_PAREN
                and self._next.token_type == TokenType.PARAMETER
            ):
                return self._parse_definition(
                    target, sql_function, replace, secure, exists
                )
        self._retreat(index)
        temporary = self._match(TokenType.TEMPORARY)
        if self._match(TokenType.FUNCTION):
            name = self._parse_table_parts(schema=True)
            if self._match(TokenType.ALIAS) and (
                implementation := self._parse_string()
            ):
                properties = []
                if temporary:
                    properties.append(exp.TemporaryProperty())
                udf = self.expression(
                    exp.Create(
                        this=name,
                        kind="FUNCTION",
                        expression=implementation,
                        properties=exp.Properties(expressions=properties)
                        if properties
                        else None,
                    )
                )
                if self._match(TokenType.USING):
                    resources = self._parse_csv(self._parse_udf_resource)
                    if not resources:
                        self.raise_error("Expected resources after USING")
                    udf.set("resources", resources)
                return udf
        self._retreat(index)
        return super()._parse_create()

    def _parse_definition(self, target, sql_function, replace, secure, exists):
        parameters = self._parse_wrapped_csv(self._parse_definition_parameter)
        returns = (
            self._parse_definition_parameter()
            if self._match_text_seq("RETURNS")
            else None
        )
        properties = self._parse_properties()
        if not self._match(TokenType.ALIAS):
            self.raise_error("Expected AS before the definition body")
        if self._match(TokenType.BEGIN, advance=False):
            definition = self._parse_script_statement()
        else:
            definition = self._parse_select() or self._parse_disjunction()
        if definition is None:
            self.raise_error("Expected a definition body")
        node = OdpsCreate(
            this=exp.UserDefinedFunction(
                this=target, expressions=parameters, wrapped=True
            ),
            kind="FUNCTION" if sql_function else "VIEW",
            replace=replace,
            exists=exists,
            properties=properties,
            expression=definition,
        )
        node.set("native_definition", True)
        node.set("secure", secure)
        node.set("return_variable", returns)
        return self.expression(node)

    def _parse_definition_parameter(self):
        if not self._match(TokenType.PARAMETER):
            return None
        name = self._parse_parameter()
        if self._match(TokenType.TABLE):
            columns = self._parse_wrapped_csv(self._parse_parameter_column)
            dtype = exp.Schema(this=exp.var("TABLE"), expressions=columns)
        else:
            dtype = self._parse_parameter_type()
        if dtype is None:
            self.raise_error("Expected a type for the definition parameter")
        node = VariableDeclaration(this=name, kind=dtype)
        if self._match(TokenType.EQ):
            node.set("default", self._parse_disjunction())
        if self._match(TokenType.COMMENT):
            node.set("comment", self._parse_string())
        return self.expression(node)

    def _parse_parameter_column(self):
        name = exp.Star() if self._match(TokenType.STAR) else self._parse_id_var()
        dtype = self._parse_parameter_type()
        if name is None or dtype is None:
            self.raise_error("Expected a name and type for the parameter column")
        constraints = []
        if self._match(TokenType.COMMENT):
            constraints.append(
                exp.ColumnConstraint(
                    kind=exp.CommentColumnConstraint(this=self._parse_string())
                )
            )
        return exp.ColumnDef(this=name, kind=dtype, constraints=constraints)

    def _parse_parameter_type(self):
        if self._match_texts({"ANY", "BLOB"}):
            return exp.var(self._prev.text.upper())
        return self._parse_types(schema=True)

    def _parse_disable_rewrite(self):
        if self._match_text_seq("REWRITE"):
            return DisableViewRewrite()
        self._retreat(self._index - 1)
        return None

    def _parse_view_build(self):
        if self._match_texts({"IMMEDIATE", "DEFERRED"}):
            return exp.BuildProperty(this=exp.var(self._prev.text.upper()))
        self._retreat(self._index - 1)
        return None

    def _parse_drop(self, exists=False, kind=None):
        if kind is None and self._match_text_seq("MODEL"):
            exists = exists or self._parse_exists()
            target = self._parse_table_parts(schema=True)
            if "tables" in exp.Drop.arg_types:
                return self.expression(
                    exp.Drop(kind="MODEL", tables=[target], exists=exists)
                )
            return self.expression(exp.Drop(kind="MODEL", this=target, exists=exists))
        if kind is not None:
            return super()._parse_drop(exists=exists, kind=kind)
        return super()._parse_drop(exists=exists)

    def _parse_function(
        self, functions=None, anonymous=False, optional_parens=True, any_token=False
    ):
        if self._match(TokenType.DCOLON):
            func = self._parse_function_call(
                anonymous=True, optional_parens=False, any_token=True
            )
            if func is None:
                self.raise_error("Expected a function call after ::")
            if isinstance(func, exp.Anonymous):
                func.set("builtin", True)
            return func
        if self._next.token_type == TokenType.COLON:
            index = self._index
            qualifiers = []
            while len(qualifiers) < 2 and self._next.token_type == TokenType.COLON:
                part = self._parse_id_var()
                if part is None:
                    break
                qualifiers.append(part)
                self._advance()
            if qualifiers and self._next.token_type == TokenType.L_PAREN:
                func = self._parse_function_call(
                    anonymous=True, optional_parens=False, any_token=True
                )
                if isinstance(func, exp.Anonymous):
                    func.set("qualifiers", qualifiers)
                    return func
            self._retreat(index)
        return super()._parse_function(
            functions=functions,
            anonymous=anonymous,
            optional_parens=optional_parens,
            any_token=any_token,
        )

    def _parse_create_model(self):
        exists = self._parse_exists(not_=True)
        model = self._parse_table_parts(schema=True)
        if not self._match_text_seq("WITH", "VERSION"):
            self.raise_error("Expected WITH VERSION in CREATE MODEL")
        version = self._parse_id_var()
        schema = self._parse_schema() if self._match_text_seq("INPUT") else None
        properties = []
        for kind in ("OPTIONS", "INFERENCEPARAMETERS"):
            if self._match_text_seq(kind):
                prop = self._parse_table_options()
                prop.set("kind", kind)
                properties.append(prop)
        if remaining := self._parse_properties():
            properties.extend(remaining.expressions)
        node = OdpsCreate(
            this=model,
            kind="MODEL",
            exists=exists,
            properties=exp.Properties(expressions=properties) if properties else None,
        )
        node.set("model_version", version)
        node.set("model_input", schema)
        return self.expression(node)

    def _parse_create_task(self, replace):
        exists = self._parse_exists(not_=True)
        name = self._parse_id_var()
        if not self._match_text_seq("SCHEDULE", "="):
            self.raise_error("Expected SCHEDULE = in CREATE TASK")
        schedule = self._parse_string()
        properties = (
            self._parse_wrapped_csv(self._parse_property)
            if self._match_text_seq("TASKPROPERTIES")
            else None
        )
        comment = self._parse_string() if self._match(TokenType.COMMENT) else None
        condition = self._parse_disjunction() if self._match(TokenType.WHEN) else None
        if not schedule or not self._match(TokenType.ALIAS):
            self.raise_error("Expected a schedule and AS before the task body")
        body = self._parse_statement()
        if body is None:
            self.raise_error("Expected a task body")
        node = OdpsCreate(
            this=name, kind="TASK", exists=exists, replace=replace, expression=body
        )
        node.set("schedule", schedule)
        node.set("task_properties", properties)
        node.set("task_comment", comment)
        node.set("task_condition", condition)
        return self.expression(node)

    def _parse_create_typed_index(self, kind):
        name = self._parse_id_var()
        if not name or not self._match(TokenType.ON):
            self.raise_error("Expected an index name followed by ON")
        self._match(TokenType.TABLE)
        table = self._parse_table_parts(schema=True)
        self._match_text_seq("FOR", "COLUMNS")
        columns = self._parse_wrapped_csv(self._parse_column)
        if not columns:
            self.raise_error("Expected indexed columns")
        idx_props = (
            self._parse_wrapped_csv(self._parse_property)
            if self._match_text_seq("IDXPROPERTIES")
            else None
        )
        index = exp.Index(
            this=name, table=table, params=exp.IndexParameters(columns=columns)
        )
        node = OdpsCreate(
            this=index, kind=f"{kind} INDEX", properties=self._parse_properties()
        )
        node.set("index_properties", idx_props)
        return self.expression(node)

    def _parse_iceberg_table(self, replace):
        exists = self._parse_exists(not_=True)
        table = self._parse_table_parts(schema=True)
        schema = self._parse_schema(this=table)
        if not isinstance(schema, exp.Schema) or not schema.expressions:
            self.raise_error("Expected column definitions for the Iceberg table")
        properties = [exp.IcebergProperty()]
        if self._match(TokenType.PARTITION_BY):
            properties.append(self._parse_partition_fields_property())
        if self._match_text_seq("WITH", "CONNECTION"):
            properties.append(
                self.expression(IcebergConnection(this=self._parse_id_var()))
            )
        if self._match_text_seq("OPTIONS"):
            properties.append(self._parse_table_options())
        if self._match_text_seq("LIFECYCLE"):
            properties.append(self.PROPERTY_PARSERS["LIFECYCLE"](self))
        return self.expression(
            exp.Create(
                this=schema,
                kind="TABLE",
                replace=replace,
                exists=exists,
                properties=exp.Properties(expressions=properties),
            )
        )

    def _parse_partition_field(self):
        if field := self._parse_function_call(anonymous=True, optional_parens=False):
            return self._parse_alias(field)
        return self._parse_expression()

    def _parse_partition_fields_property(self):
        fields = self._parse_wrapped_csv(self._parse_partition_field)
        if not fields:
            self.raise_error("Expected partition fields")
        prop = exp.PartitionedByProperty(this=exp.Tuple(expressions=fields))
        prop.set("field_transforms", True)
        return prop

    def _parse_partitioned_by(self):
        return (
            self._try_parse(super()._parse_partitioned_by)
            or self._parse_partition_fields_property()
        )

    def _parse_table_options(self):
        def parse_option():
            name = self._parse_id_var(any_token=True)
            if not name or not self._match(TokenType.EQ):
                self.raise_error("Expected a table option name followed by =")
            return self.expression(
                exp.EQ(this=name, expression=self._parse_disjunction())
            )

        return self.expression(
            TableOptions(expressions=self._parse_wrapped_csv(parse_option))
        )

    def _parse_shards(self):
        index = self._index - 1
        count = self._parse_number()
        if count is not None and self._match_text_seq("SHARDS"):
            lifecycle = (
                self._parse_number() if self._match_text_seq("HUBLIFECYCLE") else None
            )
            return self.expression(TableShards(this=count, lifecycle=lifecycle))
        self._retreat(index)
        return None

    def _parse_external_resource(self):
        if path := self._parse_string():
            return ExternalTableResource(this=path)
        return self._parse_property_assignment(exp.FileFormatProperty)

    def _parse_generated_as_identity(self):
        index = self._index
        if self._match_text_seq("ALWAYS", "AS") and self._match(
            TokenType.L_PAREN, advance=False
        ):
            body = self._parse_wrapped(self._parse_disjunction)
            if self._match_text_seq("STORED"):
                computed = exp.ComputedColumnConstraint(this=body, persisted=True)
                computed.set("async", self._match_text_seq("ASYNC"))
                return computed
        self._retreat(index)
        return super()._parse_generated_as_identity()

    def _parse_udf_resource(self):
        kind = (
            exp.var(self._prev.text.upper())
            if self._match_texts({"JAR", "FILE", "ARCHIVE"})
            else None
        )
        path = self._parse_string()
        if path is None:
            self.raise_error("Expected a function resource path")
        return exp.Property(this=kind, value=path)

    def _parse_version(self):
        if self._curr.token_type == TokenType.FOR:
            phrase = self._curr.text.upper().split()
            if len(phrase) < 2 or phrase[0] not in {"VERSION", "TIMESTAMP"}:
                return None
            self._advance()
            kind, modifier = phrase[0], " ".join(phrase[1:])
            start = self._parse_equality()
            if start is None:
                self.raise_error("Expected a time travel value")
            if modifier == "BETWEEN":
                if not self._match(TokenType.AND):
                    self.raise_error("Expected AND in time travel range")
                end = self._parse_equality()
                if end is None:
                    self.raise_error("Expected both bounds of time travel range")
                start = exp.Tuple(expressions=[start, end])
            return self.expression(
                exp.Version(this=kind, kind=modifier, expression=start)
            )
        return None

    def _parse_sort_modifier(self):
        keyword = self._curr.text.upper()
        if keyword == "SORT BY":
            return "sort", self._parse_sort(exp.Sort, TokenType.SORT_BY)
        self._advance()
        wrapped = self._match(TokenType.L_PAREN)
        columns = self._parse_csv(self._parse_column)
        if not columns:
            self.raise_error("Expected a column list in ZORDER BY")
        if wrapped:
            self._match_r_paren()
        zorder = self.expression(exp.Sort(expressions=columns))
        zorder.set("wrapped", wrapped)
        return "zorder", zorder

    def _parse_grant_principal(self):
        if self._match_text_seq("USER"):
            return self.expression(
                exp.GrantPrincipal(this=self._parse_id_var(), kind="USER")
            )
        return super()._parse_grant_principal()

    def _parse_parameter(self):
        native = self._prev.text == "@"
        node = super()._parse_parameter()
        if native:
            node.set("native", True)
        return node

    ALTER_PARSERS = {
        **HiveParser.ALTER_PARSERS,
        "ENABLE": lambda self: self._parse_alter_lifecycle(),
        "DISABLE": lambda self: self._parse_alter_lifecycle(),
        "COMPACT": lambda self: self._parse_compact(),
        "CREATE": lambda self: self._parse_snapshot_reference("CREATE"),
        "REPLACE": lambda self: self._parse_alter_table_replace(),
        "REBUILD": lambda self: self._parse_rebuild_index(),
    }

    def _parse_table_alias(self, alias_tokens=None):
        if (
            self._curr.token_type != TokenType.IDENTIFIER
            and self._curr.text.upper() == "LOCAL"
            and self._next.token_type == TokenType.ORDER_BY
        ):
            self.raise_error("Unexpected LOCAL before ORDER BY")
        return super()._parse_table_alias(alias_tokens=alias_tokens)

    def _parse_write_table(self, alias_tokens=None):
        table = self._parse_table(schema=True, parse_partition=True)
        if isinstance(table, exp.Table) and not self._match_text_seq(
            "EVOLVE", "COLUMNS", advance=False
        ):
            table.set("alias", self._parse_table_alias(alias_tokens=alias_tokens))
        return table

    def _parse_delete(self):
        if not self._match(TokenType.FROM):
            self.raise_error("Expected FROM after DELETE")
        return self.expression(
            exp.Delete(this=self._parse_write_table(), where=self._parse_where())
        )

    def _parse_update(self):
        table = self._parse_write_table(self.UPDATE_ALIAS_TOKENS)
        evolve = self._match_text_seq("EVOLVE", "COLUMNS")
        if not self._match(TokenType.SET):
            self.raise_error("Expected SET after UPDATE target")
        assignments = self._parse_csv(self._parse_equality)
        if not assignments or not all(isinstance(item, exp.EQ) for item in assignments):
            self.raise_error("Expected column assignments after SET")
        node = self.expression(
            exp.Update(
                this=table,
                expressions=assignments,
                from_=self._parse_from(joins=True),
                where=self._parse_where(),
            )
        )
        if evolve:
            node.set("evolve", True)
        return node

    def _parse_truncate_table(self):
        if not self._match(TokenType.TABLE):
            return super()._parse_truncate_table()
        table = self._parse_table_parts(schema=True)
        partitions = self._parse_csv(self._parse_partition)
        columns = None
        if self._match_text_seq("COLUMNS"):
            self._match_l_paren()
            columns = self._parse_csv(self._parse_id_var)
            if not columns:
                self.raise_error("Expected column names after COLUMNS")
            self._match_r_paren()
        node = self.expression(exp.TruncateTable(expressions=[table]))
        node.set("partitions", partitions or None)
        node.set("columns", columns)
        return node

    def _parse_alter_table_add(self):
        if self._match_text_seq("PARTITION", "FIELDS"):
            return [self._parse_alter_partition_fields("ADD")]
        if self._match_text_seq("COLUMNS") and self._match(
            TokenType.L_PAREN, advance=False
        ):
            return [
                exp.Schema(
                    expressions=self._parse_wrapped_csv(self._parse_nested_column_def)
                )
            ]
        if self._prev.text.upper() == "COLUMNS":
            self._retreat(self._index - 1)
        index = self._index
        exists = self._parse_exists(not_=True)
        if not self._match(TokenType.PARTITION, advance=False):
            self._retreat(index)
            return super()._parse_alter_table_add()

        def parse_partition():
            return self.expression(
                exp.AddPartition(
                    this=self._parse_partition(),
                    location=self._parse_property()
                    if self._match_text_seq("LOCATION", advance=False)
                    else None,
                )
            )

        first = parse_partition()
        first.set("exists", exists)
        additional = []
        while self._match(TokenType.PARTITION, advance=False):
            additional.append(parse_partition())
        first.set("additional_partitions", additional or None)
        return [first]

    def _parse_alter_table_drop(self):
        if self._match_text_seq("PARTITION", "FIELDS"):
            return [self._parse_alter_partition_fields("DROP")]
        if self._match_text_seq("BRANCH", advance=False) or self._match_text_seq(
            "TAG", advance=False
        ):
            return [self._parse_snapshot_reference("DROP")]
        if self._match_text_seq("OPTIONS"):
            options = self._parse_wrapped_csv(self._parse_id_var)
            if not options:
                self.raise_error("Expected options to drop")
            return [DropOptions(expressions=options)]
        return super()._parse_alter_table_drop()

    def _parse_alter_table_replace(self):
        if self._match_text_seq("PARTITION", "FIELDS"):
            return self._parse_alter_partition_fields("REPLACE")
        return self._parse_snapshot_reference("REPLACE")

    def _parse_alter_partition_fields(self, action):
        fields = self._parse_csv(self._parse_partition_field)
        replacement = None
        if action == "REPLACE":
            if not self._match(TokenType.WITH):
                self.raise_error("Expected WITH and replacement partition fields")
            replacement = exp.Tuple(
                expressions=self._parse_csv(self._parse_partition_field)
            )
        if not fields or (replacement is not None and not replacement.expressions):
            self.raise_error("Expected partition fields")
        return self.expression(
            PartitionFields(kind=action, expressions=fields, replacement=replacement)
        )

    def _parse_alter_table_set(self):
        if self._match_text_seq("OPTIONS"):
            return exp.AlterSet(expressions=[self._parse_table_options()])
        if self._match_text_seq("PARTITIONPROPERTIES"):
            properties = self._parse_wrapped_csv(self._parse_property)
            return exp.AlterSet(
                expressions=[PartitionProperties(expressions=properties)]
            )
        return super()._parse_alter_table_set()

    def _parse_nested_column_def(self):
        path = self._parse_column()
        return self._parse_column_def(
            path.to_dot()
            if isinstance(path, exp.Column) and len(path.parts) > 1
            else path
        )

    def _parse_alter_table_change(self):
        if self._match_text_seq("COLUMNS"):
            columns = self._parse_wrapped_csv(self._parse_column_change)
            return self.expression(ChangeColumns(expressions=columns))
        self._match(TokenType.COLUMN)
        return self._parse_column_change()

    def _parse_column_change(self):
        old = self._parse_column()
        if self._match_text_seq("RENAME", "TO"):
            return self.expression(exp.RenameColumn(this=old, to=self._parse_id_var()))
        if self._match(TokenType.COMMENT):
            return self.expression(
                exp.AlterColumn(this=old, comment=self._parse_string())
            )
        new = self._parse_id_var()
        dtype = self._parse_types(schema=True)
        if not old or not new or not dtype:
            self.raise_error(
                "Expected the old column, new column and type in CHANGE COLUMN"
            )
        comment = self._parse_string() if self._match(TokenType.COMMENT) else None
        return self.expression(
            exp.AlterColumn(this=old, rename_to=new, dtype=dtype, comment=comment)
        )

    def _parse_rebuild_index(self):
        kind = (
            self._prev.text.upper()
            if self._match_texts({"BLOOMFILTER", "BITMAP"})
            else None
        )
        if not self._match(TokenType.INDEX):
            return None
        name = (
            None
            if self._match_text_seq("AUTO", advance=False)
            else self._parse_id_var()
        )
        return RebuildIndex(this=name, kind=kind, auto=self._match_text_seq("AUTO"))

    def _parse_snapshot_reference(self, action):
        if action == "CREATE" and self._match_text_seq("OR", "REPLACE"):
            action = "CREATE OR REPLACE"
        if not self._match_texts({"BRANCH", "TAG"}):
            return None
        kind = self._prev.text.upper()
        exists = action in {"CREATE", "DROP"} and self._parse_exists(
            not_=action == "CREATE"
        )
        node = SnapshotReference(
            this=self._parse_id_var(), kind=kind, action=action, exists=exists
        )
        if action != "DROP":
            if self._match_text_seq("AS", "OF", "VERSION"):
                node.set("version", self._parse_number())
            if self._match_text_seq("RETAIN"):
                node.set("retain_days", self._parse_retention_days())
            if kind == "BRANCH" and self._match_text_seq(
                "WITH", "SNAPSHOT", "RETENTION"
            ):
                count = self._parse_number()
                if self._match_text_seq("SNAPSHOTS"):
                    node.set("min_snapshots", count)
                    count = self._parse_number()
                if count is not None:
                    node.set("snapshot_days", self._parse_retention_days(count))
        return self.expression(node)

    def _parse_retention_days(self, count=None):
        count = count if count is not None else self._parse_number()
        if count is None or not self._match_text_seq("DAYS"):
            self.raise_error("Expected a retention period in DAYS")
        return count

    def _parse_alter_lifecycle(self):
        operation = self._prev.text.upper()
        if self._match_text_seq("LIFECYCLE"):
            return exp.var(f"{operation} LIFECYCLE")
        return None

    def _parse_compact(self):
        mode = self._parse_string()
        return (
            exp.Command(
                this="COMPACT", expression=self._find_sql(self._prev, self._prev)
            )
            if mode is not None
            else None
        )

    def _parse_select_query(
        self,
        nested=False,
        table=False,
        parse_subquery_alias=True,
        parse_set_operation=True,
    ):
        # FROM-first queries and multi-inserts share the same source production.
        if self._match(TokenType.WITH, advance=False):
            cte = self._parse_with()
            if cte:
                statement = self._parse_statement()
                while isinstance(statement, exp.Subquery) and statement.is_wrapper:
                    statement = statement.this
                if isinstance(statement, exp.MultitableInserts) or (
                    statement is not None and "with_" in statement.arg_types
                ):
                    statement.set("with_", cte)
                    return statement
                self.raise_error("Expected a query or write statement after WITH")
                return cte

        if self._match(TokenType.FROM, advance=False):
            source = self._parse_from(joins=True)
            if self._match(TokenType.INSERT):
                branches = [self._parse_insert_branch()]
                while self._match(TokenType.INSERT):
                    branches.append(self._parse_insert_branch())
                return self.expression(
                    exp.MultitableInserts(
                        kind="FROM", expressions=branches, source=source
                    )
                )

            query = self._parse_source_select(parse_set_operation=False)
            if isinstance(query, exp.Select):
                if query.args.get("from_"):
                    self.raise_error("FROM-first query already has a source")
                query.set("from_", source)
                # Put joins at the same level as SELECT-first queries.
                query.set("joins", source.this.args.pop("joins", None))
            return self._parse_set_operations(query) if parse_set_operation else query

        query = super()._parse_select_query(
            nested=nested,
            table=table,
            parse_subquery_alias=parse_subquery_alias,
            parse_set_operation=parse_set_operation,
        )
        if isinstance(query, exp.Select) and not query.expressions:
            self.raise_error("Expected projections after SELECT")
        return query

    def _parse_source_select(self, parse_set_operation=True):
        clauses = self._parse_query_modifiers(exp.Select())
        query = self._parse_select(nested=True, parse_set_operation=False)
        if not isinstance(query, (exp.Select, exp.Subquery, exp.SetOperation)):
            self.raise_error("Expected SELECT after shared source or insert target")
            return query
        for key, value in clauses.args.items():
            if not isinstance(query, exp.Select) or query.args.get(key):
                self.raise_error(f"Unexpected or duplicate {key} clause before SELECT")
            query.set(key, value)
        return self._parse_set_operations(query) if parse_set_operation else query

    def _parse_maxcompute_insert_target(self):
        hint = self._parse_hint()
        overwrite = self._match(TokenType.OVERWRITE)
        if not overwrite and not self._match(TokenType.INTO):
            self.raise_error("Expected INTO or OVERWRITE after INSERT")

        local = overwrite and self._match_text_seq("LOCAL")
        if overwrite and self._match_text_seq("DIRECTORY"):
            target = self.expression(
                exp.Directory(
                    this=self._parse_string(),
                    local=local,
                    row_format=self._parse_row_format(match_row=True),
                )
            )
        else:
            if local:
                self.raise_error("Expected DIRECTORY after LOCAL")
            self._match(TokenType.TABLE)
            target = self._parse_insert_table()
        stored = None
        if isinstance(target, exp.Directory) and self._match_text_seq("STORED"):
            stored = self._parse_stored()
        exists = overwrite and self._parse_exists(not_=True)
        return self.expression(
            exp.Insert(
                this=target,
                overwrite=overwrite,
                exists=exists,
                hint=hint,
                stored=stored,
            )
        )

    def _parse_insert(self):
        insert = self._parse_maxcompute_insert_target()
        body = self._parse_derived_table_values() or self._parse_select(nested=True)
        if not isinstance(body, (exp.Query, exp.Values)):
            self.raise_error("Expected a query or VALUES after INSERT target")
        insert.set("expression", body)
        return insert

    def _parse_insert_branch(self):
        insert = self._parse_maxcompute_insert_target()
        query = self._parse_source_select()
        operands = [query]
        while operands:
            operand = operands.pop()
            if isinstance(operand, exp.SetOperation):
                operands.extend((operand.this, operand.expression))
            elif isinstance(operand, exp.Subquery):
                operands.append(operand.this)
            elif isinstance(operand, exp.Select) and operand.args.get("from_"):
                self.raise_error(
                    "Multi-insert branch SELECT uses the shared FROM source"
                )
        insert.set("expression", query)
        return insert

    def _parse_auto_partition(
        self,
    ) -> exp.PartitionedByProperty | exp.AutoRefreshProperty | None:
        if self._match(TokenType.PARTITION_BY):
            self._match_l_paren()
            expression = self._parse_expression()
            if expression is None:
                self.raise_error("Expected an expression in AUTO PARTITIONED BY")
            self._match_r_paren()
            prop = exp.PartitionedByProperty(this=expression)
            prop.set("auto", True)
            return prop
        return self._parse_auto_property()

    def _parse_range_clustered_by(self) -> exp.ClusteredByProperty:
        if not self._match_text_seq("CLUSTERED"):
            self._retreat(self._index - 1)
            return self._parse_dict_range(this="RANGE")
        prop = self._parse_clustered_by()
        prop.args["range"] = True
        return prop

    def _parse_clustered_by(self):
        if not self._match_text_seq("BY"):
            self.raise_error("Expected BY after CLUSTERED")
        auto = self._match_text_seq("AUTO")
        columns, sorted_by, buckets = None, None, None
        if self._match(TokenType.L_PAREN, advance=False):
            columns = self._parse_wrapped_csv(
                lambda: self._parse_ordered(self._parse_column)
            )
            if not columns:
                self.raise_error("Expected clustering columns")
            if self._match_text_seq("SORTED", "BY"):
                sorted_by = self._parse_wrapped_csv(
                    lambda: self._parse_ordered(self._parse_column)
                )
                if not sorted_by:
                    self.raise_error("Expected sort columns")
            if self._match(TokenType.INTO):
                buckets = self._parse_number()
                if buckets is None or not self._match_text_seq("BUCKETS"):
                    self.raise_error("Expected a bucket count followed by BUCKETS")
        prop = exp.ClusteredByProperty(
            expressions=columns, sorted_by=sorted_by, buckets=buckets
        )
        prop.set("auto", auto)
        return prop
