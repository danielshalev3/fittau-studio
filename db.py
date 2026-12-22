from contextlib import contextmanager

import mysql.connector
from flask import current_app, g


def get_db():
    """Return the connection of the current request, and open it if needed."""
    if "db" not in g:
        g.db = mysql.connector.connect(
            **current_app.config["DB_CONFIG"],
            autocommit=True,
        )
    return g.db


def close_db(exc=None):
    """Close the connection at the end of the request."""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_app(app):
    app.teardown_appcontext(close_db)


@contextmanager
def get_cursor():
    cursor = get_db().cursor(dictionary=True, buffered=True)
    try:
        yield cursor
    finally:
        cursor.close()


@contextmanager
def transaction():
    """Run several commands as one unit: all of them are saved, or none of them."""
    connection = get_db()
    connection.start_transaction()
    try:
        yield
        connection.commit()
    except Exception:
        connection.rollback()
        raise


def query(sql, params=()):
    """Run a SELECT and return all the rows, as a list of dictionaries."""
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def query_one(sql, params=()):
    """Run a SELECT and return the first row, or None."""
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(sql, params=()):
    """Run INSERT / UPDATE / DELETE and return the number of rows that changed."""
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount
