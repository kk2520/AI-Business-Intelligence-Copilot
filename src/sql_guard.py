"""Check SQL before it runs: one read-only SELECT on known tables.

This is the second layer. The first is where the SQL runs: a MySQL session that the
server keeps read-only, or a private in-memory copy. The rules are strict on purpose:
anything that is not known to be harmless is refused.
"""

import re
from dataclasses import dataclass

MAX_SQL_LENGTH = 10_000

_BLOCKED_WORDS = set(
    "insert update delete drop alter create truncate grant revoke rename call do handler "
    "load lock unlock set into outfile dumpfile attach detach pragma vacuum reindex execute "
    "prepare deallocate analyze explain describe show use kill shutdown flush reset procedure "
    "table recursive for commit rollback savepoint start begin install uninstall import "
    "materialized indexed".split()
)
_ALLOWED_FUNCTIONS = set(
    # Totals and window functions
    "count sum avg min max total stddev stddev_pop stddev_samp variance var_pop var_samp "
    "group_concat row_number rank dense_rank percent_rank cume_dist ntile lag lead "
    "first_value last_value nth_value "
    # Numbers
    "abs ceil ceiling floor round truncate mod power pow sqrt exp ln log log10 log2 sign "
    "greatest least "
    # Text
    "concat concat_ws lower upper trim ltrim rtrim left right substr substring length "
    "char_length replace instr locate "
    # Dates
    "date datetime time strftime julianday year month day quarter week weekday dayofweek "
    "dayofmonth dayofyear dayname monthname hour minute second date_format date_add date_sub "
    "datediff timestampdiff last_day extract str_to_date current_date curdate "
    # Conditions and conversion
    "coalesce ifnull nullif if iif cast convert".split()
)
# Words that can stand before "(" without being a function.
_KEYWORDS = set(
    "select from where and or not in on as by having join inner left right full outer cross "
    "natural union all except intersect distinct with when then else case end between like is "
    "null exists over partition order group limit offset filter using values interval any some "
    "rows range preceding following unbounded current row asc desc".split()
)
_END_OF_FROM = set("where group order having limit union except intersect window".split())
_TOKEN = re.compile(
    r"""\s+
    |(?P<text>'(?:[^']|'')*')
    |(?P<double>"(?:[^"]|"")*")
    |(?P<quoted>`(?:[^`]|``)*`)
    |(?P<number>\d+(?:\.\d*)?(?:[eE][+-]?\d+)?|\.\d+)
    |(?P<word>[^\W\d]\w*)
    |(?P<sign><=>|<>|!=|<=|>=|\|\||[-+*/%=<>(),.])""",
    re.VERBOSE,
)


class UnsafeSqlError(Exception):
    """The SQL is not allowed. The message is safe to show and says why."""


@dataclass(frozen=True)
class SafeQuery:
    """SQL that passed the check. Only check_sql() should create it."""

    sql: str
    tables: tuple[str, ...]


@dataclass
class _Level:
    """What is known inside one pair of brackets."""

    has_select: bool = False
    in_from: bool = False
    expects_table: bool = False


def check_sql(sql: str, tables: list[str], dialect: str) -> SafeQuery:
    """Return the query if it only reads from the given tables.

    Args:
        tables: Every table and view that may be used.
        dialect: "sqlite" or "mysql"; they disagree about double quotes.

    Raises:
        UnsafeSqlError: If anything is not clearly allowed.
    """
    sql = sql.strip()
    sql = sql.removesuffix(";").rstrip()
    if not sql:
        raise UnsafeSqlError("There is no SQL to run.")
    if len(sql) > MAX_SQL_LENGTH:
        raise UnsafeSqlError(f"The SQL is longer than {MAX_SQL_LENGTH:,} characters.")
    tokens = _split(sql, dialect)
    if not tokens or tokens[0][0] != "word" or tokens[0][1] not in ("select", "with"):
        raise UnsafeSqlError("Only queries that start with SELECT or WITH are allowed.")
    _check_words(tokens)
    names = _find_tables(tokens)
    temporary = _find_ctes(tokens)
    known = {name.lower() for name in tables} | temporary
    for name in names:
        if name.lower() not in known:
            raise UnsafeSqlError(f"The table '{name}' is not available.")
    used = dict.fromkeys(name for name in names if name.lower() not in temporary)
    return SafeQuery(sql, tuple(used))


