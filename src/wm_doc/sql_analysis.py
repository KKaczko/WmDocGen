"""Deterministic reading of a JDBC adapter's SQL template (never executed, no database).

The SQL is tokenized first: string literals, quoted identifiers, comments, `?` bind
parameters and DynamicSQL `${name}` substitutions are tokens of their own, so nothing inside
a literal or a comment is mistaken for SQL, and a substitution is never replaced by guessed
text. DynamicSQL replaces `${name}` as text, so it is also looked for inside literals, quoted
identifiers, names (`ORDERS_${YEAR}`) and comments. The tokens are then read for:

- the statement type (after any `WITH` list) and a called procedure; a PL/SQL block or several
  statements are read for the tables each statement names (`BLOCK`);
- the tables and views named after FROM, JOIN, INTO, UPDATE, DELETE, MERGE INTO and USING,
  with read or write access, also inside a table list in parentheses (`A JOIN (B JOIN C)`); a
  FROM inside a function call (`EXTRACT(YEAR FROM d)`) is not a table, Oracle's `DUAL` is not
  listed, and a `WITH` name hides a table only where the `WITH` defines it;
- clauses that matter for behaviour: WHERE, GROUP BY, ORDER BY, pagination (`OFFSET ...
  ROWS`, `FETCH FIRST|NEXT ... ROWS`, `ROWNUM`, `LIMIT`, `TOP`), set operations, FOR UPDATE;
- each bind parameter in order, with the column it is compared with or assigned to when the
  SQL shows it directly, and each substitution with where it stands. A column written with an
  alias also names its table when only one table of the statement has that alias.

Where FROM, JOIN or a target is followed by something that is neither a table nor a subquery,
the reading says so instead of leaving a table out silently.

Only identifiers and structure are kept; literal values never leave the tokenizer. The one
exception is `fixed_conditions`, which callers use on SQL text they are allowed to show and
never store. `sql_secret_label` says whether a text may be shown: it judges the values written
in it, not the names. Anything not understood becomes a note, and a note that may hide part of
the statement makes the status `partial`. The original SQL text is kept by the caller exactly as
configured.

Bump `SQL_ANALYSIS_VERSION` with every change of what is read: the analysis cache keeps the
reading.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field

from wm_doc.ir import SqlAnalysis, SqlBind, SqlObject, SqlPlaceholder
from wm_doc.secret_guard import (
    credential_label,
    is_secret_name,
    is_secret_text,
    secret_value_label,
)

SQL_ANALYSIS_VERSION = 3

MAX_SQL_CHARS = 200_000
MAX_FIXED_CONDITIONS = 30
MAX_FIXED_VALUES = 8
MAX_FIXED_VALUE_CHARS = 80

WORD = "word"
QUOTED = "quoted"
STRING = "string"
NUMBER = "number"
BIND = "bind"
NAMED_BIND = "named_bind"
PLACEHOLDER = "placeholder"
OP = "op"
PUNCT = "punct"

# Where a substitution stands (`SqlPlaceholder.contexts`).
IN_LITERAL = "inside a text literal"
IN_COMMENT = "inside a comment"
OBJECT_NAME = "object name"
SCHEMA_NAME = "schema name"
PROCEDURE_NAME = "procedure name"
PART_OF_NAME = "part of a name"
OTHER_TEXT = "other SQL text"
# In these places a substitution changes what the statement is, not only a value in it.
RUN_TIME_TEXT = frozenset({OBJECT_NAME, SCHEMA_NAME, PROCEDURE_NAME, PART_OF_NAME, OTHER_TEXT})

_NAME_KINDS = {WORD, QUOTED, PLACEHOLDER}
_PLACEHOLDER_RE = re.compile(r"\$\{([^}\n]{1,256})\}")
_COMPARISONS = {"=", "<>", "!=", "^=", "<", ">", "<=", ">="}
_ARITHMETIC = {"+", "-", "*", "/", "||", "%"}
_MIRRORED = {"<": ">", ">": "<", "<=": ">=", ">=": "<="}
_STATEMENTS = {"SELECT", "INSERT", "UPDATE", "DELETE", "MERGE"}
_CALLS = {"CALL", "EXEC", "EXECUTE"}
_SET_OPERATIONS = {"UNION", "INTERSECT", "MINUS", "EXCEPT"}


def _words(text: str) -> frozenset[str]:
    return frozenset(text.split())


# Words that never start a table name after FROM, JOIN, INTO, ...
_NOT_TABLES = _words(
    """
    SELECT WHERE SET VALUES ON USING WITH LATERAL ONLY TABLE JOIN INNER LEFT RIGHT FULL CROSS
    OUTER NATURAL GROUP ORDER HAVING UNION MINUS INTERSECT EXCEPT FETCH OFFSET FOR CONNECT START
    WINDOW LIMIT RETURNING WHEN THEN AS FROM INTO AND OR BY END
    """
)
# Words that may follow a table name without being its alias.
_NOT_ALIASES = _NOT_TABLES | _words(
    """
    PARTITION SUBPARTITION SAMPLE TABLESAMPLE PIVOT UNPIVOT VERSIONS MODEL MATCH_RECOGNIZE APPLY
    STRAIGHT_JOIN USE FORCE IGNORE DEFAULT OF OPTION QUALIFY OPTIMIZE LOG RETURN
    """
)
_TABLE_HINTS = _words(
    """
    NOLOCK READUNCOMMITTED READCOMMITTED READPAST REPEATABLEREAD SERIALIZABLE HOLDLOCK ROWLOCK
    PAGLOCK TABLOCK TABLOCKX UPDLOCK XLOCK NOWAIT
    """
)
_AGGREGATES = _words("COUNT SUM MIN MAX AVG LISTAGG STRING_AGG XMLAGG STDDEV VARIANCE")
# Words that start a statement of a PL/SQL block which is not a procedure call.
_BLOCK_WORDS = (
    _words(
        """
        BEGIN DECLARE IF FOR FORALL LOOP WHILE CASE NULL RETURN OPEN CLOSE FETCH COMMIT ROLLBACK
        SAVEPOINT RAISE EXIT CONTINUE GOTO END EXCEPTION PRAGMA LOCK SET WITH TRUNCATE CREATE
        ALTER DROP PIPE
        """
    )
    | _STATEMENTS
    | _CALLS
)
# Words that are never the end of a column name next to a comparison.
_KEYWORDS = _words(
    """
    WHERE AND OR NOT ON SET SELECT BY HAVING WHEN THEN ELSE CASE IN BETWEEN LIKE IS NULL ROWS ROW
    FIRST NEXT ANY ALL SOME EXISTS DATE TIMESTAMP INTERVAL
    """
)
# A value right after one of these is a whole operand, not the end of an expression.
_OPERAND_STARTS = _words("WHERE AND OR ON NOT HAVING WHEN LIKE BETWEEN")
# Words written as an operator between two operands, and words a single value may follow.
_OPERATOR_WORDS = _words(
    "LIKE ILIKE RLIKE REGEXP GLOB MATCH SIMILAR BETWEEN IN IS NOT ESCAPE COLLATE"
)
_VALUE_STARTS = _words("FROM TO WHERE AND OR ON WHEN THEN ELSE")
# Clauses whose literal values are no conditions.
_NOT_CONDITIONS = {"SELECT", "ORDER BY", "GROUP BY", "OFFSET", "FETCH", "LIMIT"}
_PSEUDO_TABLES = {"DUAL"}
_CLOSERS = {"[": "]", "{": "}", "(": ")", "<": ">"}
_PARTIAL = True
_INFO = False


@dataclass(frozen=True, slots=True)
class Token:
    kind: str
    text: str  # as written; quoted identifiers without quotes; "" for literals
    start: int  # the token is sql[start:end]
    end: int
    # The substitutions inside it: a `${name}` itself, or a name or literal built with some.
    names: tuple[str, ...] = ()

    @property
    def upper(self) -> str:
        return self.text.upper() if self.kind == WORD else ""

    def is_punct(self, char: str) -> bool:
        return self.kind == PUNCT and self.text == char

    def is_op(self, texts: set[str]) -> bool:
        return self.kind == OP and self.text in texts


@dataclass(frozen=True, slots=True)
class Tokens:
    tokens: list[Token]  # without comments and blanks
    notes: list[str]  # what is not closed
    in_comments: list[str]  # substitutions inside comments
    comments: list[tuple[int, int]]  # where the comments stand


def tokenize(sql: str) -> Tokens:
    """The tokens of `sql`; literal values are never kept."""
    tokens: list[Token] = []
    notes: list[str] = []
    in_comments: list[str] = []
    comments: list[tuple[int, int]] = []
    index = 0
    length = len(sql)

    def add(kind: str, text: str, end: int, names: tuple[str, ...] = ()) -> int:
        tokens.append(Token(kind, text, index, end, names))
        return end

    while index < length:
        char = sql[index]
        if char.isspace():
            index += 1
        elif sql.startswith("--", index):
            end = sql.find("\n", index)
            end = length if end < 0 else end + 1
            in_comments += _names_in(sql, index, end)
            comments.append((index, end))
            index = end
        elif sql.startswith("/*", index):
            end = sql.find("*/", index + 2)
            if end < 0:
                notes.append("a comment is not closed")
                end = length
            else:
                end += 2
            in_comments += _names_in(sql, index, end)
            comments.append((index, end))
            index = end
        elif char == "'" or (char in "nNqQ" and _quote_prefix(sql, index) is not None):
            string_end = _string_end(sql, index)
            if string_end is None:
                notes.append("a string literal is not closed")
                index = length
            else:  # the value is never kept
                index = add(STRING, "", string_end, _names_in(sql, index, string_end))
        elif char == '"':
            end = sql.find('"', index + 1)
            if end < 0:
                notes.append("a quoted identifier is not closed")
                index = length
            else:
                index = add(QUOTED, sql[index + 1 : end], end + 1, _names_in(sql, index, end))
        elif char == "?":
            index = add(BIND, "?", index + 1)
        elif char == ":" and index + 1 < length and sql[index + 1].isalpha():
            end, _ = _name_end(sql, index + 1)
            index = add(NAMED_BIND, sql[index + 1 : end], end)
        elif char.isalpha() or char == "_" or _substitution_at(sql, index) is not None:
            end, names = _name_end(sql, index)
            only = _substitution_at(sql, index)
            if only is not None and only.end() == end:
                index = add(PLACEHOLDER, names[0], end, names)
            else:
                index = add(WORD, sql[index:end], end, names)
        elif char.isdigit() or (char == "." and index + 1 < length and sql[index + 1].isdigit()):
            end = index + 1
            while end < length and (sql[end].isalnum() or sql[end] == "."):
                end += 1
            index = add(NUMBER, "", end)  # the value is never kept
        elif char in "(),;.{}[]":
            index = add(PUNCT, char, index + 1)
        else:
            two = sql[index : index + 2]
            if two in {"<=", ">=", "<>", "!=", "^=", "||", "=>", ":="}:
                index = add(OP, two, index + 2)
            else:
                index = add(OP, char, index + 1)
    return Tokens(tokens, notes, in_comments, comments)


def _substitution_at(sql: str, index: int) -> re.Match[str] | None:
    found = _PLACEHOLDER_RE.match(sql, index)
    return found if found is not None and found.group(1).strip() else None


def _names_in(sql: str, start: int, end: int) -> tuple[str, ...]:
    found = (match.group(1).strip() for match in _PLACEHOLDER_RE.finditer(sql, start, end))
    return tuple(name for name in found if name)


def _name_end(sql: str, index: int) -> tuple[int, tuple[str, ...]]:
    """The end of the name at `index`, and the substitutions written inside it."""
    names: list[str] = []
    while index < len(sql):
        found = _substitution_at(sql, index) if sql[index] == "$" else None
        if found is not None:
            names.append(found.group(1).strip())
            index = found.end()
        elif sql[index].isalnum() or sql[index] in "_$#":
            index += 1
        else:
            break
    return index, tuple(names)


def _quote_prefix(sql: str, index: int) -> tuple[int, bool] | None:
    """(characters before the quote, Oracle q-quoting) for `N'`, `Q'x`, `NQ'x`; else None."""
    upper = sql[index : index + 3].upper()
    if upper.startswith("NQ'"):
        return 2, True
    if upper.startswith("Q'"):
        return 1, True
    if upper.startswith("N'"):
        return 1, False
    return None


def _string_end(sql: str, index: int) -> int | None:
    """The end of the string literal at `index`, or None when it is not closed."""
    prefix = (0, False) if sql[index] == "'" else _quote_prefix(sql, index)
    assert prefix is not None
    quote = index + prefix[0]
    if prefix[1]:  # q'[...]' with any delimiter
        if quote + 1 >= len(sql):
            return None
        closer = _CLOSERS.get(sql[quote + 1], sql[quote + 1])
        end = sql.find(closer + "'", quote + 2)
        return None if end < 0 else end + 2
    position = quote + 1
    while True:
        end = sql.find("'", position)
        if end < 0:
            return None
        if not sql.startswith("''", end):
            return end + 1
        position = end + 2


Parts = tuple[str, ...]  # an identifier chain, `("t", "id")`


@dataclass
class _Level:
    """One nesting level: the statement, a subquery, or something else in parentheses."""

    clause: str = ""  # the last clause keyword at this level
    query: bool = True  # a statement, subquery or table list (False: an expression or a list)
    source: bool = False  # it stands after FROM or JOIN: an alias may follow it
    column: Parts | None = None  # `column IN (`: the column its items are compared with
    operator: str = ""  # IN, NOT IN, or "value of" for a VALUES list
    item: int = 0  # the number of commas passed


@dataclass
class _Object:
    name: str
    schema: str | None
    read: bool = False
    write: bool = False
    clauses: list[str] = field(default_factory=list)


@dataclass
class _Bind:
    column: Parts | None = None
    operator: str | None = None
    role: str = "value"


@dataclass
class _Substitution:
    count: int = 0
    contexts: list[str] = field(default_factory=list)
    column: Parts | None = None


@dataclass(frozen=True)
class _Cte:
    name: str
    opens: int  # token indexes of the parentheses around its definition
    closes: int
    scope_end: int  # the name is known up to here
    recursive: bool


@dataclass(frozen=True)
class _Literal:
    """A literal value that meets a column: token indexes only, never the value."""

    column: Parts
    operator: str
    first: int
    last: int


@dataclass
class _State:
    tokens: list[Token]
    statement: str | None = None
    current: str = ""  # the statement being read; "" between the statements of a block
    start: int = 0  # the index of its keyword
    block: bool = False
    kinds: list[str] = field(default_factory=list)
    notes: list[tuple[str, bool]] = field(default_factory=list)
    objects: dict[tuple[str, str], _Object] = field(default_factory=dict)
    binds: list[_Bind] = field(default_factory=list)
    placeholders: dict[str, _Substitution] = field(default_factory=dict)
    literals: list[_Literal] = field(default_factory=list)
    ctes: list[_Cte] = field(default_factory=list)
    claimed: set[int] = field(default_factory=set)  # tokens read as part of an object name
    sources: set[int] = field(default_factory=set)  # parentheses after FROM or JOIN
    # Alias (or the name of a table without one) -> the tables it stands for anywhere in the
    # statement; None stands for a subquery, a CTE or a table known only at run time.
    aliases: dict[str, set[str | None]] = field(default_factory=dict)
    main_aliases: dict[str, tuple[str, str]] = field(default_factory=dict)
    target: tuple[str, str] | None = None  # what `UPDATE x` or `DELETE x FROM` names
    depth: int = 1
    main_sources: int = 0  # items of the main FROM, and how many of them are DUAL
    main_pseudo: int = 0
    aggregate: bool = False
    connect: bool = False
    joins: int = 0
    subqueries: int = 0
    where: bool = False
    nested_where: bool = False
    group_by: bool = False
    order_by: str | None = None
    pagination: list[str] = field(default_factory=list)
    set_operations: list[str] = field(default_factory=list)
    for_update: bool = False
    insert_columns: list[str] = field(default_factory=list)
    column_list: set[int] = field(default_factory=set)  # the tokens of INSERT column lists
    # `"..."` is a name, but MySQL and SQL Server may write a text that way (`sql_secret_label`).
    quoted_names: bool = False  # one of them is certainly a name, so all are
    quoted_values: dict[int, Parts | None] = field(default_factory=dict)  # and the column met

    def note(self, text: str, partial: bool = _PARTIAL) -> None:
        if (text, partial) not in self.notes:
            self.notes.append((text, partial))

    @property
    def partial(self) -> bool:
        return any(partial for _, partial in self.notes)

    def upper(self, index: int) -> str:
        return self.tokens[index].upper if 0 <= index < len(self.tokens) else ""

    def punct(self, index: int, char: str) -> bool:
        return 0 <= index < len(self.tokens) and self.tokens[index].is_punct(char)

    def table_of(self, column: Parts | None) -> str | None:
        """The table a column's alias names: the only one with that alias, named only once.

        In a self-join (`EMP e JOIN EMP m`) the alias tells the two apart, so it stays.
        """
        if column is None or len(column) != 2:
            return None
        tables = self.aliases.get(column[0].casefold(), set())
        table = next(iter(tables)) if len(tables) == 1 else None
        if table is None or sum(table in known for known in self.aliases.values()) != 1:
            return None
        return table


def analyze_sql(sql: str) -> SqlAnalysis:
    """The structure of one SQL template; `not_analysed` when it is empty or too long."""
    if not sql.strip():
        return SqlAnalysis(status="not_analysed", notes=["the SQL template is empty"])
    if len(sql) > MAX_SQL_CHARS:
        return SqlAnalysis(status="not_analysed", notes=["the SQL template is too long"])
    state, procedure = _read(sql)
    return SqlAnalysis(
        status="partial" if state.partial else "analysed",
        statement=state.statement or "OTHER",
        objects=[
            SqlObject(
                name=item.name,
                schema_name=item.schema,
                access="read-write"
                if item.read and item.write
                else ("write" if item.write else "read"),
                clauses=item.clauses,
            )
            for item in state.objects.values()
        ],
        procedure=procedure,
        ctes=list(dict.fromkeys(cte.name for cte in state.ctes)),
        joins=state.joins,
        subqueries=state.subqueries,
        where=state.where,
        nested_where=state.nested_where,
        single_row=_single_row(state),
        group_by=state.group_by,
        order_by=state.order_by,
        pagination=state.pagination,
        set_operations=state.set_operations,
        for_update=state.for_update,
        binds=[
            SqlBind(
                position=position,
                column=_joined(bind.column),
                table=state.table_of(bind.column),
                operator=bind.operator,
                role=bind.role,
            )
            for position, bind in enumerate(state.binds, start=1)
        ],
        placeholders=[
            SqlPlaceholder(
                name=name,
                occurrences=item.count,
                contexts=item.contexts,
                column=_joined(item.column),
                table=state.table_of(item.column),
            )
            for name, item in state.placeholders.items()
        ],
        notes=[text for text, _ in state.notes],
    )


def _read(sql: str) -> tuple[_State, str | None]:
    lexed = tokenize(sql)
    state = _State(lexed.tokens)
    for text in lexed.notes:
        state.note(text)
    state.ctes = _find_ctes(lexed.tokens)
    procedure = _statement(state)
    if state.statement is None:
        state.note("the statement type is not recognised")
    _scan(state)
    for name in lexed.in_comments:
        _substitute(state, name, IN_COMMENT, None)
    _resolve_target(state)
    if state.statement in _STATEMENTS:
        if len(set(state.kinds)) > 1:
            state.statement = "BLOCK"
        elif (
            state.statement != "SELECT"
            and not state.partial
            and not any(item.write for item in state.objects.values())
        ):
            state.note(f"the table the {state.statement} changes is not recognised")
    return state, procedure


def _joined(parts: Parts | None) -> str | None:
    return ".".join(parts) if parts else None


def _single_row(state: _State) -> bool:
    """Whether the main SELECT returns one row by its form: an aggregate, or only DUAL."""
    if state.statement != "SELECT" or state.set_operations or state.group_by or state.connect:
        return False
    return state.aggregate or state.main_sources == state.main_pseudo


# --- WITH lists -----------------------------------------------------------------------------


def _find_ctes(tokens: list[Token]) -> list[_Cte]:
    """The names every `WITH name AS (...)` list defines, with where each is known."""
    closes = _matching(tokens)
    around: list[int] = []
    found: list[_Cte] = []
    for index, token in enumerate(tokens):
        if token.is_punct("("):
            around.append(index)
        elif token.is_punct(")") and around:
            around.pop()
        elif token.upper == "WITH":
            end = closes.get(around[-1], len(tokens)) if around else len(tokens)
            found += _with_list(tokens, index, closes, end)[0]
    return found


def _matching(tokens: list[Token]) -> dict[int, int]:
    """The closing parenthesis of each opening one that has one."""
    stack: list[int] = []
    closes: dict[int, int] = {}
    for index, token in enumerate(tokens):
        if token.is_punct("("):
            stack.append(index)
        elif token.is_punct(")") and stack:
            closes[stack.pop()] = index
    return closes


def _with_list(
    tokens: list[Token], index: int, closes: dict[int, int], scope_end: int
) -> tuple[list[_Cte], int]:
    """The definitions after the WITH at `index`, and the index after them.

    Empty for another WITH (`START WITH`, `WITH (NOLOCK)`, `WITH UR`): only the shape
    `name [(columns)] AS [[NOT] MATERIALIZED] (` is a definition.
    """

    def upper(position: int) -> str:
        return tokens[position].upper if position < len(tokens) else ""

    found: list[_Cte] = []
    after = index + 1
    keyword = upper(after) == "RECURSIVE"
    cursor = after + 1 if keyword else after
    while cursor < len(tokens) and tokens[cursor].kind in {WORD, QUOTED}:
        name = tokens[cursor].text
        cursor += 1
        if cursor in closes:
            cursor = closes[cursor] + 1
        if upper(cursor) != "AS":
            break
        cursor += 1
        while upper(cursor) in {"NOT", "MATERIALIZED"}:
            cursor += 1
        if cursor not in closes:
            break
        recursive = keyword or _has_set_operation(tokens, cursor, closes[cursor])
        found.append(_Cte(name, cursor, closes[cursor], scope_end, recursive))
        after = cursor = closes[cursor] + 1
        if upper(cursor) in {"SEARCH", "CYCLE"}:  # Oracle's clauses for a recursive definition
            while cursor < len(tokens) and tokens[cursor].upper not in _STATEMENTS:
                cursor += 1
            after = cursor
        if cursor >= len(tokens) or not tokens[cursor].is_punct(","):
            break
        cursor += 1
    return found, after


def _has_set_operation(tokens: list[Token], opens: int, closes: int) -> bool:
    depth = 0
    for token in tokens[opens + 1 : closes]:
        if token.is_punct("("):
            depth += 1
        elif token.is_punct(")"):
            depth -= 1
        elif depth == 0 and token.upper in _SET_OPERATIONS:
            return True
    return False


def _names_a_cte(state: _State, index: int, name: str) -> bool:
    """Whether the unqualified `name` at `index` is a WITH name rather than a table.

    Inside its own definition it is the table of that name, unless the definition is
    recursive (WITH RECURSIVE, or a UNION, as Oracle, SQL Server and Db2 write recursion).
    """
    for cte in reversed(state.ctes):
        if cte.name.casefold() == name.casefold() and cte.opens < index < cte.scope_end:
            if index > cte.closes:
                return True
            if cte.recursive:
                state.note(
                    f"`{name}` inside its own WITH definition is read as a recursive reference",
                    _INFO,
                )
                return True
    return False


# --- the statement --------------------------------------------------------------------------


def _statement(state: _State) -> str | None:
    """Set the statement type and keyword index; return a called procedure's name."""
    tokens = state.tokens
    index = 0
    while state.punct(index, "(") or state.punct(index, "{"):
        index += 1
    if index + 1 < len(tokens) and tokens[index].kind == BIND and tokens[index + 1].text == "=":
        index += 2  # `{? = call function(?)}`
    first = state.upper(index)
    if first == "WITH":
        index = _with_list(tokens, index, _matching(tokens), len(tokens))[1]
        first = state.upper(index)
    state.start = index
    if first in _STATEMENTS:
        state.statement = state.current = first
        state.kinds = [first]
        return None
    if first in _CALLS:
        state.statement = state.current = "CALL"
        return _procedure(state, index + 1)[0]
    if first not in {"BEGIN", "DECLARE"}:
        state.current = "OTHER"
        return None
    state.block = True
    state.statement = "BLOCK"
    if first == "BEGIN" and state.upper(index + 1) not in _BLOCK_WORDS:
        procedure, after = _procedure(state, index + 1)
        if state.punct(after, "("):
            after = _after_parentheses(tokens, after)
        if after > index + 1 and state.punct(after, ";"):
            state.statement = "CALL"
            rest = tokens[after + 2 :]
            if state.upper(after + 1) != "END" or any(token.kind != PUNCT for token in rest):
                state.note(
                    "a PL/SQL block is read only for its first procedure call and the tables "
                    "its statements name"
                )
            return procedure
    state.note("a PL/SQL block is read only for the tables its statements name")
    return None


