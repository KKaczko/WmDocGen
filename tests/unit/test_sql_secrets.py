"""`sql_secret_label` judges the values an SQL template holds, not the names it uses."""

from __future__ import annotations

import time

import pytest

from wm_doc.disclosure import unsafe_sql_label
from wm_doc.secret_guard import secret_value_label
from wm_doc.sql_analysis import sql_secret_label


@pytest.mark.parametrize(
    "sql",
    [
        'SELECT ID FROM "T" WHERE "T"."SESSION_ID" = ? AND "T"."STATUS" = \'NEW\'',
        'SELECT * FROM "A" JOIN "B" ON "A"."SESSION_ID" = "B"."SESSION_ID"',
        'SELECT COUNT("SESSION_ID") FROM "T"',
        'SELECT SESSION_ID AS "Session" FROM T WHERE KIND = \'A\'',
        'SELECT "SessionId", "Status" "State" FROM T WHERE "SessionId" = ? AND "Status" IS NULL',
        'SELECT "Id" FROM T WHERE "Status" = \'NEW\' AND "SessionId" IN (?, ?) ORDER BY "Id"',
        "INSERT INTO LOGINS (\"SESSION_ID\", \"STATUS\") VALUES (?, 'NEW')",
        "SELECT [ID] FROM [T] WHERE [SESSION_ID] = ? AND [STATUS] = 'NEW'",
        "SELECT `ID` FROM `T` WHERE `SESSION_ID` = ? AND `STATUS` = 'NEW'",
        "SELECT ID FROM T WHERE SESSION_ID = ${session} AND KIND = 'A'",
        "SELECT ID FROM T WHERE TOKEN = '${token}' AND NAME LIKE '%${name}%'",
        "SELECT ID FROM T -- the rows of one session id\nWHERE SESSION_ID = ?",
        "SELECT ID FROM T /* WHERE SESSION_ID = ? */ WHERE KIND = 'A'",
        "SELECT KIND FROM T WHERE KIND = 'A' GROUP BY KIND HAVING COUNT(SESSION_ID) > 1",
        "SELECT ID FROM T WHERE SESSION_ID = ? FETCH FIRST 10 ROWS ONLY",
        "SELECT ID FROM TOKENS WHERE TOKENS.STATUS IN ('NEW', 'OPEN') AND TOKENS.N BETWEEN 1 AND 5",
        "SELECT SESSION_ID::text FROM T WHERE KIND = 'A'",
        "DELETE FROM TOKENS WHERE CREATED < SYSDATE - 30 AND KIND = 'A'",
        "MERGE INTO S USING T ON (S.SESSION_ID = T.SESSION_ID) WHEN MATCHED THEN UPDATE SET "
        "S.STATUS = 'OLD' WHEN NOT MATCHED THEN INSERT (SESSION_ID, STATUS) VALUES (?, 'NEW')",
    ],
)
def test_naming_a_secret_withholds_nothing(sql: str) -> None:
    assert sql_secret_label(sql) is None
    assert unsafe_sql_label(sql) is None