def _split(sql: str, dialect: str) -> list[tuple[str, str]]:
    """Return (kind, value) for every token; names and words are cleaned up."""
    if "\\" in sql:
        # MySQL and SQLite read a backslash differently, which could hide a quote.
        raise UnsafeSqlError("Backslashes are not allowed.")
    for mark in ("--", "/*", "#"):
        if mark in re.sub(r"'(?:[^']|'')*'", "''", sql):
            raise UnsafeSqlError("Comments are not allowed in the SQL.")
    tokens, position = [], 0
    while position < len(sql):
        match = _TOKEN.match(sql, position)
        if match is None:
            if sql[position] == ";":
                raise UnsafeSqlError("Only one statement is allowed.")
            raise UnsafeSqlError(f"The character '{sql[position]}' is not allowed.")
        position = match.end()
        kind, value = match.lastgroup, match.group()
        if kind == "word":
            tokens.append(("word", value.lower()))
        elif kind == "quoted" or (kind == "double" and dialect == "sqlite"):
            quote = value[0]
            tokens.append(("name", value[1:-1].replace(quote * 2, quote)))
        elif kind == "double":
            tokens.append(("text", value))
        elif kind:
            tokens.append((kind, value))
    return tokens


def _check_words(tokens: list[tuple[str, str]]) -> None:
    for position, (kind, value) in enumerate(tokens):
        following = tokens[position + 1] if position + 1 < len(tokens) else ("", "")
        before = tokens[position - 1] if position else ("", "")
        is_call = following == ("sign", "(")
        if kind == "word" and value in _BLOCKED_WORDS and before != ("sign", "."):
            raise UnsafeSqlError(f"{value.upper()} is not allowed. Queries can only read data.")
        if not is_call or kind not in ("word", "name"):
            continue
        if kind == "word" and (value in _KEYWORDS or value in _ALLOWED_FUNCTIONS):
            continue
        if _is_cte(tokens, position):
            continue
        raise UnsafeSqlError(f"The function {value.upper()} is not on the list of allowed ones.")


def _is_cte(tokens: list[tuple[str, str]], position: int) -> bool:
    """Return True for the name in "WITH name (columns) AS (" and "WITH name AS ("."""
    if position == 0 or tokens[position][0] not in ("word", "name"):
        return False
    if tokens[position - 1] not in (("word", "with"), ("sign", ",")):
        return False
    end = position + 1
    if end < len(tokens) and tokens[end] == ("sign", "("):
        while end < len(tokens) and tokens[end] != ("sign", ")"):
            end += 1
        end += 1
    return tokens[end : end + 2] == [("word", "as"), ("sign", "(")]


def _find_ctes(tokens: list[tuple[str, str]]) -> set[str]:
    if tokens[0] != ("word", "with"):
        return set()
    return {tokens[i][1].lower() for i in range(len(tokens)) if _is_cte(tokens, i)}


def _find_tables(tokens: list[tuple[str, str]]) -> list[str]:
    """Return every name in the place of a table, at every level of brackets."""
    names, levels = [], [_Level()]
    for position, (kind, value) in enumerate(tokens):
        level = levels[-1]
        if (kind, value) == ("sign", "("):
            # In "FROM ((a))" the inner bracket still holds a table.
            levels.append(_Level(in_from=level.expects_table, expects_table=level.expects_table))
            level.expects_table = False
        elif (kind, value) == ("sign", ")"):
            levels.pop()
            if not levels:
                raise UnsafeSqlError("The brackets do not match.")
        elif kind == "word" and value in ("select", "with"):
            levels[-1] = _Level(has_select=True)
        elif kind == "word" and value == "from" and level.has_select:
            level.in_from = level.expects_table = True
        elif kind == "word" and value == "join":
            level.in_from = level.expects_table = True
        elif kind == "word" and value in _END_OF_FROM:
            level.in_from = False
        elif (kind, value) == ("sign", ",") and level.in_from:
            level.expects_table = True
        elif level.expects_table:
            following = tokens[position + 1] if position + 1 < len(tokens) else ("", "")
            if kind not in ("word", "name") or following in (("sign", "."), ("sign", "(")):
                # "database.table" could reach the system tables of the server.
                raise UnsafeSqlError("Use a plain table name after FROM and JOIN.")
            names.append(value)
            level.expects_table = False
    if len(levels) != 1:
        raise UnsafeSqlError("The brackets do not match.")
    if levels[0].expects_table:
        raise UnsafeSqlError("A table name is missing after FROM or JOIN.")
    return names
