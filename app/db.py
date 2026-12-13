from contextlib import contextmanager
import pymysql
from pymysql.cursors import DictCursor
from flask import current_app, g


def get_db():
    conn = g.get("_db_conn")
    if conn is None or not conn.open:
        conn = pymysql.connect(
            host=current_app.config["DB_HOST"],
            port=current_app.config["DB_PORT"],
            user=current_app.config["DB_USER"],
            password=current_app.config["DB_PASSWORD"],
            database=current_app.config["DB_NAME"],
            charset="utf8mb4",
            cursorclass=DictCursor,
            autocommit=False,
        )
        g._db_conn = conn
    return conn


def close_db(error=None):
    conn = g.pop("_db_conn", None)
    g.pop("_in_transaction", None)
    if conn is not None and conn.open:
        conn.close()


def init_app(app):
    app.teardown_appcontext(close_db)


def query_one(sql: str, params=None):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute(sql, params or ())
        return cursor.fetchone()


def query_all(sql: str, params=None):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute(sql, params or ())
        return cursor.fetchall()


def execute(sql: str, params=None, commit: bool = True):
    conn = get_db()
    with conn.cursor() as cursor:
        cursor.execute(sql, params or ())
        result = cursor.lastrowid if cursor.lastrowid else cursor.rowcount
    if commit and not g.get("_in_transaction", False):
        conn.commit()
    return result


@contextmanager
def transaction():
    conn = get_db()
    already_in_tx = g.get("_in_transaction", False)
    g._in_transaction = True
    try:
        yield conn
        if not already_in_tx:
            conn.commit()
    except Exception:
        if not already_in_tx:
            conn.rollback()
        raise
    finally:
        if not already_in_tx:
            g._in_transaction = False
