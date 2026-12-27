"""The SQL template reader: statement, tables, binds, substitutions, Oracle shapes, limits."""

from __future__ import annotations

import time

import pytest

from wm_doc.ir import SqlAnalysis
from wm_doc.sql_analysis import analyze_sql, fixed_conditions, tokenize


def _tables(analysis: SqlAnalysis) -> list[tuple[str | None, str, str]]:
    return [(item.schema_name, item.name, item.access) for item in analysis.objects]


def _binds(analysis: SqlAnalysis) -> list[tuple[str | None, str | None, str]]:
    return [(item.column, item.operator, item.role) for item in analysis.binds]


def test_dynamic_sql_keeps_substitutions_apart_from_bind_parameters() -> None:
    analysis = analyze_sql(
        "Select * from TEST t Where t.id IN (${IN_ARRAY}) AND t.name = ? AND t.quantity = ? "
    )
    assert analysis.status == "analysed"
    assert analysis.statement == "SELECT"
    assert _tables(analysis) == [(None, "TEST", "read")]
    assert _binds(analysis) == [("t.name", "=", "value"), ("t.quantity", "=", "value")]
    [placeholder] = analysis.placeholders
    assert (placeholder.name, placeholder.contexts, placeholder.column) == (
        "IN_ARRAY",
        ["value list"],
        "t.id",
    )
    assert analysis.where and analysis.order_by is None and analysis.pagination == []


def test_question_marks_and_names_inside_literals_and_comments_are_not_sql() -> None:
    analysis = analyze_sql(
        "SELECT a FROM t -- FROM hidden WHERE x = ?\n"
        "WHERE note = 'what? FROM other' /* ? FROM c */ AND b = ? AND q = q'[it's ?]'"
    )
    assert _tables(analysis) == [(None, "t", "read")]
    assert _binds(analysis) == [("b", "=", "value")]


def test_literal_values_never_leave_the_reader() -> None:
    sql = "SELECT * FROM t WHERE code = 'S3CRET-42' AND n = 4711"
    tokens = tokenize(sql).tokens
    assert all("S3CRET" not in token.text and "4711" not in token.text for token in tokens)
    dumped = analyze_sql(sql).model_dump_json()
    assert "S3CRET" not in dumped and "4711" not in dumped


def test_oracle_pagination_cte_join_and_function_from() -> None:
    analysis = analyze_sql(
        "WITH recent AS (SELECT id FROM sales.orders o WHERE o.status = 'OPEN') "
        "SELECT EXTRACT(YEAR FROM r.created) y, c.name FROM recent r "
        "JOIN crm.customers c ON c.id = r.id, dual "
        "WHERE c.name LIKE ? ORDER BY c.name OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
    )
    assert analysis.status == "analysed"
    assert analysis.ctes == ["recent"]
    assert _tables(analysis) == [("sales", "orders", "read"), ("crm", "customers", "read")]
    assert analysis.joins == 1 and analysis.subqueries == 1
    assert analysis.order_by == "top level"
    assert analysis.pagination == ["OFFSET ... ROWS", "FETCH NEXT ... ROWS"]
    assert _binds(analysis) == [
        ("c.name", "LIKE", "value"),
        (None, None, "row offset"),
        (None, None, "row limit"),
    ]
    assert any("pseudo-table" in note for note in analysis.notes)


def test_rownum_pagination_over_an_ordered_subquery() -> None:
    analysis = analyze_sql("select * from (select * from x order by a) where rownum <= ?")
    assert analysis.pagination == ["ROWNUM"]
    assert analysis.order_by == "subquery only"
    assert _binds(analysis) == [("rownum", "<=", "row limit")]


