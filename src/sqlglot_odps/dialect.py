from __future__ import annotations

from sqlglot.dialects.hive import Hive
from sqlglot.tokens import TokenType

from sqlglot_odps.generator import OdpsGenerator
from sqlglot_odps.parser import OdpsParser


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

    Parser = OdpsParser
    Generator = OdpsGenerator
