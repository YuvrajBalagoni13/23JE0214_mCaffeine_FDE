from contextlib import contextmanager
import os
import psycopg
from psycopg.rows import dict_row


def get_database_url() -> str:
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise RuntimeError("DATABASE_URL environment variable is not set")
    return url


@contextmanager
def get_conn():
    # prepare_threshold=None is required for Supabase's PgBouncer transaction pooler.
    with psycopg.connect(
        get_database_url(),
        connect_timeout=5,
        prepare_threshold=None,
        row_factory=dict_row,
    ) as conn:
        yield conn


@contextmanager
def transaction():
    with get_conn() as conn:
        with conn.transaction():
            yield conn