def test_write_statements_name_their_targets() -> None:
    insert = analyze_sql("INSERT INTO app.audit (id, who) VALUES (?, ?)")
    assert _tables(insert) == [("app", "audit", "write")]
    assert _binds(insert) == [("id", "value of", "value"), ("who", "value of", "value")]

    copy = analyze_sql("INSERT INTO hist SELECT * FROM live WHERE day < ?")
    assert _tables(copy) == [(None, "hist", "write"), (None, "live", "read")]

    update = analyze_sql("UPDATE t SET a = ?, b = ? WHERE id = ?")
    assert _tables(update) == [(None, "t", "write")]
    assert _binds(update) == [("a", "set", "value"), ("b", "set", "value"), ("id", "=", "value")]

    delete = analyze_sql("DELETE FROM t WHERE x BETWEEN ? AND ?")
    assert _tables(delete) == [(None, "t", "write")]
    assert _binds(delete) == [("x", "BETWEEN", "value"), ("x", "BETWEEN", "value")]

    merge = analyze_sql(
        "MERGE INTO t USING (SELECT * FROM u) s ON (t.id = s.id) "
        "WHEN MATCHED THEN UPDATE SET t.a = s.a"
    )
    assert _tables(merge) == [(None, "t", "write"), (None, "u", "read")]


def test_procedure_calls() -> None:
    escape = analyze_sql("{call pkg.proc(?, ?)}")
    assert (escape.statement, escape.procedure, len(escape.binds)) == ("CALL", "pkg.proc", 2)
    plain = analyze_sql("CALL refresh_stats()")
    assert (plain.statement, plain.procedure) == ("CALL", "refresh_stats")


def test_a_table_named_by_a_substitution_is_partial() -> None:
    analysis = analyze_sql("select * from ${TAB} where a = ?")
    assert analysis.status == "partial"
    assert analysis.objects == []
    assert analysis.placeholders[0].contexts == ["object name"]


def test_unclear_templates_are_partial_or_not_analysed() -> None:
    assert analyze_sql("").status == "not_analysed"
    assert analyze_sql("SELECT * FROM t WHERE a = 'open").status == "partial"
    assert analyze_sql("SELECT (a FROM t").status == "partial"
    assert analyze_sql("SELECT 1 FROM t; DELETE FROM t").status == "partial"
    assert analyze_sql("GRANT SELECT ON t TO u").statement == "OTHER"


def test_quoted_identifiers_keep_their_case() -> None:
    analysis = analyze_sql('SELECT * FROM "MySchema"."Order Lines" ol, Plain p')
    assert _tables(analysis) == [("MySchema", "Order Lines", "read"), (None, "Plain", "read")]


def test_the_same_table_read_and_written_is_one_object() -> None:
    analysis = analyze_sql(
        "UPDATE stock SET qty = (SELECT qty FROM stock WHERE id = ?) WHERE id = ?"
    )
    assert _tables(analysis) == [(None, "stock", "read-write")]


# --- substitutions wherever they stand -------------------------------------------------------


def _substitutions(analysis: SqlAnalysis) -> list[tuple[str, list[str], str | None]]:
    return [(item.name, item.contexts, item.column) for item in analysis.placeholders]


def test_a_substitution_inside_a_text_literal_is_found_with_its_column() -> None:
    analysis = analyze_sql(
        "SELECT * FROM t WHERE STATUS = '${STATUS}' AND n LIKE '%${PART}%' "
        "AND c IN ('${A}', '${B}') AND q = q'[${Q}]'"
    )
    assert analysis.status == "analysed"
    assert _substitutions(analysis) == [
        ("STATUS", ["inside a text literal"], "STATUS"),
        ("PART", ["inside a text literal"], "n"),
        ("A", ["inside a text literal"], "c"),
        ("B", ["inside a text literal"], "c"),
        ("Q", ["inside a text literal"], "q"),
    ]


def test_a_substitution_inside_a_comment_is_found() -> None:
    analysis = analyze_sql("SELECT /*+ ${HINT} */ * FROM t -- ${TAIL}\nWHERE a = 1")
    assert _substitutions(analysis) == [
        ("HINT", ["inside a comment"], None),
        ("TAIL", ["inside a comment"], None),
    ]
    assert _tables(analysis) == [(None, "t", "read")]