@pytest.mark.parametrize(
    "sql",
    [
        # The column is not the word right next to the operator.
        "SELECT ID FROM USERS WHERE PASSWORD COLLATE Latin1_General_CS_AS = 'hunter2'",
        "SELECT ID FROM USERS WHERE PASSWORD COLLATE Latin1_General_CS_AS IN (?, 'hunter2')",
        "SELECT ID FROM USERS WHERE 'hunter2' = BINARY PASSWORD",
        "SELECT ID FROM USERS WHERE UPPER(PASSWORD) = 'HUNTER2'",
        "SELECT ID FROM USERS WHERE (NAME, PASSWORD) IN (('a', 'hunter2'))",
        "SELECT ID FROM USERS WHERE PASSWORD BETWEEN ? AND 'hunter2'",
        "SELECT ID FROM USERS WHERE PASSWORD COLLATE X BETWEEN (?) AND 'hunter2'",
        "SELECT ID FROM USERS WHERE PW = 'hunter2'",
        "SELECT ID FROM USERS WHERE PASSWORD = N'hunter2'",
        "SELECT ID FROM USERS WHERE PASSWORD = q'[hunter2]'",
        "UPDATE USERS SET PASSWORD = CASE WHEN ID = 1 THEN 'hunter2' END",
        "INSERT INTO USERS (NAME, PASSWORD) SELECT 'a', 'hunter2' FROM DUAL",
        "MERGE INTO U USING N ON (U.ID = N.ID) WHEN NOT MATCHED THEN "
        "INSERT (U.NAME, U.PASSWORD) VALUES ('a', 'hunter2')",
        # Numbers are values too.
        "SELECT ID FROM USERS WHERE PASSWORD = 1234",
        "SELECT CASE WHEN PASSWORD = 1234 THEN 1 END FROM USERS",
        "INSERT INTO USERS (NAME, PASSWORD) VALUES (?, 1234)",
        # Names in brackets (SQL Server) and backticks (MySQL).
        "SELECT ID FROM USERS WHERE [PASSWORD] = 1234",
        "SELECT ID FROM USERS WHERE `PASSWORD` = 1234",
        "SELECT ID FROM USERS WHERE [API KEY] = 'hunter2'",
        # Texts in double quotes.
        'SELECT ID FROM USERS WHERE PASSWORD IN ("hunter2")',
        'SELECT ID FROM USERS WHERE PASSWORD LIKE "hunter2%"',
        'SELECT ID FROM USERS WHERE "hunter2" = PASSWORD',
        'SELECT ID FROM USERS WHERE PASSWORD = MD5("hunter2")',
        'INSERT INTO USERS (NAME, PASSWORD) VALUES ("a", "hunter2")',
        'SELECT ID FROM T WHERE X = "password=hunter2"',
        'SELECT ID FROM USERS WHERE TRIM(PASSWORD) = "hunter2"',
        'SELECT ID FROM USERS WHERE "hunter2" = TRIM(PASSWORD)',
        'SELECT ID FROM USERS WHERE PASSWORD REGEXP "hunter2"',
        'SELECT ID FROM USERS WHERE PASSWORD IS DISTINCT FROM "hunter2"',
        'SELECT ID FROM USERS WHERE TRIM(PASSWORD) BETWEEN ? AND "hunter2"',
        'UPDATE USERS SET PASSWORD = CASE WHEN ID = 1 THEN "hunter2" END',
        'INSERT INTO USERS (NAME, PASSWORD) SELECT "a", "hunter2" FROM T',
        'SELECT "hunter2" AS PASSWORD FROM T',
        # Comments, also with SQL that was commented out.
        "SELECT ID FROM T /* AND PASSWORD IN ('hunter2') */",
        "SELECT ID FROM T -- INSERT INTO USERS (NAME, PASSWORD) VALUES ('a', 'hunter2')",
        "SELECT ID FROM T # password: hunter2",
        "SELECT ID FROM T WHERE X = 'Bearer hunter2'",
        # Not read as a statement, or written in a way the tokenizer does not know.
        "SET PASSWORD FOR BOB = 'hunter2'",
        "SELECT ID FROM USERS WHERE PASSWORD = $$hunter2$$",
    ],
)
def test_a_value_next_to_a_secret_name_is_withheld(sql: str) -> None:
    assert sql_secret_label(sql) is not None
    assert unsafe_sql_label(sql) is not None


def test_sql_keeps_the_other_disclosure_checks() -> None:
    assert unsafe_sql_label("SELECT 'jdbc:oracle:thin:@db:1521:X' FROM DUAL") == "connection string"
    assert unsafe_sql_label("") is None


@pytest.mark.parametrize(
    ("text", "label"),
    [
        ("the row where `SESSION_ID = ?`.", None),
        ("SESSION_ID = :id and KIND = 'A'", None),
        ("password=${secret.name}", None),
        ("password=?hunter2", "secret-like key/value"),
        ("password=${x}hunter2", "secret-like key/value"),
        ("password::hunter2", "secret-like key/value"),
        ("SESSION_ID = ? and password = hunter2", "secret-like key/value"),
    ],
)
def test_a_parameter_is_not_the_value_of_a_secret(text: str, label: str | None) -> None:
    assert secret_value_label(text) == label


@pytest.mark.parametrize(
    "sql",
    [
        "SELECT * FROM t WHERE a IN ({}) AND SESSION_ID = ?".format(", ".join(["'x'"] * 30_000)),
        "SELECT * FROM t WHERE SESSION_ID = ? AND " + " AND ".join(["a = 'x'"] * 20_000),
        "SELECT * FROM t WHERE SESSION_ID = ? " + "-- token\n" * 20_000,
        "SELECT * FROM t WHERE " + "(" * 60_000,
        "SELECT * FROM t WHERE x = " + "[" * 100_000 + "`" * 50_001,
    ],
    ids=["list", "conditions", "comments", "parentheses", "brackets"],
)
def test_long_sql_is_checked_in_linear_time(sql: str) -> None:
    started = time.perf_counter()
    sql_secret_label(sql)
    assert time.perf_counter() - started < 5