def _procedure(state: _State, index: int) -> tuple[str | None, int]:
    """The procedure named at `index` (None when known only at run time), and what follows."""
    parts, after = _chain(state.tokens, index)
    names = _claim(state, index, after)
    if names:
        state.note(
            f"the procedure name `{'.'.join(parts)}` holds a substitution: the procedure is "
            "known only at run time"
        )
        for name in names:
            _substitute(state, name, PROCEDURE_NAME, None)
        return None, after
    return _joined(tuple(parts)), after


def _after_parentheses(tokens: list[Token], index: int) -> int:
    """The index after the parenthesis that closes the one at `index`."""
    depth = 0
    while index < len(tokens):
        if tokens[index].is_punct("("):
            depth += 1
        elif tokens[index].is_punct(")"):
            depth -= 1
            if depth == 0:
                return index + 1
        index += 1
    return index


def _part(token: Token) -> str:
    return f"${{{token.text}}}" if token.kind == PLACEHOLDER else token.text


def _chain(tokens: list[Token], index: int) -> tuple[list[str], int]:
    """An identifier chain `a.b.c` starting at `index`: (parts, index after it)."""
    parts: list[str] = []
    while index < len(tokens) and tokens[index].kind in _NAME_KINDS:
        parts.append(_part(tokens[index]))
        index += 1
        if (
            index + 1 < len(tokens)
            and tokens[index].is_punct(".")
            and tokens[index + 1].kind in _NAME_KINDS
        ):
            index += 1
            continue
        break
    return parts, index