@pytest.mark.parametrize(
    "name", ["ORDERS_${YEAR}", "${YEAR}_ORDERS", "ORD_${YEAR}_X", '"${YEAR}"', '"ORDERS_${YEAR}"']
)
def test_a_table_name_built_with_a_substitution_is_known_only_at_run_time(name: str) -> None:
    analysis = analyze_sql(f"SELECT * FROM {name} o JOIN items i ON i.id = o.id WHERE o.a = ?")
    assert analysis.status == "partial"
    assert _tables(analysis) == [(None, "items", "read")]
    assert _substitutions(analysis) == [("YEAR", ["object name"], None)]
    assert any("run time" in note for note in analysis.notes)


def test_a_substituted_schema_keeps_the_table_name() -> None:
    analysis = analyze_sql("SELECT * FROM ${OWNER}.ORDERS WHERE a = ?")
    assert analysis.status == "partial"
    assert _tables(analysis) == [("${OWNER}", "ORDERS", "read")]
    assert _substitutions(analysis) == [("OWNER", ["schema name"], None)]

    table = analyze_sql("SELECT * FROM SALES.${TAB} WHERE a = ?")
    assert table.objects == [] and table.status == "partial"
    assert _substitutions(table) == [("TAB", ["object name"], None)]


def test_a_column_name_built_with_a_substitution_is_kept_as_written() -> None:
    analysis = analyze_sql("SELECT * FROM t WHERE t.COL_${N} = ?")
    assert _binds(analysis) == [("t.COL_${N}", "=", "value")]
    assert _substitutions(analysis) == [("N", ["part of a name"], None)]


# --- tables in every place the grammar allows -------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "tables"),
    [
        ("SELECT * FROM A LEFT JOIN (B JOIN C ON B.x = C.x) ON A.x = B.x", ["A", "B", "C"]),
        ("SELECT * FROM (A JOIN B ON A.x = B.x) WHERE A.y = ?", ["A", "B"]),
        ("SELECT * FROM ((A JOIN B ON 1 = 1) JOIN C ON 1 = 1), D", ["A", "B", "C", "D"]),
        ("SELECT * FROM A JOIN B USING (ID), C WHERE C.ID = ?", ["A", "B", "C"]),
        ("SELECT * FROM A JOIN B USING (ID) JOIN C USING (ID), D", ["A", "B", "C", "D"]),
        ("SELECT * FROM {oj A LEFT OUTER JOIN B ON A.x = B.x}", ["A", "B"]),
        ("SELECT * FROM A CROSS APPLY (SELECT * FROM B WHERE B.x = A.x) b", ["A", "B"]),
        ("SELECT * FROM ORDERS(NOLOCK), B", ["ORDERS", "B"]),
        ("SELECT * FROM ((SELECT * FROM A) UNION ALL (SELECT * FROM B)) x", ["A", "B"]),
        ("SELECT * FROM A WHERE x IS DISTINCT FROM y", ["A"]),
        ("SELECT * FROM A a, B b FOR UPDATE OF a.x, b.y", ["A", "B"]),
        ("SELECT * FROM (SELECT * FROM A LIMIT 5, 10) x", ["A"]),
    ],
)
def test_every_table_in_a_from_clause_is_read(sql: str, tables: list[str]) -> None:
    analysis = analyze_sql(sql)
    assert [item.name for item in analysis.objects] == tables
    assert analysis.status == "analysed", analysis.notes


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM ? WHERE a = 1",
        "SELECT * FROM A JOIN 'x' ON 1 = 1",
        "SELECT * FROM WHERE a = ?",
        "UPDATE (SELECT a FROM t) SET a = ?",
        "INSERT 5",
    ],
)
def test_a_table_that_is_not_recognised_makes_the_reading_partial(sql: str) -> None:
    analysis = analyze_sql(sql)
    assert analysis.status == "partial"
    assert analysis.notes


def test_an_update_or_delete_through_an_alias_names_the_table() -> None:
    update = analyze_sql("UPDATE o SET a = ? FROM ORDERS o JOIN ITEMS i ON i.id = o.id")
    assert _tables(update) == [(None, "ORDERS", "read-write"), (None, "ITEMS", "read")]
    delete = analyze_sql("DELETE o FROM ORDERS o WHERE o.a = ?")
    assert _tables(delete) == [(None, "ORDERS", "read-write")]
    # The alias of a table in a subquery does not rename the target.
    nested = analyze_sql("UPDATE T SET a = (SELECT b FROM ORDERS T WHERE T.x = 1)")
    assert _tables(nested) == [(None, "T", "write"), (None, "ORDERS", "read")]


