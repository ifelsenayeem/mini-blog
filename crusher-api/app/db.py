"""The MySQL connection."""
import os
from contextlib import contextmanager

import pymysql


@contextmanager
def cursor():
    """A cursor inside one transaction: saved if all goes well, undone if anything fails."""
    conn = pymysql.connect(
        host=os.environ.get("DB_HOST", "127.0.0.1"), port=int(os.environ.get("DB_PORT", "3306")),
        user=os.environ["DB_USER"], password=os.environ["DB_PASSWORD"], database=os.environ["DB_NAME"],
        charset="utf8mb4", cursorclass=pymysql.cursors.DictCursor, connect_timeout=10)
    try:
        with conn.cursor() as cur:
            yield cur
        conn.commit()
    finally:
        conn.close()   # closing without a commit undoes everything