def _chain_before(tokens: list[Token], index: int) -> Parts | None:
    """The column that ends at `index` (inclusive); None when it is part of an expression."""
    parts: list[str] = []
    while index >= 0 and tokens[index].kind in _NAME_KINDS:
        if tokens[index].upper in _KEYWORDS:
            break
        parts.append(_part(tokens[index]))
        index -= 1
        if index >= 1 and tokens[index].is_punct("."):
            index -= 1
            continue
        break
    if index >= 0 and tokens[index].is_op(_ARITHMETIC):
        return None  # `a + b = ?` compares a sum, not `b`
    return tuple(reversed(parts)) if parts else None


def _claim(state: _State, start: int, end: int) -> list[str]:
    """Mark tokens as read here; the substitutions they hold."""
    state.claimed.update(range(start, end))
    return [name for token in state.tokens[start:end] for name in token.names]


# --- the clauses ----------------------------------------------------------------------------


def _scan(state: _State) -> None:
    levels = [_Level(clause=state.current)]
    for index, token in enumerate(state.tokens):
        level = levels[-1]
        state.depth = len(levels)
        if token.names and index not in state.claimed:
            _placeholders(state, index, level)
        if token.kind == PUNCT:
            _punctuation(state, index, levels)
        elif token.kind == BIND:
            state.binds.append(_bind(state, index, level))
        elif token.kind == NAMED_BIND:
            state.note("named bind variables (`:name`) are not JDBC parameters", _INFO)
        elif token.kind in {STRING, NUMBER}:
            if not token.names:
                _literal(state, index, levels)
        elif token.kind == QUOTED:
            _quoted(state, index, level)
        elif token.kind == WORD:
            word = token.upper
            if word == "ROWNUM":
                _paginate(state, "ROWNUM")
            elif word == "NULL":
                _null_test(state, index, levels)
            elif word in _AGGREGATES:
                _aggregate(state, index, levels)
            elif level.query:
                _word(state, index, level, top=len(levels) == 1)
    if len(levels) > 1:
        state.note("the parentheses are not balanced")