# --- WITH -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("sql", "ctes", "tables"),
    [
        (
            "INSERT INTO T WITH X AS (SELECT * FROM A) SELECT * FROM X",
            ["X"],
            [("T", "write"), ("A", "read")],
        ),
        (
            "SELECT * FROM (WITH X AS (SELECT * FROM A) SELECT * FROM X) y, X",
            ["X"],
            [("A", "read"), ("X", "read")],
        ),
        (
            "WITH ORDERS AS (SELECT * FROM ORDERS WHERE a = 1) SELECT * FROM ORDERS",
            ["ORDERS"],
            [("ORDERS", "read")],
        ),
        (
            "WITH R (id) AS (SELECT id FROM N UNION ALL SELECT n.id FROM N n JOIN R ON 1 = 1) "
            "SELECT * FROM R",
            ["R"],
            [("N", "read")],
        ),
        (
            "WITH A AS (SELECT * FROM B), B AS (SELECT * FROM A) SELECT * FROM B",
            ["A", "B"],
            [("B", "read")],
        ),
        (
            "SELECT * FROM N START WITH id = ? CONNECT BY PRIOR id = parent",
            [],
            [("N", "read")],
        ),
    ],
)
def test_a_with_name_hides_a_table_only_where_it_is_defined(
    sql: str, ctes: list[str], tables: list[tuple[str, str]]
) -> None:
    analysis = analyze_sql(sql)
    assert analysis.ctes == ctes
    assert [(item.name, item.access) for item in analysis.objects] == tables
    assert analysis.status == "analysed", analysis.notes


# --- blocks and several statements ------------------------------------------------------------


def test_a_block_names_the_tables_of_its_statements() -> None:
    analysis = analyze_sql(
        "BEGIN INSERT INTO LOGS (a, b) VALUES (?, 'x'); "
        "IF x THEN UPDATE T SET c = ? WHERE id = ?; END IF; END;"
    )
    assert (analysis.statement, analysis.procedure) == ("BLOCK", None)
    assert _tables(analysis) == [(None, "LOGS", "write"), (None, "T", "write")]
    assert _binds(analysis) == [("a", "value of", "value"), ("c", "set", "value"),
                                ("id", "=", "value")]  # fmt: skip
    assert analysis.status == "partial"


def test_a_block_that_only_calls_a_procedure_is_read_completely() -> None:
    analysis = analyze_sql("BEGIN pkg.proc(?, ?); END;")
    assert (analysis.statement, analysis.procedure) == ("CALL", "pkg.proc")
    assert analysis.status == "analysed"
    longer = analyze_sql("BEGIN pkg.proc(?); other.proc(?); END;")
    assert longer.procedure == "pkg.proc" and longer.status == "partial"
    function = analyze_sql("{? = call pkg.fn(?)}")
    assert (function.statement, function.procedure) == ("CALL", "pkg.fn")


def test_several_statements_are_all_read_for_their_tables() -> None:
    analysis = analyze_sql("SELECT 1 FROM a; DELETE FROM b WHERE id = ?; UPDATE c SET x = 1")
    assert analysis.statement == "BLOCK" and analysis.status == "partial"
    assert _tables(analysis) == [
        (None, "a", "read"), (None, "b", "write"), (None, "c", "write"),
    ]  # fmt: skip


# --- binds, aliases and shape ------------------------------------------------------------------


def test_not_in_is_not_shown_as_in() -> None:
    analysis = analyze_sql("SELECT * FROM t WHERE a NOT IN (?, ?) AND b IN (${B})")
    assert _binds(analysis) == [("a", "NOT IN", "value")] * 2


