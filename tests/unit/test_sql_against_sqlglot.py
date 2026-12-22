"""The table lists of `sql_analysis`, compared with an independent SQL parser.

`sqlglot` is a test-only dependency: wm-doc itself reads SQL without it (it must not guess, and
must say when it did not understand). Statements are generated from a small grammar with a fixed
seed, so the comparison covers combinations nobody wrote by hand; the fixed ones are shapes real
adapter services use.
"""

from __future__ import annotations

import random

import pytest
import sqlglot
from sqlglot import exp

from wm_doc.sql_analysis import analyze_sql

STATEMENTS = [
    "SELECT o.ID, c.NAME FROM SALES.ORDERS o, CRM.CUSTOMERS c WHERE o.CID = c.ID(+) AND o.ID = ?",
    "SELECT * FROM A a INNER JOIN B b ON a.ID = b.ID LEFT OUTER JOIN C c ON c.ID = b.ID",
    "SELECT * FROM A LEFT JOIN (B INNER JOIN C ON B.X = C.X) ON A.X = B.X, D",
    "SELECT * FROM A JOIN B USING (ID), C WHERE C.X = ?",
    "SELECT * FROM (SELECT ID, ROW_NUMBER() OVER (ORDER BY D) R FROM A) WHERE R BETWEEN ? AND ?",
    "SELECT (SELECT MAX(X) FROM B WHERE B.ID = A.ID) M FROM A WHERE EXISTS (SELECT 1 FROM C)",
    "SELECT * FROM A WHERE X IN (SELECT X FROM B UNION SELECT X FROM C MINUS SELECT X FROM D)",
    "WITH P AS (SELECT * FROM A), Q AS (SELECT * FROM P JOIN B ON 1 = 1) SELECT * FROM Q, C",
    "SELECT EXTRACT(YEAR FROM D), TRIM(BOTH ' ' FROM N) FROM A WHERE TO_CHAR(D, 'YYYY') = ?",
    "INSERT INTO T (A, B) SELECT X, Y FROM S JOIN U ON S.ID = U.ID WHERE S.D > ?",
    "INSERT INTO T (A, B) VALUES (SEQ.NEXTVAL, ?)",
    "UPDATE T SET A = (SELECT MAX(X) FROM S WHERE S.ID = T.ID) WHERE ID IN (SELECT ID FROM U)",
    "DELETE FROM T WHERE ID NOT IN (SELECT ID FROM S)",
    "MERGE INTO T USING (SELECT * FROM S JOIN U ON S.X = U.X) V ON (T.ID = V.ID) "
    "WHEN MATCHED THEN UPDATE SET T.A = V.A WHEN NOT MATCHED THEN INSERT (ID, A) VALUES (V.ID, ?)",
    "SELECT ID FROM A START WITH P IS NULL CONNECT BY PRIOR ID = P ORDER SIBLINGS BY N",
    "SELECT D, SUM(X) FROM A GROUP BY D HAVING SUM(X) > (SELECT AVG(X) FROM B) ORDER BY 1",
]


def expected_tables(sql: str) -> set[str]:
    """The tables sqlglot finds, without WITH names (known to the statement around them)."""
    tree = sqlglot.parse_one(sql, dialect="oracle")
    names = set()
    for table in tree.find_all(exp.Table):
        name = table.name.upper()
        if name == "DUAL":
            continue
        scope: exp.Expression | None = table
        hidden = False
        while scope is not None and not hidden:
            within = scope.args.get("with_") or scope.args.get("with")
            hidden = within is not None and any(
                cte.alias.upper() == name and not table.db for cte in within.expressions
            )
            scope = scope.parent
        if not hidden:
            names.add(f"{table.db.upper()}.{name}" if table.db else name)
    return names


def read_tables(sql: str) -> set[str]:
    analysis = analyze_sql(sql)
    assert analysis.status == "analysed", (analysis.notes, sql)
    return {
        f"{item.schema_name}.{item.name}".upper() if item.schema_name else item.name.upper()
        for item in analysis.objects
    }


@pytest.mark.parametrize("sql", STATEMENTS)
def test_the_tables_of_known_shapes_agree(sql: str) -> None:
    assert read_tables(sql) == expected_tables(sql)


class _Grammar:
    """Random but valid Oracle SELECT, INSERT, UPDATE and DELETE statements."""

    def __init__(self, seed: int) -> None:
        self.random = random.Random(seed)
        self.aliases = 0
        self.ctes: list[str] = []

    def statement(self) -> str:
        kind = self.random.randrange(6)
        if kind == 0:
            return f"INSERT INTO {self.table()} (A, B) {self.select(2)}"
        if kind == 1:
            return f"UPDATE {self.table()} SET A = ?, B = ({self.select(2)}) WHERE {self.where(2)}"
        if kind == 2:
            return f"DELETE FROM {self.table()} WHERE {self.where(2)}"
        if kind == 3:
            name = f"W{self.random.randrange(3)}"
            body = self.select(2)
            self.ctes.append(name)
            return f"WITH {name} AS ({body}) {self.select(3)}"
        return self.select(3)

    def table(self) -> str:
        schema = self.random.choice(["", "", "S1.", "S2."])
        return f"{schema}T{self.random.randrange(12)}"

    def alias(self) -> str:
        self.aliases += 1
        return f"X{self.aliases}"

    def source(self, depth: int) -> str:
        kind = self.random.randrange(6 if depth > 0 else 2)
        if kind == 2 and self.ctes:
            return f"{self.random.choice(self.ctes)} {self.alias()}"
        if kind == 3:
            return f"({self.select(depth - 1)}) {self.alias()}"
        if kind == 4:
            left, right = self.source(depth - 1), self.source(depth - 1)
            return f"({left} JOIN {right} ON 1 = 1)"
        return f"{self.table()} {self.alias()}" if kind % 2 else self.table()

    def select(self, depth: int) -> str:
        parts = [self.source(depth)]
        for _ in range(self.random.randrange(3)):
            join = self.random.choice([", {}", " JOIN {} ON A = B", " LEFT JOIN {} USING (ID)"])
            parts.append(join.format(self.source(depth - 1)))
        columns = self.random.choice(["*", "A, B", "COUNT(*)", "NVL(MAX(A), ?), B"])
        sql = f"SELECT {columns} FROM {''.join(parts)}"
        if self.random.random() < 0.6:
            sql += f" WHERE {self.where(depth - 1)}"
        if self.random.random() < 0.3:
            sql += " GROUP BY A, B"
        if depth > 0 and self.random.random() < 0.2:
            sql += f" UNION ALL {self.select(depth - 1)}"
        return sql

    def where(self, depth: int) -> str:
        plain = ["A = ?", "A.B IN (?, 'x', 3)", "A LIKE '%FROM T99%'", "A BETWEEN ? AND ?"]
        if depth > 0 and self.random.random() < 0.5:
            inner = self.select(depth - 1)
            plain = [f"A NOT IN ({inner})", f"EXISTS ({inner})", f"(A = ({inner}) OR B > ?)"]
        found = self.random.choice(plain)
        return f"{found} AND {self.where(depth - 1)}" if depth > 1 else found


def test_the_tables_of_generated_statements_agree() -> None:
    for seed in range(1500):
        sql = _Grammar(seed).statement()
        assert read_tables(sql) == expected_tables(sql), (seed, sql)