def _punctuation(state: _State, index: int, levels: list[_Level]) -> None:
    level = levels[-1]
    char = state.tokens[index].text
    if char == "(":
        levels.append(_opened(state, index, level))
        state.depth = len(levels)
        if index in state.sources and state.upper(index + 1) not in {"SELECT", "WITH"}:
            _table(state, index + 1, "FROM", read=True)
    elif char == ")":
        if len(levels) == 1:
            state.note("the parentheses are not balanced")
        elif levels.pop().source:
            _alias(state, index + 1, None)
    elif char == ";" and len(levels) == 1:
        rest = state.tokens[index + 1 :] if state.current else []
        if not state.block and any(token.kind != PUNCT for token in rest):
            state.note("the template holds more than one statement")
        state.current = level.clause = ""
    elif char == ",":
        level.item += 1
        if level.query and level.clause == "FROM":
            _table(state, index + 1, "FROM", read=True)
        elif level.query and level.clause == "UPDATE":
            state.note("an UPDATE names several tables: which of them it changes is not read")
            _table(state, index + 1, "UPDATE", read=True)


def _opened(state: _State, index: int, level: _Level) -> _Level:
    """The level the parenthesis at `index` opens."""
    source = index in state.sources
    if state.upper(index + 1) in {"SELECT", "WITH"}:
        state.subqueries += 1
        return _Level(clause="SELECT", source=source)
    if source:
        return _Level(clause="FROM", source=True)
    if state.upper(index + 1) in _STATEMENTS and any(cte.opens == index for cte in state.ctes):
        state.note("a data-changing statement inside a WITH definition is not read")
    before = state.upper(index - 1)
    if before == "IN":
        negated = state.upper(index - 2) == "NOT"
        return _Level(
            query=False,
            column=_chain_before(state.tokens, index - (3 if negated else 2)),
            operator="NOT IN" if negated else "IN",
        )
    if before == "VALUES" or (level.clause == "VALUES" and state.punct(index - 1, ",")):
        return _Level(query=False, operator="value of")
    return _Level(query=False)