def test_insert_values_after_an_expression_keep_their_column() -> None:
    analysis = analyze_sql("INSERT INTO t (id, day, who) VALUES (seq.NEXTVAL, TO_DATE(?, 'x'), ?)")
    assert _binds(analysis) == [(None, None, "value"), ("who", "value of", "value")]
    merge = analyze_sql(
        "MERGE INTO t USING dual ON (t.id = ?) WHEN NOT MATCHED THEN INSERT (id, a) VALUES (?, ?)"
    )
    assert [bind.column for bind in merge.binds] == ["t.id", "id", "a"]


def test_an_alias_resolves_to_its_table_only_when_it_is_the_only_one() -> None:
    analysis = analyze_sql("SELECT * FROM SALES.ORDERS o WHERE o.status = ? AND x.y = ?")
    assert [(bind.column, bind.table) for bind in analysis.binds] == [
        ("o.status", "ORDERS"),
        ("x.y", None),
    ]
    twice = analyze_sql(
        "SELECT * FROM A t WHERE t.x = ? AND EXISTS (SELECT 1 FROM B t WHERE t.y = ?)"
    )
    assert [bind.table for bind in twice.binds] == [None, None]
    derived = analyze_sql("SELECT * FROM (SELECT * FROM A) t WHERE t.x = ?")
    assert [bind.table for bind in derived.binds] == [None]


@pytest.mark.parametrize(
    ("sql", "single"),
    [
        ("SELECT ORD_SEQ.NEXTVAL FROM DUAL", True),
        ("SELECT COUNT(*) FROM ORDERS", True),
        ("SELECT NVL(MAX(id), 0) + 1 FROM ORDERS", True),
        ("SELECT COUNT(*) FROM ORDERS GROUP BY day", False),
        ("SELECT COUNT(*) OVER (PARTITION BY day) FROM ORDERS", False),
        ("SELECT (SELECT COUNT(*) FROM a) FROM b", False),
        ("SELECT LEVEL FROM DUAL CONNECT BY LEVEL < 5", False),
        ("SELECT * FROM ORDERS", False),
    ],
)
def test_statements_that_return_one_row_by_their_form(sql: str, single: bool) -> None:
    assert analyze_sql(sql).single_row is single


def test_a_filter_inside_a_subquery_is_not_the_main_where() -> None:
    analysis = analyze_sql("SELECT * FROM (SELECT * FROM a WHERE x = ?) s")
    assert not analysis.where and analysis.nested_where


def test_fixed_conditions_are_read_from_the_text_on_request() -> None:
    sql = (
        "SELECT * FROM ORDERS o JOIN C c ON c.id = o.id AND c.kind = 'B2B' "
        "WHERE o.CHANNEL = 'WEB' AND o.state IN ('NEW', 'OPEN') AND o.closed IS NULL "
        "AND o.total > -5 AND o.day BETWEEN DATE '2024-01-01' AND DATE '2024-12-31' "
        "AND o.who = ? AND o.x = '${X}'"
    )
    assert [item.text() for item in fixed_conditions(sql)] == [
        "C.kind = 'B2B'",
        "ORDERS.CHANNEL = 'WEB'",
        "ORDERS.state IN ('NEW', 'OPEN')",
        "ORDERS.closed IS NULL",
        "ORDERS.total > -5",
        "ORDERS.day BETWEEN DATE '2024-01-01' AND DATE '2024-12-31'",
    ]
    assert [item.text() for item in fixed_conditions("UPDATE t SET s = 'DONE' WHERE id = ?")] == [
        "sets s = 'DONE'"
    ]


def test_insert_columns_may_name_their_table() -> None:
    analysis = analyze_sql(
        "MERGE INTO ORDERS O USING NEW N ON (O.ID = N.ID) "
        "WHEN NOT MATCHED THEN INSERT (O.ID, O.STATUS) VALUES (?, ?)"
    )
    assert _binds(analysis) == [("ID", "value of", "value"), ("STATUS", "value of", "value")]


def test_long_lists_are_read_in_linear_time() -> None:
    values = ", ".join(str(number) for number in range(30_000))
    started = time.perf_counter()
    analysis = analyze_sql(f"SELECT * FROM t WHERE a IN ({values}) AND b = ?")
    assert time.perf_counter() - started < 5
    assert _binds(analysis) == [("b", "=", "value")]
