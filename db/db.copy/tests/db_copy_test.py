# SPDX-FileCopyrightText: 2026 GRASS Development Team
# SPDX-License-Identifier: GPL-2.0-or-later

"""Tests of db.copy within one SQLite database and between databases"""

import os

import pytest

import grass.script as gs
from grass.exceptions import CalledModuleError

COLUMNS = ("ival", "dval", "sval", "dt")
# doubles which need 17 significant digits, strings with characters that
# need escaping in SQL literals, and NULLs
ROWS = [
    (1, 42, 1 / 3, "plain", "2001-02-03"),
    (2, -7, 2 / 3, "O'Brien", "2002-03-04"),
    (3, 0, 0.1, "back\\slash", None),
    (4, None, 123456.78901234567, "Zürich ñ € 中文", "2004-05-06"),
    (5, 5, None, None, "2005-06-07"),
    (6, 6, 1e-300, "", "2006-07-08"),
]


def literal(value):
    if value is None:
        return "NULL"
    if isinstance(value, str):
        return "'" + value.replace("'", "''") + "'"
    return repr(value)


@pytest.fixture(scope="module")
def session(tmp_path_factory):
    """A session with a source table in the default SQLite database"""
    project = tmp_path_factory.mktemp("db_copy") / "xy_test"
    gs.create_project(project)
    with gs.setup.init(project, env=os.environ.copy()) as session:
        gs.run_command("db.connect", flags="c", env=session.env)
        statements = [
            (
                "create table src (cat integer, ival integer, "
                "dval double precision, sval varchar(40), dt date)"
            )
        ]
        statements += [
            f"insert into src values ({', '.join(literal(v) for v in row)})"
            for row in ROWS
        ]
        # Pass the SQL as a UTF-8 file: text sent through standard input is
        # encoded with the locale encoding, which on Windows cannot represent
        # all characters used here.
        sql_file = project.parent / "src.sql"
        sql_file.write_text("\n".join(statements) + "\n", encoding="utf-8")
        gs.run_command("db.execute", input=str(sql_file), env=session.env)
        yield session


def count(session, sql, **kwargs):
    return int(
        gs.read_command("db.select", flags="c", sql=sql, env=session.env, **kwargs)
    )


def assert_same_values(session, target, where=None, **kwargs):
    """Every column of the copy equals the source exactly (NULL-safe)"""
    expected = count(
        session,
        "select count(*) from src" + (f" where {where}" if where else ""),
        **kwargs,
    )
    assert count(session, f"select count(*) from {target}", **kwargs) == expected
    for column in COLUMNS:
        assert (
            count(
                session,
                f"select count(*) from src s join {target} d on s.cat = d.cat "
                f"where s.{column} is not d.{column}",
                **kwargs,
            )
            == 0
        ), column


def test_non_ascii_text_is_stored_as_utf8(session):
    """The source table has the non-ASCII text as UTF-8, for any locale"""
    text = next(row[3] for row in ROWS if row[0] == 4)
    # compare hexadecimal digits to keep the command line ASCII
    digits = text.encode("utf-8").hex().upper()
    assert count(session, f"select count(*) from src where hex(sval) = '{digits}'") == 1


def test_copy_whole_table(session):
    """Whole table within one database: values are copied exactly"""
    gs.run_command("db.copy", from_table="src", to_table="dst_all", env=session.env)
    assert_same_values(session, "dst_all")


def test_copy_where(session):
    """Copy with a where clause, including a quoted string literal"""
    where = "ival >= 0 or sval = 'O''Brien'"
    gs.run_command(
        "db.copy", from_table="src", to_table="dst_where", where=where, env=session.env
    )
    assert_same_values(session, "dst_where", where=where)


def test_copy_where_no_rows(session):
    """A where clause which matches nothing creates an empty table"""
    gs.run_command(
        "db.copy",
        from_table="src",
        to_table="dst_none",
        where="cat < 0",
        env=session.env,
    )
    assert count(session, "select count(*) from dst_none") == 0


def test_copy_select(session):
    """Copy with a select statement"""
    gs.run_command(
        "db.copy",
        select="select cat, sval from src where cat < 4",
        to_table="dst_select",
        env=session.env,
    )
    assert count(session, "select count(*) from dst_select") == 3


def test_copy_invalid_where_fails(session):
    """An invalid where clause fails"""
    with pytest.raises(CalledModuleError):
        gs.run_command(
            "db.copy",
            from_table="src",
            to_table="dst_invalid",
            where="no_such_column = 1",
            env=session.env,
            errors="raise",
            quiet=True,
        )


def test_copy_existing_table(session):
    """An existing target table is kept without overwrite, replaced with it"""
    gs.run_command(
        "db.copy",
        from_table="src",
        to_table="dst_exists",
        where="cat = 1",
        env=session.env,
    )
    with pytest.raises(CalledModuleError):
        gs.run_command(
            "db.copy",
            from_table="src",
            to_table="dst_exists",
            env=session.env,
            errors="raise",
            quiet=True,
        )
    assert count(session, "select count(*) from dst_exists") == 1
    gs.run_command(
        "db.copy",
        from_table="src",
        to_table="dst_exists",
        overwrite=True,
        env=session.env,
    )
    assert_same_values(session, "dst_exists")


def test_copy_to_other_database(session, tmp_path):
    """Copy into another SQLite database file"""
    other = str(tmp_path / "other.db")
    gs.run_command(
        "db.copy",
        from_table="src",
        to_driver="sqlite",
        to_database=other,
        to_table="dst_other",
        env=session.env,
    )
    assert count(
        session, "select count(*) from dst_other", driver="sqlite", database=other
    ) == len(ROWS)


def test_g_copy_copies_attribute_table(session):
    """g.copy copies the attribute table of a vector map"""
    gs.run_command("g.region", n=3, s=0, e=3, w=0, res=1, env=session.env)
    gs.run_command("v.mkgrid", map="grid", grid="3,3", env=session.env)
    gs.run_command("g.copy", vector="grid,grid_copy", env=session.env)
    original = gs.read_command("v.db.select", map="grid", env=session.env)
    copy = gs.read_command("v.db.select", map="grid_copy", env=session.env)
    assert original == copy
    assert len(copy.splitlines()) == 10