def _word(state: _State, index: int, level: _Level, *, top: bool) -> None:
    word = state.upper(index)
    previous = state.upper(index - 1)
    following = state.upper(index + 1)
    if top and state.current == "" and word in _STATEMENTS:  # the next statement of a block
        state.current = level.clause = word
        state.start = index
        state.kinds.append(word)
        state.insert_columns = []
    statement = state.current
    first = top and index == state.start
    if word == "SELECT":
        level.clause = "SELECT"
        if following == "TOP" and top:
            _paginate(state, "TOP")
    elif word == "FROM":
        if previous == "DISTINCT" and state.upper(index - 2) in {"IS", "NOT"}:
            return  # `a IS DISTINCT FROM b` is a comparison
        deleted = previous == "DELETE"
        _table(state, index + 1, "DELETE" if deleted else "FROM", read=not deleted)
        level.clause = "FROM"
    elif word in {"JOIN", "STRAIGHT_JOIN"} or (word == "APPLY" and previous in {"CROSS", "OUTER"}):
        state.joins += 1
        _table(state, index + 1, "JOIN", read=True)
        level.clause = "FROM"
    elif word == "INSERT":
        if statement == "MERGE" and top:
            state.insert_columns = _columns(state, index + 1)
        elif (
            first
            and following not in {"INTO", "ALL", "FIRST"}
            and state.upper(index + 2) != "INTO"
            and _insert_target(state, index + 1)
        ):
            level.clause = "INTO"
    elif word == "INTO":
        if statement == "INSERT" and top and level.clause in {"INSERT", "INTO", "VALUES"}:
            if previous in {"ALL", "FIRST"} or level.clause in {"INTO", "VALUES"}:
                state.note("a multi-table INSERT is read for its target tables only", _INFO)
            _insert_target(state, index + 1)
            level.clause = "INTO"
        elif statement == "MERGE" and top and previous == "MERGE":
            _table(state, index + 1, "MERGE INTO", read=False)
            level.clause = "INTO"
    elif word == "VALUES":
        level.clause = "VALUES"
    elif word == "UPDATE":
        if previous == "FOR":
            state.for_update = True
        elif statement == "UPDATE" and first:
            state.target = _table(state, index + 1, "UPDATE", read=False)
            level.clause = "UPDATE"
        elif previous == "KEY":  # MySQL: ON DUPLICATE KEY UPDATE
            level.clause = "SET"
    elif word == "SET":
        level.clause = "SET"
    elif word == "DELETE":
        if statement == "DELETE" and first and following != "FROM":
            state.target = _table(state, index + 1, "DELETE", read=False)
    elif word == "USING":
        if statement == "MERGE" and top:
            _table(state, index + 1, "USING", read=True)
            level.clause = "USING"
        elif level.clause == "FROM" and not state.punct(index + 1, "("):
            _table(state, index + 1, "USING", read=True)  # DELETE FROM t USING u
    elif word == "WHERE":
        level.clause = "WHERE"
        state.where = state.where or top
        state.nested_where = state.nested_where or not top
    elif word == "BY" and previous == "GROUP":
        level.clause = "GROUP BY"
        state.group_by = state.group_by or top
    elif word == "BY" and previous in {"ORDER", "SIBLINGS"}:
        level.clause = "ORDER BY"
        if top:
            state.order_by = "top level"
        elif state.order_by is None:
            state.order_by = "subquery only"
    elif word in {"HAVING", "CONNECT", "START", "WINDOW", "RETURNING"}:
        level.clause = word
        state.connect = state.connect or word == "CONNECT"
    elif word in _SET_OPERATIONS:
        if word not in state.set_operations:
            state.set_operations.append(word)
        level.clause = word
    elif word == "FOR" and following in {"UPDATE", "SHARE", "READ", "FETCH", "XML", "JSON"}:
        level.clause = "FOR"
    elif word == "OFFSET":
        level.clause = "OFFSET"
        if top:
            _paginate(state, "OFFSET ... ROWS")
    elif word == "FETCH" and following in {"FIRST", "NEXT"}:
        level.clause = "FETCH"
        if top:
            _paginate(state, f"FETCH {following} ... ROWS")
    elif word == "LIMIT":
        level.clause = "LIMIT"
        if top:
            _paginate(state, "LIMIT")


