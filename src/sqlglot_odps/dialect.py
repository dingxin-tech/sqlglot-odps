from __future__ import annotations

import re

from sqlglot.dialects.hive import Hive
from sqlglot.tokens import TokenType

from sqlglot_odps.generator import OdpsGenerator
from sqlglot_odps.parser import OdpsParser


_SQL_QUOTES_OR_COMMENTS = re.compile(
    r"'(?:\\[\s\S]|''|[^'\\])*'|\"(?:\\[\s\S]|\"\"|[^\"\\])*\"|`(?:``|[^`])*`"
    r"|--[^\r\n]*"
    r"|/(?P<slash_space>[ \t\r]*)\*(?P<star_space>[ \t\r]*)\+(?P<hint>.*?)\*(?P<end_space>[ \t\r]*)/"
    r"|/\*.*?\*/",
    re.DOTALL,
)


def _normalize_hint(match):
    if match["hint"] is None:
        return match[0]
    opening_space = match["slash_space"] + match["star_space"]
    return f"/*+{opening_space}{match['hint']}{match['end_space']}*/"


class Odps(Hive):
    ALIAS_POST_VERSION = False

    TIME_MAPPING = {
        "yyyy": "%Y",
        "yy": "%y",
        "mm": "%m",
        "dd": "%d",
        "hh": "%H",
        "mi": "%M",
        "ss": "%S",
        "ff3": "%f",
    }

    DATE_FORMAT = "'yyyy-mm-dd'"
    TIME_FORMAT = "'yyyy-mm-dd hh:mi:ss'"

    class Tokenizer(Hive.Tokenizer):
        COMMANDS = Hive.Tokenizer.COMMANDS - {TokenType.SHOW}
        KEYWORDS = {
            **Hive.Tokenizer.KEYWORDS,
            "EXPLAIN": TokenType.DESCRIBE,
            "LIFECYCLE": TokenType.KEY,
            "OPTION": TokenType.OPTION,
            "ZORDER BY": TokenType.SORT_BY,
            "TIMESTAMP AS OF": TokenType.FOR,
            "TIMESTAMP BETWEEN": TokenType.FOR,
            "VERSION AS OF": TokenType.FOR,
            "VERSION BETWEEN": TokenType.FOR,
        }

        def tokenize(self, sql):
            # Keep token offsets aligned with SQLGlot's original SQL string.
            normalized = _SQL_QUOTES_OR_COMMENTS.sub(_normalize_hint, sql)
            return super().tokenize(normalized)

    Parser = OdpsParser
    Generator = OdpsGenerator
