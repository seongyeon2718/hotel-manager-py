import os
from contextlib import contextmanager

import pymysql
from pymysql.cursors import DictCursor


class AppError(Exception):
    """화면에 그대로 보여 줄 업무 오류."""


def _config():
    return dict(
        host=os.getenv("HOTEL_DB_HOST", "127.0.0.1"),
        port=int(os.getenv("HOTEL_DB_PORT", "3306")),
        user=os.getenv("HOTEL_DB_USER", "hotel"),
        password=os.getenv("HOTEL_DB_PASSWORD", "hotel1234"),
        database=os.getenv("HOTEL_DB_NAME", "hotel"),
        charset="utf8mb4",
        cursorclass=DictCursor,
        autocommit=False,
    )


@contextmanager
def connect():
    conn = pymysql.connect(**_config())
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def one(cur, sql, **params):
    cur.execute(sql, params)
    return cur.fetchone()


def many(cur, sql, **params):
    cur.execute(sql, params)
    return list(cur.fetchall())


def scalar(cur, sql, **params):
    row = one(cur, sql, **params)
    if not row:
        return 0
    return next(iter(row.values()))


def changed(cur) -> bool:
    return cur.rowcount > 0