def _paginate(state: _State, kind: str) -> None:
    if kind not in state.pagination:
        state.pagination.append(kind)


def _aggregate(state: _State, index: int, levels: list[_Level]) -> None:
    """Note an aggregate (not a window function) in the main SELECT list."""
    query = _query_level(levels)
    if query is not levels[0] or query.clause != "SELECT" or not state.punct(index + 1, "("):
        return
    after = _after_parentheses(state.tokens, index + 1)
    while state.upper(after) in {"KEEP", "FILTER", "WITHIN"}:
        after += 2 if state.upper(after) == "WITHIN" else 1  # WITHIN GROUP (...)
        after = _after_parentheses(state.tokens, after)
    if state.upper(after) != "OVER":
        state.aggregate = True


def _query_level(levels: list[_Level]) -> _Level:
    """The innermost statement, subquery or table list."""
    return next(level for level in reversed(levels) if level.query)


# --- tables ---------------------------------------------------------------------------------


def _insert_target(state: _State, index: int) -> bool:
    if _table(state, index, "INSERT INTO", read=False) is None:
        return False
    _, after = _chain(state.tokens, index)
    state.insert_columns = _columns(state, after)
    return True


def _columns(state: _State, index: int) -> list[str]:
    """The column list `(a, b)` at `index`; empty when there is none."""
    if not state.punct(index, "(") or state.upper(index + 1) in {"SELECT", "WITH"}:
        return []
    columns: list[str] = []
    position = index + 1
    while position < len(state.tokens) and not state.punct(position, ")"):
        parts, after = _chain(state.tokens, position)
        if parts:  # `T.STATUS` is one column
            columns.append(parts[-1])
            state.column_list.update(range(position, after))
        position = max(after, position + 1)
    return columns


def _table(state: _State, index: int, clause: str, *, read: bool) -> tuple[str, str] | None:
    """Record the table at `index`, or that a subquery or table list opens there.

    Returns the key of a recorded table. What is neither makes the reading partial.
    """
    tokens = state.tokens
    main = state.depth == 1 and clause in {"FROM", "JOIN"}
    while state.upper(index) in {"ONLY", "LATERAL"}:
        index += 1
    if state.punct(index, "{") and state.upper(index + 1) == "OJ":
        index += 2  # the JDBC escape for an outer join
    if state.upper(index) == "TOP" and state.punct(index + 1, "("):
        index = _after_parentheses(tokens, index + 1)
    state.main_sources += main
    if state.punct(index, "("):  # read as it comes
        state.sources.add(index)
        if not read:
            state.note(
                "the statement changes rows through a subquery: which of its tables it changes "
                "is not read"
            )
        return None
    if state.upper(index) == "VALUES":
        return None  # rows written in the statement
    if state.upper(index) == "TABLE" and state.punct(index + 1, "("):
        state.note("a TABLE(...) collection expression is not read as a table")
        return None
    if (
        index >= len(tokens)
        or tokens[index].kind not in _NAME_KINDS
        or tokens[index].upper in _NOT_TABLES
    ):
        state.note(f"what follows {clause} is not recognised as a table or a subquery")
        return None
    parts, after = _chain(tokens, index)
    last = tokens[after - 1]
    written = ".".join(parts)
    names = _claim(state, index, after)
    if last.names:
        state.note(
            f"the table name `{written}` holds a substitution: the table is known only at run time"
        )
        for name in names:
            _substitute(state, name, OBJECT_NAME, None)
        _alias(state, after, None)
        return None
    if names:
        state.note(f"the schema of `{written}` holds a substitution: it is known only at run time")
        for name in names:
            _substitute(state, name, SCHEMA_NAME, None)
    if after < len(tokens) and tokens[after].text == "@":
        state.note("a table is reached through a database link", _INFO)
        _, after = _chain(tokens, after + 1)
    if (
        state.punct(after, "(")
        and clause in {"FROM", "JOIN", "USING"}
        and state.upper(after + 1) not in _TABLE_HINTS
    ):
        state.note(f"`{written}(...)` is a table function, not read as a table", _INFO)
        _alias(state, _after_parentheses(tokens, after), None)
        return None
    quoted = last.kind == QUOTED
    name = parts[-1]
    schema = ".".join(parts[:-1]) or None
    if schema is None and not quoted and name.upper() in _PSEUDO_TABLES:
        state.note(f"`{name}` (a one-row pseudo-table) is not listed as a table", _INFO)
        state.main_pseudo += main
        return None
    if schema is None and _names_a_cte(state, index, name):
        _alias(state, after, None, name)
        return None
    key = ((schema or "").upper(), name if quoted else name.upper())
    item = state.objects.setdefault(key, _Object(name, schema))
    if read:
        item.read = True
    else:
        item.write = True
    if clause not in item.clauses:
        item.clauses.append(clause)
    alias = _alias(state, after, item.name, name)
    if read and state.depth == 1:
        state.main_aliases.setdefault(alias, key)
    return key


def _alias(state: _State, index: int, table: str | None, own_name: str = "") -> str:
    """Note the alias at `index` (or, without one, `own_name`) as a name for `table`."""
    if state.upper(index) == "AS":
        index += 1
    alias = own_name
    if index < len(state.tokens):
        token = state.tokens[index]
        if token.kind in {WORD, QUOTED} and not token.names and token.upper not in _NOT_ALIASES:
            alias = token.text
    if alias:
        state.aliases.setdefault(alias.casefold(), set()).add(table)
    return alias.casefold()


def _resolve_target(state: _State) -> None:
    """`UPDATE o SET ... FROM ORDERS o` changes ORDERS: `o` is an alias, not a table."""
    if state.target is None or state.target[0]:
        return
    alias = state.target[1].casefold()
    key = state.main_aliases.get(alias)
    target = state.objects.get(state.target)
    if key is None or key == state.target or target is None or target.read:
        return
    del state.objects[state.target]
    state.aliases[alias].discard(target.name)
    changed = state.objects[key]
    changed.write = True
    changed.clauses = [*target.clauses, *changed.clauses]


# --- binds, substitutions and literals ------------------------------------------------------


def _meets(
    state: _State, first: int, last: int, level: _Level
) -> tuple[Parts | None, str | None]:
    """(column, operator) of what the value `first`..`last` is compared with or assigned to."""
    column, operator = _comparison_before(state.tokens, first)
    if column is None:
        column, operator = _comparison_after(state.tokens, last)
    if column is None and level.operator:
        whole = (state.punct(first - 1, "(") or state.punct(first - 1, ",")) and (
            state.punct(last + 1, ")") or state.punct(last + 1, ",")
        )
        if whole and level.column is not None:
            return level.column, level.operator
        if whole and level.operator == "value of" and level.item < len(state.insert_columns):
            return (state.insert_columns[level.item],), level.operator
    if column is None:
        return None, None
    return column, "set" if operator == "=" and level.clause == "SET" else operator


