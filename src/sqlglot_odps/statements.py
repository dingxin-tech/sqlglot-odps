from __future__ import annotations

from enum import Enum

from sqlglot import exp, parse

from sqlglot_odps.dialect import Odps
from sqlglot_odps.expressions import CompoundStatement, VariableDeclaration


class StatementKind(str, Enum):
    DDL = "DDL"
    DML = "DML"
    DQL = "DQL"
    MIXED = "MIXED"
    OTHER = "OTHER"
    UNKNOWN = "UNKNOWN"


def statement_kind(statement: exp.Expr) -> StatementKind:
    """Classify an already parsed MaxCompute statement or script block."""
    if isinstance(statement, exp.Block):
        return _block_kind(statement)
    while isinstance(statement, exp.Subquery) and statement.is_wrapper:
        statement = statement.this

    # SQLGlot's Insert implements both DML and DDL. Its query supplies rows to write.
    if isinstance(
        statement, (exp.DML, exp.MultitableInserts, exp.LoadData, exp.Export)
    ):
        return StatementKind.DML
    if isinstance(statement, (exp.Create, exp.Alter, exp.Drop, exp.TruncateTable)):
        return StatementKind.DDL
    if isinstance(statement, (exp.Select, exp.SetOperation, exp.Describe, exp.Show)):
        return StatementKind.DQL
    if isinstance(statement, (exp.Set, exp.Use, exp.Grant, exp.Revoke, exp.Analyze)):
        return StatementKind.OTHER
    if isinstance(statement, (CompoundStatement, exp.IfBlock, VariableDeclaration)):
        children = (
            statement.expressions
            if isinstance(statement, CompoundStatement)
            else (
                [statement.args.get("true"), statement.args.get("false")]
                if isinstance(statement, exp.IfBlock)
                else []
            )
        )
        if any(
            statement_kind(child) is StatementKind.UNKNOWN
            for child in children
            if child is not None
        ):
            return StatementKind.UNKNOWN
        return StatementKind.OTHER
    if isinstance(statement, exp.PropertyEQ) and isinstance(
        statement.this, exp.Parameter
    ):
        return StatementKind.OTHER
    return StatementKind.UNKNOWN


def _block_kind(block: exp.Block) -> StatementKind:
    statements = [
        statement
        for statement in block.expressions
        if statement is not None and not isinstance(statement, exp.Semicolon)
    ]
    kinds = {
        statement_kind(statement)
        for statement in statements
        if not isinstance(statement, exp.Set)
    }
    if not kinds:
        return StatementKind.OTHER if statements else StatementKind.UNKNOWN
    if StatementKind.UNKNOWN in kinds:
        return StatementKind.UNKNOWN
    if len(kinds) > 1:
        return StatementKind.MIXED
    return kinds.pop()


def parse_script(sql: str) -> exp.Block:
    """Parse one submitted SQL script and keep its statements in order."""
    return exp.Block(
        expressions=[
            statement
            for statement in parse(sql, read=Odps)
            if statement is not None and not isinstance(statement, exp.Semicolon)
        ]
    )


def classify_script(sql: str) -> StatementKind:
    """Classify a submitted script as a unit, excluding SET from its operation kinds."""
    return statement_kind(parse_script(sql))


def classify(sql: str) -> list[StatementKind]:
    """Classify each statement in order, skipping empty statements and comments.

    SQLGlot parse/token errors propagate. A successfully parsed opaque command
    or expression outside the supported statement families is UNKNOWN.
    """
    return [statement_kind(statement) for statement in parse_script(sql).expressions]
