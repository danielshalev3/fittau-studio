from contextlib import contextmanager

import mysql.connector
from flask import current_app, g


def get_db():
    if "db" not in g:
        g.db = mysql.connector.connect(
            **current_app.config["DB_CONFIG"],
            autocommit=True,
        )
    return g.db


def close_db(error=None):
    connection = g.pop("db", None)
    if connection is not None:
        connection.close()


def init_app(app):
    app.teardown_appcontext(close_db)


@contextmanager
def get_cursor():
    cursor = get_db().cursor(dictionary=True, buffered=True)
    try:
        yield cursor
    finally:
        cursor.close()


def query(sql, params=()):
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchall()


def query_one(sql, params=()):
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.fetchone()


def execute(sql, params=()):
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.rowcount


def insert(sql, params=()):
    with get_cursor() as cur:
        cur.execute(sql, params)
        return cur.lastrowid