def _comparison_before(tokens: list[Token], index: int) -> tuple[Parts | None, str | None]:
    """(column, operator) for `column op <index>`; (None, None) when the SQL does not show it."""
    if index < 2:
        return None, None
    before = tokens[index - 1]
    if before.is_op(_COMPARISONS):
        return _chain_before(tokens, index - 2), before.text
    if before.upper in {"LIKE", "BETWEEN"}:
        negated = tokens[index - 2].upper == "NOT"
        column = _chain_before(tokens, index - (3 if negated else 2))
        return column, f"NOT {before.upper}" if negated else before.upper
    if before.upper == "AND":  # the upper bound of a BETWEEN
        for back in (index - 3, index - 4):  # its lower bound may be `-1` or `DATE '...'`
            if back >= 1 and tokens[back].upper == "BETWEEN":
                return _comparison_before(tokens, back + 1)
    return None, None


def _comparison_after(tokens: list[Token], index: int) -> tuple[Parts | None, str | None]:
    if index + 2 >= len(tokens) or not tokens[index + 1].is_op(_COMPARISONS):
        return None, None
    if tokens[index + 2].upper in _KEYWORDS:
        return None, None
    parts, after = _chain(tokens, index + 2)
    if not parts:
        return None, None
    if after < len(tokens) and (tokens[after].is_punct("(") or tokens[after].is_op(_ARITHMETIC)):
        return None, None  # a function call or an expression, not a column
    operator = tokens[index + 1].text
    return tuple(parts), _MIRRORED.get(operator, operator)


def _bind(state: _State, index: int, level: _Level) -> _Bind:
    if level.clause == "OFFSET":
        return _Bind(role="row offset")
    if level.clause in {"FETCH", "LIMIT"}:
        return _Bind(role="row limit")
    column, operator = _meets(state, index, index, level)
    if column is not None and len(column) == 1 and column[0].upper() == "ROWNUM":
        return _Bind(column, operator, "row limit")
    return _Bind(column, operator)


def _placeholders(state: _State, index: int, level: _Level) -> None:
    """Record the substitutions of a token that is not part of an object name."""
    token = state.tokens[index]
    column, operator = _meets(state, index, index, level)
    if token.kind == STRING:
        context = IN_LITERAL
    elif token.kind != PLACEHOLDER:
        context = PART_OF_NAME
        column = None  # the name itself is built, whatever it is compared with
    elif operator in {"IN", "NOT IN"}:
        context = "value list"
    elif operator == "value of":
        context = "inserted value"
    elif column is not None:
        context = "comparison"
    elif level.clause == "ORDER BY":
        context = "ordering"
    else:
        context = OTHER_TEXT
    for name in token.names:
        _substitute(state, name, context, column)


def _substitute(state: _State, name: str, context: str, column: Parts | None) -> None:
    item = state.placeholders.setdefault(name, _Substitution())
    item.count += 1
    if context not in item.contexts:
        item.contexts.append(context)
    if column is not None and item.column is None:
        item.column = column


def _literal(state: _State, index: int, levels: list[_Level]) -> None:
    """Note where a literal value meets a column (its token indexes, never the value)."""
    if _query_level(levels).clause in _NOT_CONDITIONS:
        return
    tokens = state.tokens
    first = index
    while first > 0 and (
        tokens[first - 1].is_op({"-", "+"}) or tokens[first - 1].upper in {"DATE", "TIMESTAMP"}
    ):
        first -= 1  # `-5`, `DATE '2024-01-31'`
    if index + 1 < len(tokens) and tokens[index + 1].is_op(_ARITHMETIC):
        return  # the start of an expression
    if first > 0:
        before = tokens[first - 1]
        if not (
            before.is_op(_COMPARISONS)
            or before.is_punct("(")
            or before.is_punct(",")
            or before.upper in _OPERAND_STARTS
        ):
            return  # the end of an expression
    column, operator = _meets(state, first, index, levels[-1])
    if column is not None and operator is not None:
        state.literals.append(_Literal(column, operator, first, index))


def _quoted(state: _State, index: int, level: _Level) -> None:
    """Note a `"..."` that stands where a value may, with the column it meets."""
    if index in state.claimed or state.punct(index - 1, ".") or state.punct(index + 1, "."):
        state.quoted_names = True
        return
    if index in state.column_list:
        return
    column, _ = _meets(state, index, index, level)
    if column is None and level.query and level.clause == "SELECT":
        column = _select_target(state, index, level)
    if column is not None or _is_operand(state, index, level):
        state.quoted_values[index] = column


def _select_target(state: _State, index: int, level: _Level) -> Parts | None:
    """The alias of the SELECT item at `index`, or the INSERT column it is written to."""
    if state.upper(index + 1) == "AS":
        return tuple(_chain(state.tokens, index + 2)[0]) or None
    if state.current == "INSERT" and level.item < len(state.insert_columns):
        return (state.insert_columns[level.item],)
    return None


def _is_operand(state: _State, index: int, level: _Level) -> bool:
    """Whether the `"..."` at `index` stands where SQL has values as often as columns."""
    tokens = state.tokens
    after = tokens[index + 1] if index + 1 < len(tokens) else None
    if after is not None and after.is_op(_COMPARISONS):  # `"x" = ?` is a column
        return index + 2 < len(tokens) and (
            tokens[index + 2].kind in _NAME_KINDS - {PLACEHOLDER} or tokens[index + 2].is_punct("(")
        )
    before = tokens[index - 1] if index else None
    if before is None or (after is not None and after.upper in _OPERATOR_WORDS):
        return False
    return (
        before.kind == OP
        or before.upper in _OPERATOR_WORDS | _VALUE_STARTS
        or (not level.query and (before.is_punct("(") or before.is_punct(",")))
    )


def _null_test(state: _State, index: int, levels: list[_Level]) -> None:
    negated = state.upper(index - 1) == "NOT"
    if state.upper(index - (2 if negated else 1)) != "IS":
        return
    column = _chain_before(state.tokens, index - (3 if negated else 2))
    if column is not None and _query_level(levels).clause not in _NOT_CONDITIONS:
        operator = "IS NOT NULL" if negated else "IS NULL"
        state.literals.append(_Literal(column, operator, index, index))


# --- fixed conditions (shown with the SQL text, never stored) -------------------------------


@dataclass(frozen=True)
class FixedCondition:
    """A column the SQL compares with, or sets to, values written in it (`CHANNEL = 'WEB'`)."""

    column: str  # with the table instead of an alias, when it is known
    operator: str
    values: tuple[str, ...]  # as written; empty for IS NULL

    def text(self) -> str:
        if self.operator in {"set", "value of"}:
            return f"sets {self.column} = {self.values[0]}"
        if self.operator in {"IN", "NOT IN"}:
            return f"{self.column} {self.operator} ({', '.join(self.values)})"
        return " ".join([self.column, self.operator, " AND ".join(self.values)]).strip()


def fixed_conditions(sql: str, limit: int = MAX_FIXED_CONDITIONS) -> list[FixedCondition]:
    """The conditions of `sql` whose value is written in it, in order, at most `limit`.

    How they combine (AND, OR, NOT) is not told. These are literal values: call it only with
    SQL text that may be shown, show the result where that text is shown, never store it.
    """
    if not sql.strip() or len(sql) > MAX_SQL_CHARS:
        return []
    state, _ = _read(sql)
    found: dict[FixedCondition, None] = {}
    for literals in _grouped(state.literals):
        if len(found) == limit:
            break
        column, operator = literals[0].column, literals[0].operator
        table = state.table_of(column)
        values = [
            _short(sql[state.tokens[item.first].start : state.tokens[item.last].end])
            for item in literals
        ]
        if operator.startswith("IS "):
            values = []
        elif operator.endswith("BETWEEN") and len(values) != 2:
            continue  # one bound is not a fixed value
        elif operator.endswith("IN"):
            whole = state.punct(literals[0].first - 1, "(") and state.punct(
                literals[-1].last + 1, ")"
            )
            if len(values) > MAX_FIXED_VALUES or not whole:
                values = [*values[:MAX_FIXED_VALUES], "..."]
        name = f"{table}.{column[-1]}" if table else ".".join(column)
        found[FixedCondition(name, operator, tuple(values))] = None
    return list(found)


def _grouped(literals: list[_Literal]) -> Iterator[list[_Literal]]:
    """The values of one IN list or BETWEEN together, every other one alone."""
    group: list[_Literal] = []
    for item in literals:
        if (
            group
            and item.operator.endswith(("IN", "BETWEEN"))
            and (item.column, item.operator) == (group[-1].column, group[-1].operator)
            and item.first == group[-1].last + 2  # only `,` or `AND` between them
        ):
            group.append(item)
            continue
        if group:
            yield group
        group = [item]
    if group:
        yield group


def _short(text: str) -> str:
    flat = " ".join(text.split())
    if len(flat) <= MAX_FIXED_VALUE_CHARS:
        return flat
    return flat[: MAX_FIXED_VALUE_CHARS - 3] + "..."


# --- secret values --------------------------------------------------------------------------

SECRET_SQL = "secret-like value in SQL"
# `[name]` (SQL Server) and `` `name` `` (MySQL).
_BRACKETED_RE = re.compile(r"\[([^\W\d][\w $#]{0,127})\]|`([^`\n]{1,128})`")
_OPERATOR_CHARS = frozenset("=<>+-*/%|&^~!@:")
_CONDITION_ENDS = _NOT_TABLES | {"ELSE", "CASE"}
# What a literal may hold without holding a value: substitutions, wildcards and blanks.
_NO_VALUE_RE = re.compile(r"(?:\$\{[^}\n]{1,256}\}|[%_\s])*")


def sql_secret_label(sql: str) -> str | None:
    """Name what makes an SQL text secret, or None when it may be shown.

    The values decide, not the names: `SESSION_ID = ?` gives nothing away, `PASSWORD = 'x'` does.
    A text is withheld when it holds the shape of a credential, when a value is compared with or
    written to a column with a secret name, when a text that belongs to no known column stands in
    SQL that names a secret, and when a comment or literal holds a secret itself. SQL that is not
    read reliably is judged as any other free text: naming a secret is enough.
    """
    if not sql.strip():
        return None
    label = credential_label(sql)
    if label is not None:
        return label
    # The names without their brackets, every character still in its place.
    readable = _BRACKETED_RE.sub(_without_brackets, sql)
    lexed = tokenize(readable)
    names_secret = is_secret_text(sql) or any(_is_secret(token) for token in lexed.tokens)
    unknown = any(
        token.kind == OP and not _OPERATOR_CHARS.issuperset(token.text) for token in lexed.tokens
    )
    if lexed.notes or unknown or len(sql) > MAX_SQL_CHARS:
        return secret_value_label(sql) or (SECRET_SQL if names_secret else None)
    texts = [sql[start:end] for start, end in lexed.comments]
    texts += [_inside(sql, token) for token in lexed.tokens if token.kind in {STRING, QUOTED}]
    for text in texts:
        label = secret_value_label(text)
        if label is not None:
            return label
        # SQL that was commented out, or is kept in a literal, with a value of its own.
        if ("'" in text or '"' in text) and is_secret_text(text):
            return SECRET_SQL
    if not names_secret:
        return None
    state, _ = _read(readable)
    if state.statement is None:
        return SECRET_SQL
    return SECRET_SQL if _holds_secret_value(sql, state) else None


def _without_brackets(match: re.Match[str]) -> str:
    return f" {(match.group(1) or match.group(2)).replace(' ', '_')} "


def _is_secret(token: Token) -> bool:
    return token.kind in _NAME_KINDS and is_secret_name(token.text)


def _inside(sql: str, token: Token) -> str:
    """The text of a literal or quoted name, without its quotes."""
    text = sql[token.start : token.end]
    return text[text.index('"' if token.kind == QUOTED else "'") + 1 : -1]


def _holds_secret_value(sql: str, state: _State) -> bool:
    """Whether a value in SQL that names a secret belongs to the secret, or to nothing known."""
    columns = {
        index: literal.column
        for literal in state.literals
        if not literal.operator.startswith("IS ")
        for index in range(literal.first, literal.last + 1)
    }
    on_secret = _in_secret_conditions(state)
    for index, token in enumerate(state.tokens):
        column = columns.get(index, state.quoted_values.get(index))
        secret = index in on_secret or (column is not None and is_secret_name(column[-1]))
        if token.kind == STRING:
            found = (secret or column is None) and not _NO_VALUE_RE.fullmatch(_inside(sql, token))
        elif token.kind == NUMBER:
            found = secret and (column is not None or _is_compared(state.tokens, index))
        elif index in state.quoted_values:
            found = secret or (column is None and not state.quoted_names)
        else:
            continue
        if found:
            return True
    return False


def _is_compared(tokens: list[Token], index: int) -> bool:
    return any(
        0 <= beside < len(tokens) and tokens[beside].is_op(_COMPARISONS)
        for beside in (index - 1, index + 1)
    )


def _in_secret_conditions(state: _State) -> set[int]:
    """The tokens of every condition that names a secret (`PASSWORD COLLATE x = 'y'`).

    An IN list belongs to the condition before it; other parentheses hold conditions of their own.
    """
    conditions: list[list[int]] = [[]]
    secret: set[int] = set()  # numbers of conditions
    number = 0
    in_list = between = False
    around: list[tuple[int, bool, bool]] = []
    for index, token in enumerate(state.tokens):
        ends = token.upper in _CONDITION_ENDS or token.is_punct(";")
        if token.is_punct("("):
            around.append((number, in_list, between))
            in_list = state.upper(index - 1) == "IN"
            ends = not in_list
        elif token.is_punct(")") and around:
            number, in_list, between = around.pop()
        elif token.is_punct(","):
            ends = not in_list
        elif token.upper == "BETWEEN":
            between = True
        elif token.upper == "AND" and between:  # before its upper bound
            ends = between = False
        if ends:
            between = False
            number = len(conditions)
            conditions.append([])
        conditions[number].append(index)
        # `TOKENS.STATUS` names the table, not the column; a `"x"` may be the value itself.
        if (
            _is_secret(token)
            and not state.punct(index + 1, ".")
            and index not in state.quoted_values
        ):
            secret.add(number)
    return {index for number in secret for index in conditions[number]}
